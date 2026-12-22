"""Provider routing and escalation.

Rules, in order:

1. A deterministic task runs its fixed plan in every mode: no model is asked.
2. ``local`` runs Ollama, ``advanced`` runs Codex CLI. An explicit mode is never
   overridden: if its provider is missing the execution fails with the reason, it is
   not quietly sent elsewhere.
3. ``auto`` sends complex tasks to Codex only when the cloud is permitted (cloud
   escalation allowed, Codex enabled, and the user's cloud consent given) and Codex is
   available. Otherwise the task runs locally and the decision says the result may be
   weaker (``degraded``). Under sustained memory pressure a permitted cloud route is
   preferred over loading a local model. If Ollama is missing, a permitted Codex runs.

Escalation (``escalate``) is only possible in auto mode, from local to advanced, with
the cloud permitted, and for a reason the orchestrator names (invalid output after
retries, context too large, quality targets missed repeatedly). Slowness is never a
reason.

Provider checks are callables, so a deterministic task never probes a provider.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from app.agents.base import ModelCapabilities
from app.agents.policies import AgentPolicy
from app.agents.schemas import RoutingDecision, TaskClassification

RoutingErrorCode = Literal["provider_unavailable", "consent_required", "cloud_disabled"]


class RoutingError(Exception):
    def __init__(
        self, code: RoutingErrorCode, message: str, considered: Mapping[str, object] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.considered = dict(considered or {})


@dataclass
class ProviderState:
    available: bool
    model: str | None = None
    reason: str | None = None
    capabilities: ModelCapabilities | None = None
    details: dict[str, object] = field(default_factory=dict)

    def describe(self) -> dict[str, object]:
        out: dict[str, object] = {"available": self.available, "model": self.model}
        if self.reason:
            out["reason"] = self.reason
        if self.capabilities is not None:
            out["structured_output"] = self.capabilities.structured_output
            out["context_length"] = self.capabilities.context_length
        return out


ProviderCheck = Callable[[], ProviderState]


def cloud_permitted(policy: AgentPolicy) -> tuple[bool, str | None]:
    """Whether auto mode may hand work to Codex, and why not."""
    if not policy.codex_enabled:
        return False, "Codex CLI is disabled (CODEX_CLI_ENABLED=false)"
    if not policy.allow_cloud_escalation:
        return False, "cloud escalation is off (ALLOW_CLOUD_ESCALATION)"
    if not policy.codex_consent:
        return False, "cloud inference has not been allowed in Settings → AI assistants"
    return True, None


class Router:
    def route(
        self,
        task: TaskClassification,
        policy: AgentPolicy,
        local: ProviderCheck,
        advanced: ProviderCheck,
        *,
        memory_pressure: bool = False,
    ) -> RoutingDecision:
        mode = policy.mode
        if task.deterministic:
            return RoutingDecision(
                provider="deterministic",
                mode=mode,
                reason=f"'{task.intent}' maps onto an existing tool with every argument "
                "given, so no model is needed",
            )

        if mode == "local":
            state = local()
            considered: dict[str, object] = {"local": state.describe()}
            if not state.available:
                raise RoutingError(
                    "provider_unavailable",
                    f"Local mode needs Ollama: {state.reason or 'it is not available'}",
                    considered,
                )
            warnings = []
            if task.complexity == "complex":
                warnings.append(
                    "This task looks complex for a small local model; local mode was chosen, "
                    "so it runs locally anyway. Check the result carefully."
                )
            return RoutingDecision(
                provider="local",
                model=state.model,
                mode=mode,
                reason="Local mode: Ollama runs every task on this machine",
                warnings=warnings,
                considered=considered,
            )

        if mode == "advanced":
            if not policy.codex_enabled:
                raise RoutingError(
                    "provider_unavailable", "Advanced mode needs Codex CLI, which is disabled"
                )
            if not policy.codex_consent:
                raise RoutingError(
                    "consent_required",
                    "Advanced mode sends measurements, track names, and settings (never "
                    "audio) to OpenAI through Codex. Allow cloud inference in Settings → "
                    "AI assistants first.",
                )
            state = advanced()
            considered = {"advanced": state.describe()}
            if not state.available:
                raise RoutingError(
                    "provider_unavailable",
                    f"Advanced mode needs Codex CLI: {state.reason or 'it is not available'}",
                    considered,
                )
            return RoutingDecision(
                provider="advanced",
                model=state.model,
                mode=mode,
                reason="Advanced mode: Codex CLI plans every task (cloud inference)",
                considered=considered,
            )

        # Auto mode.
        permitted, why_not = cloud_permitted(policy)
        considered = {
            "complexity": task.complexity,
            "score": task.score,
            "cloud_permitted": permitted,
            "memory_pressure": memory_pressure,
        }
        if why_not:
            considered["cloud_blocked_because"] = why_not
        wants_advanced = task.complexity == "complex"
        adv_state: ProviderState | None = None
        if permitted and (wants_advanced or memory_pressure):
            adv_state = advanced()
            considered["advanced"] = adv_state.describe()
            if adv_state.available:
                reason = (
                    f"Complex task ({'; '.join(task.reasons[:3])}): Codex plans it"
                    if wants_advanced
                    else "Memory pressure is high, so the cloud provider plans this task "
                    "instead of loading a local model"
                )
                return RoutingDecision(
                    provider="advanced",
                    model=adv_state.model,
                    mode=mode,
                    reason=reason,
                    considered=considered,
                )

        local_state = local()
        considered["local"] = local_state.describe()
        if local_state.available:
            warnings = []
            if wants_advanced:
                blocked = why_not or (
                    adv_state.reason if adv_state is not None else "Codex is not available"
                )
                warnings.append(
                    f"This task looks complex, but it runs on the local model because {blocked}. "
                    "The plan may be weaker; the result says so."
                )
            return RoutingDecision(
                provider="local",
                model=local_state.model,
                mode=mode,
                reason=f"{task.complexity.capitalize()} task: the local model plans it",
                warnings=warnings,
                considered=considered,
            )

        if permitted:
            if adv_state is None:
                adv_state = advanced()
                considered["advanced"] = adv_state.describe()
            if adv_state.available:
                return RoutingDecision(
                    provider="advanced",
                    model=adv_state.model,
                    mode=mode,
                    reason=f"Ollama is not available ({local_state.reason}); Codex plans the "
                    "task because cloud escalation is allowed",
                    considered=considered,
                )
        raise RoutingError(
            "provider_unavailable",
            f"No AI provider can plan this task: Ollama is not available "
            f"({local_state.reason or 'unknown reason'})"
            + (f", and Codex may not be used ({why_not})" if why_not else ""),
            considered,
        )

    def escalate(
        self,
        current: RoutingDecision,
        policy: AgentPolicy,
        advanced: ProviderCheck,
        reason: str,
    ) -> RoutingDecision | None:
        """A decision to move from the local model to Codex, or None if not allowed."""
        if policy.mode != "auto" or current.provider != "local":
            return None
        permitted, _ = cloud_permitted(policy)
        if not permitted:
            return None
        state = advanced()
        if not state.available:
            return None
        return RoutingDecision(
            provider="advanced",
            model=state.model,
            mode=policy.mode,
            kind="escalation",
            escalated_from="local",
            reason=reason,
            considered={"advanced": state.describe()},
        )
