"""Limits and policies for agent executions: hardware profiles, approval, and tool risk.

Everything here is plain data. A hardware profile gives defaults sized for a class of
machine; environment variables (``app.core.config``) override single limits, and the
runtime agent config (``assistant.json`` → ``agent``) can switch mode, approval, and
profile without a restart. ``effective_policy()`` folds the three together.
"""

from dataclasses import dataclass, replace
from typing import Literal

from app.agents.config import AssistantConfig
from app.core.config import AIProviderMode, ApprovalMode, HardwareProfileName, settings


@dataclass(frozen=True)
class HardwareProfile:
    name: HardwareProfileName
    summary: str
    # Local model requests running at once. Each loaded model costs gigabytes.
    max_local_inference_jobs: int
    # Heavy audio stages (analysis, renders, exports) running at once for agents.
    max_audio_processing_jobs: int
    # Agent executions running at once; the rest wait in the queue.
    max_concurrent_executions: int
    # Models Ollama may keep loaded (OLLAMA_MAX_LOADED_MODELS is Ollama's own setting;
    # Mixsmith keeps to one model per profile and unloads it under memory pressure).
    max_loaded_models: int
    context_window: int
    max_refinements: int
    # Never run model inference and heavy DSP at the same time.
    exclusive_heavy_stages: bool
    # Unload the local model before heavy DSP when memory pressure is not normal.
    unload_model_under_pressure: bool
    # Seconds of audio analyzed before and after a change (and the preview length).
    analysis_window_seconds: float
    # Memory to keep free for the system, the browser, and the audio engine.
    memory_reserve_mb: int


PROFILES: dict[HardwareProfileName, HardwareProfile] = {
    "low_memory": HardwareProfile(
        name="low_memory",
        summary="8 GB unified memory (Mac mini M2 8 GB): one model, one heavy job at a time",
        max_local_inference_jobs=1,
        max_audio_processing_jobs=1,
        max_concurrent_executions=1,
        max_loaded_models=1,
        context_window=4096,
        max_refinements=2,
        exclusive_heavy_stages=True,
        unload_model_under_pressure=True,
        analysis_window_seconds=30.0,
        memory_reserve_mb=1536,
    ),
    "balanced": HardwareProfile(
        name="balanced",
        summary="16 GB: one model, two heavy audio jobs, inference and DSP may overlap",
        max_local_inference_jobs=1,
        max_audio_processing_jobs=2,
        max_concurrent_executions=2,
        max_loaded_models=1,
        context_window=8192,
        max_refinements=2,
        exclusive_heavy_stages=False,
        unload_model_under_pressure=True,
        analysis_window_seconds=60.0,
        memory_reserve_mb=2048,
    ),
    "performance": HardwareProfile(
        name="performance",
        summary="32 GB or more: parallel inference and audio jobs, larger context",
        max_local_inference_jobs=2,
        max_audio_processing_jobs=4,
        max_concurrent_executions=4,
        max_loaded_models=2,
        context_window=16384,
        max_refinements=3,
        exclusive_heavy_stages=False,
        unload_model_under_pressure=False,
        analysis_window_seconds=120.0,
        memory_reserve_mb=4096,
    ),
}


@dataclass(frozen=True)
class AgentLimits:
    max_iterations: int
    max_refinements: int
    max_tool_calls: int
    max_steps: int
    max_provider_retries: int
    timeout_seconds: float
    # Tokens: the local model's window, and what an advanced (cloud) plan may use.
    local_context_tokens: int
    advanced_context_tokens: int


@dataclass(frozen=True)
class AgentPolicy:
    """Everything one execution runs under, resolved once when it starts."""

    mode: AIProviderMode
    approval_mode: ApprovalMode
    profile: HardwareProfile
    limits: AgentLimits
    allow_cloud_escalation: bool
    codex_enabled: bool
    codex_consent: bool
    local_model: str
    keep_alive: str
    max_local_inference_jobs: int
    max_audio_processing_jobs: int


ADVANCED_CONTEXT_TOKENS = 24_000


def effective_policy(config: AssistantConfig, project_model: str | None = None) -> AgentPolicy:
    agent = config.agent
    profile = PROFILES[agent.hardware_profile or settings.agent_hardware_profile]
    context = settings.ollama_context_window or profile.context_window
    limits = AgentLimits(
        max_iterations=settings.max_agent_iterations,
        max_refinements=(
            settings.max_agent_refinements
            if settings.max_agent_refinements is not None
            else profile.max_refinements
        ),
        max_tool_calls=settings.max_agent_tool_calls,
        max_steps=settings.max_agent_processing_steps,
        max_provider_retries=settings.max_provider_retries,
        timeout_seconds=float(settings.agent_timeout_seconds),
        local_context_tokens=context,
        advanced_context_tokens=ADVANCED_CONTEXT_TOKENS,
    )
    return AgentPolicy(
        mode=agent.mode or settings.ai_provider_mode,
        approval_mode=agent.approval_mode or settings.agent_approval_mode,
        profile=profile,
        limits=limits,
        allow_cloud_escalation=(
            agent.allow_cloud_escalation
            if agent.allow_cloud_escalation is not None
            else settings.allow_cloud_escalation
        ),
        codex_enabled=settings.codex_cli_enabled,
        codex_consent=config.codex.cloud_consent,
        local_model=project_model
        or agent.local_model
        or config.ollama.model
        or settings.ollama_model,
        keep_alive=settings.ollama_keep_alive,
        max_local_inference_jobs=settings.max_local_inference_jobs
        or profile.max_local_inference_jobs,
        max_audio_processing_jobs=settings.max_audio_processing_jobs
        or profile.max_audio_processing_jobs,
    )


def with_overrides(
    policy: AgentPolicy,
    *,
    mode: AIProviderMode | None = None,
    approval_mode: ApprovalMode | None = None,
) -> AgentPolicy:
    return replace(
        policy,
        mode=mode or policy.mode,
        approval_mode=approval_mode or policy.approval_mode,
    )


# Tool risk

ToolRisk = Literal["read", "reversible", "output", "destructive"]

# Tools that load, render, or measure audio: they hold a heavy audio slot while running.
HEAVY_TOOLS = frozenset(
    {
        "analyze_track",
        "analyze_mix",
        "analyze_structure",
        "analyze_reference",
        "detect_frequency_masking",
        "render_preview",
        "export_audio",
        "get_render",
        "compare_audio_versions",
        "get_mastering_metrics",
        "analyze_premaster",
        "analyze_master_reference",
        "compare_master_reference",
    }
)
# Mastering sessions have their own settings and undo history. These tools never touch the
# mix, so they neither bump the audio session's revision nor need it for revert.
MASTERING_TOOLS = frozenset(
    {
        "create_mastering_session",
        "generate_mastering_chain",
        "update_mastering_effect",
        "bypass_mastering_effect",
        "remove_mastering_effect",
        "reorder_mastering_effects",
        "set_mastering_targets",
        "render_master_preview",
        "cancel_mastering_job",
        "finalize_master",
        "export_master",
    }
)
# Writes a new file meant to leave the studio. Never destructive (it never overwrites
# originals or other renders), but only run when the user asked for an export.
# Finalizing records the user's decision, so it waits for the user in the same way.
OUTPUT_TOOLS = frozenset({"export_audio", "export_master", "finalize_master"})
# Write (or stop writing) a preview file only; the session does not change.
PREVIEW_TOOLS = frozenset({"render_preview", "cancel_render"})


def tool_risk(name: str, *, read_only: bool, destructive: bool) -> ToolRisk:
    if destructive:
        return "destructive"
    if name in OUTPUT_TOOLS:
        return "output"
    if read_only:
        return "read"
    return "reversible"


def changes_session(name: str, *, read_only: bool) -> bool:
    """True for tools that change session state (and bump its revision)."""
    return not read_only and name not in PREVIEW_TOOLS | OUTPUT_TOOLS | MASTERING_TOOLS


def needs_change_request(name: str, *, read_only: bool) -> bool:
    """True for tools offered only when the message asks for a change.

    Wider than ``changes_session``: mastering settings are not part of the mix's revision,
    but changing them still needs the user to ask.
    """
    exempt = PREVIEW_TOOLS | OUTPUT_TOOLS | {"cancel_mastering_job"}
    return not read_only and name not in exempt


def needs_approval(approval_mode: ApprovalMode, risk: ToolRisk, *, export_requested: bool) -> bool:
    """Whether a step of this risk waits for the user under the approval mode.

    - review: every step that is not read-only waits.
    - automatic_preview: reversible changes and previews run; destructive steps wait, and
      an export waits unless the user asked for it in the request.
    - analysis_only: nothing but reads may run at all (the validator refuses the rest).
    """
    if risk == "read":
        return False
    if approval_mode == "review":
        return True
    if risk == "destructive":
        return True
    if risk == "output":
        return not export_requested
    return False


# Parameter ranges agents may use. Tighter than what the engine accepts, so a model that
# misreads units cannot make a drastic change in one step. Users can still set any value
# in the studio.
SAFE_RANGES: dict[str, dict[str, tuple[float, float]]] = {
    "apply_eq": {"bands.gain_db": (-12.0, 12.0)},
    "apply_compression": {"makeup_gain_db": (0.0, 12.0), "ratio": (1.0, 20.0)},
    "apply_limiter": {"input_gain_db": (0.0, 12.0), "ceiling_db": (-6.0, 0.0)},
    "apply_reverb": {"wet_level": (0.0, 0.6)},
    "apply_saturation": {"drive_db": (0.0, 18.0), "output_gain_db": (-12.0, 6.0)},
    "apply_stereo_width": {"width": (0.0, 1.5)},
    "apply_deesser": {"max_reduction_db": (0.0, 12.0)},
    "apply_gate": {"threshold_db": (-90.0, -15.0), "reduction_db": (0.0, 60.0)},
    "apply_delay": {"wet_level": (0.0, 0.6), "feedback": (0.0, 0.7)},
    "apply_chorus": {"mix": (0.0, 0.6)},
    "apply_multiband": {
        **{f"{band}_ratio": (1.0, 6.0) for band in ("low", "mid", "high")},
        **{f"{band}_gain_db": (-6.0, 6.0) for band in ("low", "mid", "high")},
    },
    "apply_sidechain": {"max_reduction_db": (0.0, 18.0)},
    "set_track_gain": {"gain_db": (-60.0, 12.0)},
    "update_bus": {"gain_db": (-60.0, 12.0)},
    "set_section_level": {"gain_db": (-60.0, 6.0)},
    "set_track_send": {"level_db": (-60.0, 6.0)},
    # Mastering moves are small. "bands" is a list, so every band's gain is checked.
    "update_mastering_effect": {
        "changes.bands.gain_db": (-6.0, 6.0),
        **{f"changes.{band}_ratio": (1.0, 4.0) for band in ("low", "mid", "high")},
        **{f"changes.{band}_gain_db": (-3.0, 3.0) for band in ("low", "mid", "high")},
        "changes.gain_db": (-12.0, 12.0),
        "changes.ratio": (1.0, 4.0),
        "changes.makeup_gain_db": (0.0, 6.0),
        "changes.drive_db": (0.0, 9.0),
        "changes.width": (0.5, 1.5),
        "changes.input_gain_db": (-12.0, 12.0),
        "changes.ceiling_db": (-6.0, -0.1),
    },
    "set_mastering_targets": {
        "integrated_lufs": (-24.0, -7.0),
        "true_peak_dbtp": (-6.0, -0.1),
        "max_limiter_reduction_db": (0.0, 8.0),
    },
}
# Largest change of a track's fader in one step, in dB.
MAX_GAIN_CHANGE_DB = 12.0
