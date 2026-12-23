"""The assistant runtime: answers one conversation message as a bounded run.

A run is a background thread, independent of the browser that started it. It works in
fixed stages: read the project, detect the intent, pick skills and tools, build the
context, let the provider work with guarded tools, then, only if the session changed,
render the mix before and after, measure both, and ask the user to accept or reject.

- Ollama: Mixsmith runs the tool loop. Codex: its own loop runs, once per iteration,
  against the MCP server with the same tools and limits. Neither gets another loop around
  it, except for the bounded correction below.
- If the measured result got technically worse (clipping, true peak over the ceiling),
  the provider gets the findings and may correct them, at most ``max_refinements`` times
  and only while the findings change.
- Every run has a time limit, a tool call limit, and a snapshot to undo from. Provider
  failures are retried only while nothing was done yet, so a retry never repeats a change.
- One run at a time per project.
"""

import contextlib
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.agents import providers
from app.agents.base import (
    AgentError,
    AgentTurn,
    AssistantMessage,
    CancelToken,
    Done,
    ErrorEvent,
    Notice,
    ProviderId,
    SessionStarted,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
    Usage,
    UsageUpdate,
    add_counts,
)
from app.agents.config import AssistantConfig, load_config
from app.agents.context import SessionFacts, load_facts
from app.agents.context_manager import (
    Budget,
    BuiltContext,
    ContextInput,
    StoredMessage,
    build,
    load_measurements,
)
from app.agents.executor import analysis_metrics
from app.agents.intents import Intent, IntentResult, detect, normalize
from app.agents.memory import Summary, describe_change, preference_in
from app.agents.policies import AgentPolicy, changes_session, effective_policy
from app.agents.resources import ResourceManager, ResourceUnavailableError
from app.agents.roles import EvaluationRole
from app.agents.run_events import RunEventHub, RunEventLog
from app.agents.schemas import EvaluationReport, ExpectedOutcome, ValidationRequirements
from app.agents.skills import SkillRegistry, get_skills
from app.agents.tool_selection import named_tools, select_tools
from app.agents.toolbox import Toolbox
from app.db.types import utcnow
from app.models import AgentConversation, AgentMessage, AgentRun, AudioSession, Project
from app.models.conversation import new_id
from app.schemas.assistant import PreviewCheck, RunPreview, TrackRef
from app.schemas.audio import RenderCreate
from app.services import conversations, renders
from app.services import history as version_history
from app.services import sessions as session_service
from app.services import tracks as track_service
from app.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

MAX_RETRIES = 2
RETRY_WAIT_SECONDS = 0.5
# Cloud prompts may be larger than local ones, but stay small: less leaves the machine.
CODEX_WINDOW = 48_000
SMALL_WINDOW = 4096
EXPLANATION_CHARS = 300
UNDO = re.compile(r"\b(?:undo|revert|roll ?back|restore)\b")
UNDO_QUESTION = re.compile(r"\b(?:how|why|what|which|when|can i|could i|should i)\b")
LOUDER = re.compile(r"\b(?:loud\w*|quiet\w*|volume|level|gain|lufs|turn (?:up|down))\b")
# Tool categories to run states shown to the user.
STATE_FOR = {"project": "analyzing", "analysis": "analyzing"}

RunState = str


class RunConflictError(Exception):
    """The request does not fit what is going on: a run is active, or an undo is stale."""


class _StopError(Exception):
    def __init__(self, status: str, error: AgentError | None = None) -> None:
        super().__init__(status)
        self.status = status
        self.error = error


@dataclass
class _Active:
    project_id: str
    conversation_id: str
    cancel: CancelToken
    thread: threading.Thread | None = None


class ConversationRuntime:
    def __init__(
        self,
        session_factory: Callable[[], Session] | None = None,
        registry: ToolRegistry | None = None,
        resources: ResourceManager | None = None,
        skills: SkillRegistry | None = None,
    ) -> None:
        if session_factory is None:
            from app.db.session import SessionLocal

            session_factory = SessionLocal
        if registry is None:
            from app.tools.studio import REGISTRY

            registry = REGISTRY
        self.session_factory = session_factory
        self.registry = registry
        self._resources = resources
        self._skills = skills
        self.events = RunEventHub()
        self._active: dict[str, _Active] = {}
        self._lock = threading.Lock()

    @property
    def resources(self) -> ResourceManager:
        # Shared with the orchestrator: both draw on the same machine.
        if self._resources is None:
            from app.agents.orchestrator import get_orchestrator

            self._resources = get_orchestrator().resources
        return self._resources

    @property
    def skills(self) -> SkillRegistry:
        return self._skills or get_skills()

    # Starting and stopping

    def is_active(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._active

    def find_duplicate(self, db: Session, conversation_id: str, client_id: str) -> AgentRun | None:
        return db.scalars(
            select(AgentRun).where(
                AgentRun.conversation_id == conversation_id, AgentRun.client_id == client_id
            )
        ).first()

    def start(
        self,
        db: Session,
        project: Project,
        conversation: AgentConversation,
        content: str,
        *,
        client_id: str | None = None,
        session_id: int | None = None,
        selected_track_ids: list[int] | None = None,
    ) -> tuple[AgentRun, AgentMessage, bool]:
        """Save the message and start answering it. Returns (run, message, duplicate).

        Raises ``AgentError`` if the provider cannot run now, ``RunConflictError`` if the
        assistant is already working in this project, and ``LookupError`` for an unknown
        session or track.
        """
        client_id = client_id or new_id()
        existing = self.find_duplicate(db, conversation.id, client_id)
        if existing is not None:
            return existing, self._user_message(db, existing), True
        try:
            facts = load_facts(db, project.id, session_id)
        except LookupError:
            raise LookupError("Session not found") from None
        selected = list(dict.fromkeys(selected_track_ids or []))
        if any(facts.track(track_id) is None for track_id in selected):
            raise LookupError("A selected track is not in this session")
        self._check_ready(cast(ProviderId, conversation.provider))

        run_id = new_id()
        active = _Active(project.id, conversation.id, CancelToken())
        with self._lock:
            if any(item.project_id == project.id for item in self._active.values()):
                raise RunConflictError("The assistant is still working on the last message")
            self._active[run_id] = active
        try:
            position = conversations.next_position(db, conversation.id)
            run = AgentRun(
                id=run_id,
                conversation_id=conversation.id,
                project_id=project.id,
                session_id=facts.session_id,
                client_id=client_id,
                provider=conversation.provider,
                model=conversations.resolve_model(
                    project, cast(ProviderId, conversation.provider), conversation.model
                ),
                state="preparing_context",
                selected_track_ids=selected,
                worker_pid=os.getpid(),
            )
            message = AgentMessage(
                conversation_id=conversation.id,
                position=position,
                role="user",
                content=content,
                run_id=run_id,
                selected_track_ids=selected,
            )
            reply = AgentMessage(
                conversation_id=conversation.id,
                position=position + 1,
                role="assistant",
                content="",
                run_id=run_id,
            )
            db.add_all([run, message, reply])
            if conversation.title == conversations.DEFAULT_TITLE and content.strip():
                conversation.title = content.strip().splitlines()[0][: conversations.TITLE_CHARS]
            conversation.updated_at = utcnow()
            try:
                db.commit()
            except IntegrityError:
                # The same message arrived twice at the same moment; the other one won.
                db.rollback()
                existing = self.find_duplicate(db, conversation.id, client_id)
                if existing is None:
                    raise
                with self._lock:
                    self._active.pop(run_id, None)
                return existing, self._user_message(db, existing), True
            log = self.events.open(run_id, self.session_factory)
            job = _Run(self, run_id, reply.id, content, active.cancel, log)
            active.thread = threading.Thread(
                target=self._work, args=(job,), name=f"assistant-{run_id[:8]}", daemon=True
            )
            active.thread.start()
        except BaseException:
            with self._lock:
                self._active.pop(run_id, None)
            raise
        return run, message, False

    def _user_message(self, db: Session, run: AgentRun) -> AgentMessage:
        return db.scalars(
            select(AgentMessage).where(AgentMessage.run_id == run.id, AgentMessage.role == "user")
        ).one()

    def _check_ready(self, provider_id: ProviderId) -> None:
        provider = providers.get_provider(provider_id)
        status = providers.availability(provider, load_config())
        if not status.available:
            raise AgentError(
                status.error_code or "unavailable",
                status.message or f"{provider.info.name} is not available",
            )

    def _work(self, job: "_Run") -> None:
        try:
            job.run()
        finally:
            # Inactive before the log closes: a client that sees the end can send again.
            with self._lock:
                self._active.pop(job.run_id, None)
            job.finish_events()

    def cancel_run(self, run_id: str) -> bool:
        with self._lock:
            active = self._active.get(run_id)
        if active is None:
            return False
        active.cancel.cancel("user")
        return True

    def cancel_conversation(self, conversation_id: str, *, wait: float = 0.0) -> bool:
        return self._cancel(lambda active: active.conversation_id == conversation_id, wait)

    def cancel_project(self, project_id: str, *, wait: float = 0.0) -> bool:
        return self._cancel(lambda active: active.project_id == project_id, wait)

    def _cancel(self, matches: Callable[[_Active], bool], wait: float) -> bool:
        with self._lock:
            found = [active for active in self._active.values() if matches(active)]
        for active in found:
            active.cancel.cancel("user")
            if wait and active.thread is not None:
                active.thread.join(timeout=wait)
        return bool(found)

    def recover(self) -> int:
        with self.session_factory() as db:
            return conversations.recover_interrupted(db, self.is_active)

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._lock:
            running = list(self._active.values())
        for active in running:
            active.cancel.cancel("user")
        for active in running:
            if active.thread is not None:
                active.thread.join(timeout=timeout)

    # Decisions

    def accept(self, db: Session, run: AgentRun) -> AgentRun:
        if run.state in conversations.ACTIVE_STATES or not run.changes:
            raise RunConflictError("There is no finished change to accept")
        if run.decision == "rejected":
            raise RunConflictError("These changes were already undone")
        run.decision = "accepted"
        if run.state == "awaiting_review":
            run.state = "completed"
        db.commit()
        return run

    def reject(self, db: Session, project: Project, run: AgentRun) -> AgentRun:
        """Put the mixer back to where it was before the run, as a new revision."""
        if run.decision == "rejected":
            return run
        if run.state in conversations.ACTIVE_STATES or not run.changes or not run.snapshot:
            raise RunConflictError("There is no finished change to undo")
        session = db.get(AudioSession, run.session_id) if run.session_id else None
        if session is None:
            raise RunConflictError("The session no longer exists")
        db.refresh(session)
        stale = RunConflictError(
            "The session was also changed by something else, so undoing the assistant's edit "
            "would undo that too. Adjust the settings in the mixer instead."
        )
        if not conversations.only_change(run) or session.revision != run.output_revision:
            raise stale
        try:
            before = version_history.at_revision(
                db, session.id, int(run.snapshot["settings"].get("revision") or 0)
            )
            with version_history.source(
                kind="restore",
                parent_id=before.id if before else None,
                summary="Rejected the assistant's changes",
            ):
                revision = track_service.restore_mix_settings(
                    db,
                    project,
                    session,
                    run.snapshot["settings"],
                    expected_revision=session.revision,
                )
        except session_service.RevisionConflictError:
            raise stale from None
        run.decision = "rejected"
        run.output_revision = revision
        if run.state == "awaiting_review":
            run.state = "completed"
        db.commit()
        return run


class _Run:
    """The state of one run while its thread works on it."""

    def __init__(
        self,
        runtime: ConversationRuntime,
        run_id: str,
        reply_id: str,
        content: str,
        cancel: CancelToken,
        log: RunEventLog,
    ) -> None:
        self.rt = runtime
        self.run_id = run_id
        self.reply_id = reply_id
        self.content = content
        self.cancel = cancel
        self.log = log
        self.state: RunState = "preparing_context"
        self.texts: list[str] = []
        self.partial: list[str] = []
        self.tool_calls: list[dict[str, Any]] = []
        self.notices: list[str] = []
        self.changes: list[dict[str, Any]] = []
        self.bus_names: dict[str, str] = {}
        self.preview: RunPreview | None = None
        self.evaluation: EvaluationReport | None = None
        # What the provider reported; None until it reports something.
        self.input_tokens: int | None = None
        self.output_tokens: int | None = None
        self.iterations = 0
        self.last_event: tuple[str, dict[str, Any]] | None = None

        with runtime.session_factory() as db:
            run = db.get_one(AgentRun, run_id)
            conversation = db.get_one(AgentConversation, run.conversation_id)
            self.project_id = run.project_id
            self.conversation_id = run.conversation_id
            self.session_id = cast(int, run.session_id)
            self.selected = list(run.selected_track_ids)
            self.named: list[str] = []
            self.model = run.model
            self.provider_id = cast(ProviderId, run.provider)
            self.provider_session_id = conversation.provider_session_id
            self.config: AssistantConfig = load_config()
            self.policy: AgentPolicy = effective_policy(self.config)
        self.provider = providers.get_provider(self.provider_id)
        self.deadline = time.monotonic() + self.policy.limits.timeout_seconds

    # Small helpers

    def update(self, **values: Any) -> None:
        with self.rt.session_factory() as db:
            run = db.get(AgentRun, self.run_id)
            if run is None:  # the conversation was deleted
                self.cancel.cancel("user")
                return
            for key, value in values.items():
                setattr(run, key, value)
            db.commit()

    def to(self, state: RunState) -> None:
        if state != self.state:
            self.state = state
            self.update(state=state)
            self.log.emit("state.changed", {"state": state})

    def check(self) -> None:
        if self.cancel.cancelled:
            if self.cancel.reason == "timeout":
                raise _StopError(
                    "failed",
                    AgentError(
                        "timeout",
                        "The assistant ran out of time "
                        f"({self.policy.limits.timeout_seconds:g} s). Changes it already made "
                        "are kept; you can undo them.",
                        retryable=True,
                    ),
                )
            raise _StopError("cancelled")

    def notice(self, message: str, level: str = "info") -> None:
        self.notices.append(message)
        self.log.emit("notice", {"level": level, "message": message})

    def text(self) -> str:
        parts = [t for t in self.texts if t]
        if self.partial:
            parts.append("".join(self.partial))
        return "\n\n".join(parts)

    def say(self, text: str) -> None:
        """An answer Mixsmith writes itself, without a model."""
        self.texts.append(text)
        self.log.delta(text)
        self.log.emit("message.completed", {"text": text})

    def save_reply(self, status: str | None = None, error: AgentError | None = None) -> None:
        with self.rt.session_factory() as db:
            reply = db.get(AgentMessage, self.reply_id)
            if reply is None:
                return
            reply.content = self.text()
            reply.tool_calls = list(self.tool_calls)
            reply.notices = list(self.notices)
            reply.status = status
            reply.error = _error_json(error)
            conversation = db.get(AgentConversation, self.conversation_id)
            if conversation is not None:
                conversation.updated_at = utcnow()
            db.commit()

    # The run

    def run(self) -> None:
        timer = threading.Timer(
            max(0.0, self.deadline - time.monotonic()), lambda: self.cancel.cancel("timeout")
        )
        timer.daemon = True
        timer.start()
        status, error = "completed", None
        try:
            self.answer()
            self.check()
        except _StopError as stop:
            status, error = stop.status, stop.error
        except AgentError as exc:
            status, error = "failed", exc
        except ResourceUnavailableError as exc:
            status = "cancelled" if self.cancel.reason == "user" else "failed"
            error = (
                None if status == "cancelled" else AgentError("timeout", str(exc), retryable=True)
            )
        except Exception:
            logger.exception("Assistant run %s failed", self.run_id)
            status = "failed"
            error = AgentError("provider_error", "The assistant failed unexpectedly")
        finally:
            timer.cancel()
        self.close(status, error)

    def close(self, status: str, error: AgentError | None) -> None:
        state = "awaiting_review" if status == "completed" and self.preview else status
        try:
            self.save_reply(status, error)
            self.update(
                state=state,
                error=_error_json(error),
                output_revision=self.changes[-1]["revision"] if self.changes else None,
                iterations=self.iterations,
                tool_calls=len(self.tool_calls),
                input_tokens=self.input_tokens,
                output_tokens=self.output_tokens,
                finished_at=utcnow(),
            )
        except Exception:
            logger.exception("Could not save the end of run %s", self.run_id)
        data: dict[str, Any] = {
            "state": state,
            "changes": len(self.changes),
            "usage": {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens},
        }
        if error is not None:
            data["error"] = _error_json(error)
        self.state = state
        # Sent by finish_events, once the project accepts a new message.
        self.last_event = (f"run.{status}", data)

    def finish_events(self) -> None:
        if self.last_event is not None:
            self.log.emit(*self.last_event)
        self.log.close()

    def answer(self) -> None:
        info = self.provider.info
        self.log.emit(
            "run.started",
            {
                "conversation_id": self.conversation_id,
                "provider": self.provider_id,
                "model": self.model,
                "inference": info.inference,
            },
        )
        self.log.emit("state.changed", {"state": self.state})
        with self.rt.session_factory() as db:
            facts = load_facts(db, self.project_id, self.session_id)
            previous, skills = self.previous_request(db)
        self.update(base_revision=facts.revision)
        intent = detect(
            self.content,
            facts,
            selected_track_ids=self.selected,
            previous=previous,
            previous_skills=skills,
        )
        chosen = self.rt.skills.select(intent.skills)
        self.update(intents=list(intent.intents), skills=intent.skills)
        self.log.emit(
            "skill.selected",
            {
                "intents": intent.intents,
                "skills": [{"name": skill.name, "title": skill.title} for skill in chosen],
                "track_ids": self.selected or intent.mentioned_track_ids,
            },
        )
        self.propose_preference()
        if self.undo(intent):
            return
        if intent.ambiguous_track_ids:
            self.ask_which(facts, intent.ambiguous_track_ids)
            return
        self.work(facts, intent)

    def previous_request(self, db: Session) -> tuple[list[Intent], list[str]]:
        """What the last message was about, and the skills it used that still exist."""
        last = db.scalars(
            select(AgentRun)
            .where(AgentRun.conversation_id == self.conversation_id, AgentRun.id != self.run_id)
            .order_by(AgentRun.created_at.desc())
            .limit(1)
        ).first()
        if last is None:
            return [], []
        known = set(self.rt.skills.names())
        return cast(list[Intent], list(last.intents)), [s for s in last.skills if s in known]

    def previous_exchange(self) -> str:
        """The last request and its answer, which a follow-up such as "do it" refers to."""
        with self.rt.session_factory() as db:
            rows = db.scalars(
                select(AgentMessage.content)
                .where(
                    AgentMessage.conversation_id == self.conversation_id,
                    AgentMessage.run_id.is_distinct_from(self.run_id),
                )
                .order_by(AgentMessage.position.desc())
                .limit(2)
            ).all()
        return "\n".join(reversed(rows))

    def propose_preference(self) -> None:
        text = preference_in(self.content)
        if text is None:
            return
        with self.rt.session_factory() as db:
            row = conversations.propose_preference(db, self.project_id, text)
            if row is not None:
                self.log.emit("preference.proposed", {"id": row.id, "text": row.text})

    def undo(self, intent: IntentResult) -> bool:
        """ "Undo that" needs no model: put back the last change of this conversation."""
        text = normalize(self.content)
        if (
            intent.intents != ["revision_management"]
            or not UNDO.search(text)
            or UNDO_QUESTION.search(text)
        ):
            return False
        with self.rt.session_factory() as db:
            for run in db.scalars(
                select(AgentRun)
                .where(AgentRun.conversation_id == self.conversation_id, AgentRun.id != self.run_id)
                .order_by(AgentRun.created_at.desc())
            ):
                if run.changes and run.decision != "rejected":
                    project = db.get_one(Project, self.project_id)
                    changes = "; ".join(c["text"] for c in run.changes)
                    try:
                        self.rt.reject(db, project, run)
                    except RunConflictError as exc:
                        self.say(str(exc))
                        return True
                    self.say(
                        f"Undone: {changes}. The mixer is back to its settings from before that "
                        f"change (now revision {run.output_revision})."
                    )
                    return True
        self.say("There is no change from this conversation left to undo.")
        return True

    def ask_which(self, facts: SessionFacts, track_ids: list[int]) -> None:
        names = [track.name for track in facts.tracks if track.id in track_ids]
        listed = ", ".join(names[:-1]) + f" or {names[-1]}"
        self.say(
            f"Which track do you mean: {listed}? Nothing has changed yet. Name it, or select it "
            "in the mixer and send the message again."
        )

    # Working with the provider

    def work(self, facts: SessionFacts, intent: IntentResult) -> None:
        previous = self.previous_exchange() if intent.follow_up else ""
        self.named = named_tools(self.content, intent, previous)
        tools = select_tools(
            self.content, intent, facts, self.rt.registry, self.rt.skills, previous=previous
        )
        toolbox = Toolbox(
            self.rt.registry,
            self.rt.session_factory,
            project_id=self.project_id,
            session_id=self.session_id,
            allowed=tools,
            max_calls=self.config.ollama.max_tool_calls,
            revision=facts.revision,
            resources=self.rt.resources,
            cancel=self.cancel,
            deadline=self.deadline,
            run_id=self.run_id,
            explanation=self.content[:EXPLANATION_CHARS],
        )
        if intent.may_change:
            self.take_snapshot()
        self.converse(self.content, intent, toolbox)
        seen: set[tuple[str, ...]] = set()
        changes = 0
        while len(self.changes) > changes:
            changes = len(self.changes)
            self.iterations += 1
            self.check()
            report = self.evaluate(facts, intent)
            if report is None or report.passed:
                return
            findings = tuple(sorted(report.regressions))
            # Stop when correcting did not help, or there is nothing left to correct with.
            if (
                findings in seen
                or self.iterations > self.policy.limits.max_refinements
                or toolbox.exhausted
            ):
                return
            seen.add(findings)
            problems = "; ".join(check.message for check in report.checks if not check.passed)
            self.notice(f"Measured after the change: {problems}. Asking for a correction.")
            self.converse(
                "Mixsmith measured the result of your changes and found a technical problem: "
                f"{problems}. The original request was: {self.content}\nCorrect it with the "
                "smallest change, or say why it should stay.",
                intent,
                toolbox,
            )

    def take_snapshot(self) -> None:
        with self.rt.session_factory() as db:
            session = db.get_one(AudioSession, self.session_id)
            project = db.get_one(Project, self.project_id)
            settings = track_service.capture_mix_settings(session)
            snapshot = {"settings": settings, "mix": renders.snapshot(project, session)}
        self.bus_names = {b["id"]: str(b["name"]) for b in snapshot["mix"]["buses"]}
        self.update(snapshot=snapshot)

    def window(self) -> int:
        if self.provider_id == "codex":
            return CODEX_WINDOW
        window = self.config.ollama.context_tokens
        if (
            window > SMALL_WINDOW
            and self.policy.profile.unload_model_under_pressure
            and self.rt.resources.memory().pressure == "critical"
        ):
            self.notice("Memory is very low, so the assistant works with a smaller context.")
            return SMALL_WINDOW
        return window

    def context(
        self, message: str, intent: IntentResult, tools: list[str], window: int, level: int
    ) -> BuiltContext:
        """Read the project again and build the context for it, so it is never stale."""
        with self.rt.session_factory() as db:
            facts = load_facts(db, self.project_id, self.session_id)
            measurements = load_measurements(db, facts)
            project = db.get_one(Project, self.project_id)
            preferences = [
                row.text
                for row in conversations.list_preferences(db, project)
                if row.status == "confirmed"
            ]
            preferences += facts.preferences
            history, actions, decisions = self.history(db)
            conversation = db.get_one(AgentConversation, self.conversation_id)
            old = Summary.model_validate(conversation.summary) if conversation.summary else None
            built = build(
                ContextInput(
                    message=message,
                    facts=facts,
                    intent=intent,
                    skills=self.rt.skills.select(intent.skills),
                    tools=tools,
                    selected_track_ids=self.selected,
                    measurements=measurements,
                    preferences=preferences,
                    summary=old,
                    history=history,
                    actions=actions,
                    decisions=decisions,
                    named=self.named,
                ),
                Budget.local(window),
                self.rt.registry,
                min_level=level,
            )
            if built.summary is not None and built.summary != old:
                conversation.summary = built.summary.model_dump()
                db.commit()
        self.log.emit(
            "context.ready",
            {
                "revision": facts.revision,
                "tokens": built.tokens,
                "budget": built.budget,
                "tools": built.tools,
                "messages": len(built.history),
                "summarized": built.summary is not None and bool(built.summary.text()),
                "reduced": built.dropped,
            },
        )
        return built

    def history(self, db: Session) -> tuple[list[StoredMessage], dict[int, str], list[str]]:
        runs = {
            run.id: run
            for run in db.scalars(
                select(AgentRun)
                .where(AgentRun.conversation_id == self.conversation_id)
                .order_by(AgentRun.created_at)
            )
        }
        items: list[StoredMessage] = []
        actions: dict[int, str] = {}
        for row in conversations.messages(db, self.conversation_id):
            if row.run_id == self.run_id:
                continue
            run = runs.get(row.run_id or "")
            content = row.content
            if row.role == "assistant" and row.status != "completed" and run and run.changes:
                # So "continue" does not repeat what a stopped or failed run already did.
                done = "; ".join(change["text"] for change in run.changes)
                state = "undone since" if run.decision == "rejected" else "already applied"
                content = f"{content}\n(Stopped before finishing. Changes {state}: {done})".strip()
            if not content:
                continue
            items.append(StoredMessage(row.position, row.role, content))
            if row.role == "assistant" and run is not None and run.changes:
                done = "; ".join(change["text"] for change in run.changes)
                suffix = f" ({run.decision} by the user)" if run.decision else ""
                actions[row.position] = f"{done}{suffix}, revision {run.output_revision}"
        decisions = [
            f"{run.decision}: " + "; ".join(change["text"] for change in run.changes)
            for run in runs.values()
            if run.decision and run.changes
        ]
        return items, actions, decisions[-4:]

    def slot(self) -> AbstractContextManager[None]:
        if self.provider.info.inference != "local":
            return contextlib.nullcontext()
        return self._waiting_slot("inference")

    @contextlib.contextmanager
    def _waiting_slot(self, kind: Any) -> Iterator[None]:
        with self.rt.resources.slot(
            kind, self.cancel, self.deadline, on_wait=lambda message: self.notice(message)
        ):
            yield

    def converse(self, message: str, intent: IntentResult, toolbox: Toolbox) -> None:
        """One provider turn, retried only while it has not shown or done anything."""
        window, level, retries = self.window(), 0, 0
        while True:
            self.check()
            self.to("preparing_context")
            built = self.context(message, intent, list(toolbox.ordered), window, level)
            toolbox.restrict(built.tools)
            self.to("planning")
            try:
                self.turn(message, built, window, toolbox)
                return
            except AgentError as exc:
                self.check()
                fresh = not self.tool_calls and not self.partial and not self.texts
                if not (fresh and retries < MAX_RETRIES):
                    raise
                if exc.code == "context_overflow" and level < 3:
                    level += 1
                elif exc.code == "out_of_memory" and window > SMALL_WINDOW:
                    window = SMALL_WINDOW
                    self.notice(
                        "The model did not fit in memory. Trying again with a smaller context.",
                        "warning",
                    )
                elif exc.code == "unavailable" and exc.retryable:
                    self.cancel.wait(RETRY_WAIT_SECONDS * (retries + 1))
                else:
                    raise
                retries += 1

    def turn(self, message: str, built: BuiltContext, window: int, toolbox: Toolbox) -> None:
        turn = AgentTurn(
            project_id=self.project_id,
            prompt=message,
            config=self.config,
            model=self.model,
            history=built.history,
            provider_session_id=self.provider_session_id,
            conversation_id=self.conversation_id,
            instructions=built.instructions,
            instructions_without_tools=built.instructions_without_tools,
            context=built.context,
            toolbox=toolbox,
            num_ctx=window,
            keep_alive=self.policy.keep_alive,
            inference_slot=self.slot,
        )
        failure: AgentError | None = None
        done: Done | None = None
        for event in self.provider.run_turn(turn, self.cancel):
            if isinstance(event, SessionStarted):
                self.session_started(event)
            elif isinstance(event, TextDelta):
                self.partial.append(event.text)
                self.log.delta(event.text)
            elif isinstance(event, AssistantMessage):
                self.partial = []
                if event.text.strip():
                    self.texts.append(event.text)
                    self.log.emit("message.completed", {"text": event.text})
            elif isinstance(event, ToolCallStarted):
                self.tool_started(event)
            elif isinstance(event, ToolCallFinished):
                self.tool_finished(event)
            elif isinstance(event, Notice):
                self.notice(event.message, event.level)
            elif isinstance(event, UsageUpdate):
                self.log.emit(
                    "usage.updated",
                    {
                        "input_tokens": add_counts(self.input_tokens, event.usage.input_tokens),
                        "output_tokens": add_counts(self.output_tokens, event.usage.output_tokens),
                    },
                )
            elif isinstance(event, ErrorEvent):
                failure = AgentError(
                    event.code, event.message, retryable=event.retryable, **event.details
                )
            elif isinstance(event, Done):
                done = event
                usage = event.usage
                if usage is not None and event.usage_is_session_total:
                    usage = self.usage_since_last_turn(usage)
                if usage is not None:
                    self.input_tokens = add_counts(self.input_tokens, usage.input_tokens)
                    self.output_tokens = add_counts(self.output_tokens, usage.output_tokens)
        if self.partial:
            # Text of a message that never completed (stopped or failed) is kept as shown.
            self.texts.append("".join(self.partial))
            self.partial = []
        self.check()
        if failure is not None:
            raise failure
        if done is not None and done.status == "cancelled":
            raise _StopError("cancelled")
        if done is not None and done.status == "failed":
            raise AgentError("provider_error", "The assistant could not finish the answer")

    def session_started(self, event: SessionStarted) -> None:
        with self.rt.session_factory() as db:
            conversation = db.get(AgentConversation, self.conversation_id)
            if conversation is None:
                return
            if event.provider_session_id:
                if event.provider_session_id != conversation.provider_session_id:
                    # A new provider session counts its tokens from zero.
                    conversation.session_usage = {"input_tokens": 0, "output_tokens": 0}
                self.provider_session_id = event.provider_session_id
                conversation.provider_session_id = event.provider_session_id
            if event.model and not conversation.model:
                conversation.model = event.model
            db.commit()

    def usage_since_last_turn(self, total: Usage) -> Usage | None:
        """This turn's part of a session total. Turns that ended without a report (stopped
        or failed) are part of the next one. None if the earlier total is unknown."""
        with self.rt.session_factory() as db:
            conversation = db.get(AgentConversation, self.conversation_id)
            if conversation is None:
                return None
            before = conversation.session_usage
            conversation.session_usage = total.model_dump()
            db.commit()
        if before is None:
            return None

        def since(count: int | None, earlier: int | None) -> int | None:
            if count is None or earlier is None:
                return None
            # Codex can restart its counters when it compacts a thread.
            return count - earlier if count >= earlier else count

        return Usage(
            input_tokens=since(total.input_tokens, before.get("input_tokens")),
            output_tokens=since(total.output_tokens, before.get("output_tokens")),
        )

    # Tools

    def tool_started(self, event: ToolCallStarted) -> None:
        category = (
            self.rt.registry.get(event.name).category
            if event.name in self.rt.registry.names()
            else "project"
        )
        self.to(STATE_FOR.get(category, "executing_tool"))
        track_id = event.arguments.get("track_id")
        self.tool_calls.append(
            {
                "call_id": event.call_id,
                "name": event.name,
                "arguments": event.arguments,
                "ok": None,
                "summary": None,
            }
        )
        self.log.emit(
            "tool.started",
            {
                "call_id": event.call_id,
                "name": event.name,
                "arguments": event.arguments,
                "track_ids": [track_id] if isinstance(track_id, int) else [],
            },
        )

    def tool_finished(self, event: ToolCallFinished) -> None:
        call = next((c for c in reversed(self.tool_calls) if c["call_id"] == event.call_id), None)
        summary = event.summary
        if call is not None:
            if event.ok:
                change = self.record_change(event.name, call["arguments"])
                summary = change or summary
            call["ok"], call["summary"] = event.ok, summary
        data = {"call_id": event.call_id, "name": event.name, "summary": summary}
        if event.ok:
            self.log.emit("tool.completed", data)
        else:
            self.log.emit("tool.failed", {**data, "error_code": event.error_code})
        self.save_reply()
        self.to("planning")

    def record_change(self, tool: str, arguments: dict[str, Any]) -> str | None:
        """Note a session change in the run at once, so it can be undone whatever happens
        next. Returns a line describing it."""
        if tool not in self.rt.registry.names() or not changes_session(
            tool, read_only=self.rt.registry.get(tool).read_only
        ):
            return None
        with self.rt.session_factory() as db:
            facts = load_facts(db, self.project_id, self.session_id)
        # Kept over the whole run, so a bus that was just removed still has its name.
        self.bus_names |= {bus["id"]: str(bus["name"]) for bus in facts.buses}
        track_id = arguments.get("track_id")
        track = facts.track(track_id) if isinstance(track_id, int) else None
        several = [facts.track(i) for i in arguments.get("track_ids") or [] if isinstance(i, int)]
        tracks = [track] if track else [t for t in several if t is not None]
        change = {
            "tool": tool,
            "track_id": track.id if track else None,
            "track": ", ".join(t.name for t in tracks) or None,
            "tracks": {t.id: t.name for t in tracks},
            "bus": self.bus_names.get(str(arguments.get("bus_id"))),
            "arguments": arguments,
            "revision": facts.revision,
        }
        change["text"] = describe_change(change)
        self.changes.append(change)
        self.update(changes=list(self.changes), output_revision=facts.revision)
        return cast(str, change["text"])

    # Preview and evaluation

    def evaluate(self, facts: SessionFacts, intent: IntentResult) -> EvaluationReport | None:
        """Render the same stretch before and after the changes and compare them."""
        self.relieve_memory()
        window = min(self.policy.profile.analysis_window_seconds, max(facts.duration_seconds, 0.1))
        # The middle of a song says more about it than its intro, and a change to one part of
        # the song is only heard there. Later attempts keep the place, to compare with the
        # same "before".
        start = self.preview.start_seconds if self.preview else self.preview_start(facts, window)
        affected = {i: name for c in self.changes for i, name in c["tracks"].items()}
        with self.rt.session_factory() as db:
            run = db.get_one(AgentRun, self.run_id)
            snapshot = cast(dict[str, Any], run.snapshot)
            after_revision = session_service.current_revision(db, self.session_id)
        base_revision = int(snapshot["settings"]["revision"])
        preview = RunPreview(
            before_render_id=self.preview.before_render_id if self.preview else None,
            before_revision=base_revision,
            after_revision=after_revision or base_revision,
            start_seconds=start,
            duration_seconds=round(window, 3),
            affected_tracks=[TrackRef(id=i, name=name) for i, name in affected.items()],
            changes=[c["text"] for c in self.changes],
            before=self.preview.before if self.preview else {},
        )
        report: EvaluationReport | None = None
        if not facts.tracks:
            preview.problem = "There is no audio in this session to preview"
        else:
            self.to("rendering")
            try:
                if preview.before_render_id is None:
                    preview.before_render_id, preview.before = self.render(
                        "before", start, window, mix=snapshot["mix"], revision=base_revision
                    )
                preview.after_render_id, preview.after = self.render("after", start, window)
            except _RenderError as exc:
                preview.problem = str(exc)
                self.notice(
                    f"The preview could not be rendered: {exc}. The changes are kept; you can "
                    "undo them.",
                    "warning",
                )
        if preview.after_render_id is not None:
            self.to("evaluating")
            report = EvaluationRole().evaluate(
                preview.before,
                preview.after,
                ExpectedOutcome(),
                ValidationRequirements(true_peak_ceiling_dbtp=facts.settings.true_peak_ceiling_db),
                loudness_change_intended="mastering" in intent.intents
                or bool(LOUDER.search(normalize(self.content))),
            )
            preview.passed = report.passed
            preview.checks = [
                PreviewCheck(name=c.name, passed=c.passed, message=c.message) for c in report.checks
            ]
            self.log.emit(
                "evaluation.completed",
                {"passed": report.passed, "checks": [c.model_dump() for c in preview.checks]},
            )
        self.preview = preview
        self.evaluation = report
        self.update(preview=preview.model_dump(mode="json"))
        self.log.emit("preview.ready", {"preview": preview.model_dump(mode="json")})
        return report

    def preview_start(self, facts: SessionFacts, window: float) -> float:
        start = (facts.duration_seconds - window) / 2
        places = [c["arguments"] for c in self.changes if c["tool"] == "set_section_level"]
        if places:
            sections = (facts.song or {}).get("sections", {})
            named = {name.casefold(): span[0] for name, span in sections.items()}
            at = places[0].get("start_seconds")
            if at is None:
                at = named.get(str(places[0].get("section")).strip().casefold(), start)
            # Some of what comes before, so the step in level can be heard.
            start = at - window / 4
        return round(max(0.0, min(start, facts.duration_seconds - window)), 3)

    def render(
        self,
        side: str,
        start: float,
        duration: float,
        *,
        mix: dict[str, Any] | None = None,
        revision: int | None = None,
    ) -> tuple[str, dict[str, Any]]:
        self.check()
        began = time.monotonic()
        with self._waiting_slot("dsp"), self.rt.session_factory() as db:
            project = db.get_one(Project, self.project_id)
            session = db.get_one(AudioSession, self.session_id)
            render = renders.create_render(
                db,
                project,
                session,
                RenderCreate(kind="preview", start_seconds=start, duration_seconds=duration),
                mix=mix,
                mix_revision=revision,
            )
            self.log.emit("render.started", {"render_id": render.id, "side": side})
            while render.status in ("queued", "running"):
                renders.wait_for(db, render, timeout=0.5)
                if self.cancel.cancelled:
                    renders.cancel_render(db, render)
                    self.check()
                if render.status in ("queued", "running"):
                    # The mixer reports no percentage, so only elapsed time is honest.
                    self.log.emit(
                        "render.progress",
                        {
                            "render_id": render.id,
                            "side": side,
                            "elapsed_seconds": round(time.monotonic() - began, 1),
                        },
                        store=False,
                    )
            if render.status != "done":
                raise _RenderError(render.error or "the render failed")
            metrics = analysis_metrics(render.analysis)
            self.log.emit("render.completed", {"render_id": render.id, "side": side})
            return render.id, metrics

    def relieve_memory(self) -> None:
        """On a small machine, free the local model before heavy audio work."""
        if (
            self.provider_id == "ollama"
            and self.model
            and self.policy.profile.unload_model_under_pressure
            and self.rt.resources.memory().pressure in ("warning", "critical")
            and self.provider.unload_model(self.config, self.model)
        ):
            self.notice(f"Memory is tight: unloaded {self.model} before rendering.")


class _RenderError(Exception):
    pass


def _error_json(error: AgentError | None) -> dict[str, Any] | None:
    if error is None:
        return None
    return {"code": error.code, "message": error.message, "retryable": error.retryable}


_runtime: ConversationRuntime | None = None
_runtime_lock = threading.Lock()


def get_runtime() -> ConversationRuntime:
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            _runtime = ConversationRuntime()
        return _runtime


def set_runtime(runtime: ConversationRuntime | None) -> ConversationRuntime | None:
    """Replace the runtime (tests). Returns the one it replaced."""
    global _runtime
    with _runtime_lock:
        previous, _runtime = _runtime, runtime
    return previous
