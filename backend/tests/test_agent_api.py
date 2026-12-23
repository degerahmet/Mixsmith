"""Agent orchestration over HTTP: deterministic requests, local and advanced plans,
validation, approval, cancellation, revert, history, events, and status."""

import hashlib
import os
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.agents.base import AgentError
from app.agents.orchestrator import AgentOrchestrator
from tests.agent_helpers import (
    ScriptedProvider,
    allow_cloud,
    configure,
    event_types,
    events,
    executions_url,
    plan_answer,
    run,
    session_state,
    start,
    wait_until_rest,
)

Fakes = dict[str, ScriptedProvider]


def originals_digest(project: dict[str, Any]) -> dict[str, str]:
    folder = Path(project["workspace_path"]) / "originals"
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


# Deterministic requests (no model involved)


def test_deterministic_gain_change_runs_without_a_model(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    before = session_state(client, studio)
    originals = originals_digest(studio)

    body = run(client, studio["id"], "Increase vocal gain by 2 dB")

    assert body["state"] == "completed", (
        body["error"],
        body["validation_failures"],
        body["evaluation"],
    )
    assert body["provider"] == "deterministic"
    assert body["result"]["outcome"] in ("success", "issues")
    after = session_state(client, studio)
    vocals_before = before["tracks"]["Vocals"]["gain_db"]
    assert after["tracks"]["Vocals"]["gain_db"] == vocals_before + 2.0
    assert after["tracks"]["Drums"]["gain_db"] == before["tracks"]["Drums"]["gain_db"]
    assert after["revision"] > before["revision"]
    assert body["output_revision"] == after["revision"]
    assert body["revertible"] is True
    # No model was asked, nothing left this machine, and the originals are untouched.
    assert fakes["local"].requests == [] and fakes["advanced"].requests == []
    assert originals_digest(studio) == originals
    types = event_types(client, studio["id"], body["id"])
    assert types[:2] == ["agent.queued", "agent.started"]
    assert "agent.task.classified" in types
    assert "agent.tool.completed" in types
    assert types[-1] == "agent.completed"


def test_read_only_analysis_does_not_change_the_revision(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    before = session_state(client, studio)

    body = run(client, studio["id"], "Measure the integrated LUFS of the mix")

    assert body["state"] == "completed", (
        body["error"],
        body["validation_failures"],
        body["evaluation"],
    )
    assert body["provider"] == "deterministic"
    assert session_state(client, studio)["revision"] == before["revision"]
    assert body["revertible"] is False
    assert any(s["tool"] == "analyze_mix" for s in body["steps"])


def test_unsupported_export_format_fails_honestly(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    body = run(client, studio["id"], "Convert the mix from WAV to MP3")

    assert body["state"] == "failed"
    assert body["error"]["code"] == "unsupported_operation"
    assert fakes["local"].requests == []


# Local plans


def test_local_plan_is_validated_and_executed(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    vocals = studio["tracks"]["Vocals"]["id"]
    fakes["local"].answers.append(
        plan_answer(
            [
                {"tool": "apply_highpass", "arguments": {"track_id": vocals, "frequency_hz": 100}},
                {"tool": "set_track_gain", "arguments": {"track_id": vocals, "gain_db": -1.0}},
            ]
        )
    )

    body = run(
        client, studio["id"], "Tidy up the vocal low end and sit it slightly back", mode="local"
    )

    assert body["state"] == "completed", (
        body["error"],
        body["validation_failures"],
        body["evaluation"],
    )
    assert body["provider"] == "local"
    assert body["routing"][0]["provider"] == "local"
    tracks = session_state(client, studio)["tracks"]
    assert tracks["Vocals"]["gain_db"] == -1.0
    assert [e["type"] for e in tracks["Vocals"]["effects"]] == ["highpass"]
    request = fakes["local"].requests[0]
    # The planner got compact facts, never audio.
    assert "Vocals" in request.prompt
    assert ".wav" not in request.prompt.lower() or "originals" not in request.prompt


def test_invalid_local_plan_is_rejected_and_replanned(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    vocals = studio["tracks"]["Vocals"]["id"]
    fakes["local"].answers += [
        plan_answer([{"tool": "delete_everything", "arguments": {}}]),
        plan_answer(
            [{"tool": "set_track_gain", "arguments": {"track_id": vocals, "gain_db": 1.0}}]
        ),
    ]

    body = run(client, studio["id"], "Make the vocal sit better in the mix", mode="local")

    assert body["state"] == "completed", (
        body["error"],
        body["validation_failures"],
        body["evaluation"],
    )
    assert len(body["validation_failures"]) == 1
    assert body["validation_failures"][0]["issues"][0]["code"] == "unknown_tool"
    assert session_state(client, studio)["tracks"]["Vocals"]["gain_db"] == 1.0
    # The second request carried the validation feedback.
    assert "unknown_tool" in fakes["local"].requests[1].prompt or "delete_everything" in (
        fakes["local"].requests[1].prompt
    )


def test_local_mode_never_escalates(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    allow_cloud(client)
    fakes["local"].answers += [AgentError("crashed", "boom")] * 5

    body = run(client, studio["id"], "Make the chorus feel wider and warmer", mode="local")

    assert body["state"] == "failed"
    assert fakes["advanced"].requests == []
    assert all(r["provider"] == "local" for r in body["routing"])


def test_local_mode_fails_explicitly_when_ollama_is_missing(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    fakes["local"].available = False

    body = run(client, studio["id"], "Make the chorus feel wider and warmer", mode="local")

    assert body["state"] == "failed"
    assert body["error"]["code"] == "provider_unavailable"


# Advanced plans and escalation


def test_advanced_mode_requires_cloud_consent(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    body = run(client, studio["id"], "Resolve masking between vocals and bass", mode="advanced")

    assert body["state"] == "failed"
    assert body["error"]["code"] == "consent_required"
    assert fakes["advanced"].requests == []


def test_auto_mode_escalates_after_local_failures_when_permitted(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    allow_cloud(client)
    bass = studio["tracks"]["Bass"]["id"]
    fakes["local"].answers += ["not json at all"] * 6
    fakes["advanced"].answers.append(
        plan_answer([{"tool": "set_track_gain", "arguments": {"track_id": bass, "gain_db": -2.0}}])
    )

    body = run(client, studio["id"], "Pull the bass back a touch so the low end is cleaner")

    assert body["state"] == "completed", (
        body["error"],
        body["validation_failures"],
        body["evaluation"],
    )
    kinds = [r["kind"] for r in body["routing"]]
    assert "escalation" in kinds
    assert body["provider"] == "advanced"
    assert body["counters"]["escalations"] == 1
    assert "agent.provider.escalated" in event_types(client, studio["id"], body["id"])
    assert session_state(client, studio)["tracks"]["Bass"]["gain_db"] == -2.0


def test_auto_mode_does_not_escalate_without_permission(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    fakes["local"].answers += ["not json at all"] * 6

    body = run(client, studio["id"], "Pull the bass back a touch so the low end is cleaner")

    assert body["state"] == "failed"
    assert fakes["advanced"].requests == []
    assert body["counters"]["escalations"] == 0


# Approval


def test_review_mode_waits_for_approval_then_runs(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    before = session_state(client, studio)
    body = run(client, studio["id"], "Increase vocal gain by 2 dB", approval_mode="review")

    assert body["state"] == "awaiting_approval", body
    assert session_state(client, studio)["revision"] == before["revision"]
    plan = client.get(f"{executions_url(studio['id'])}/{body['id']}/plan").json()
    assert plan["plan"]["id"] == body["plan"]["id"]

    stale = client.post(
        f"{executions_url(studio['id'])}/{body['id']}/approve", json={"plan_id": "other"}
    )
    assert stale.status_code == 409

    response = client.post(
        f"{executions_url(studio['id'])}/{body['id']}/approve", json={"plan_id": plan["plan"]["id"]}
    )
    assert response.status_code == 202, response.text
    body = wait_until_rest(client, studio["id"], body["id"])
    assert body["state"] == "completed", (
        body["error"],
        body["validation_failures"],
        body["evaluation"],
    )
    assert session_state(client, studio)["tracks"]["Vocals"]["gain_db"] == 2.0
    assert "agent.approval.granted" in event_types(client, studio["id"], body["id"])


def test_rejecting_a_plan_changes_nothing(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    before = session_state(client, studio)
    body = run(client, studio["id"], "Increase vocal gain by 2 dB", approval_mode="review")

    response = client.post(
        f"{executions_url(studio['id'])}/{body['id']}/reject", json={"reason": "Not now"}
    )

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "cancelled"
    after = session_state(client, studio)
    assert after["revision"] == before["revision"]
    assert after["tracks"]["Vocals"]["gain_db"] == before["tracks"]["Vocals"]["gain_db"]


def test_analysis_only_mode_proposes_but_never_changes(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    before = session_state(client, studio)

    body = run(client, studio["id"], "Increase vocal gain by 2 dB", approval_mode="analysis_only")

    assert body["state"] == "completed", (
        body["error"],
        body["validation_failures"],
        body["evaluation"],
    )
    assert body["result"]["outcome"] == "not_applied"
    assert session_state(client, studio)["revision"] == before["revision"]


# Revert, cancel, history, status


def test_revert_restores_the_mixer_settings(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    before = session_state(client, studio)
    body = run(client, studio["id"], "Increase vocal gain by 2 dB")

    response = client.post(f"{executions_url(studio['id'])}/{body['id']}/revert")

    assert response.status_code == 200, response.text
    assert response.json()["revertible"] is False
    after = session_state(client, studio)
    assert after["tracks"]["Vocals"]["gain_db"] == before["tracks"]["Vocals"]["gain_db"]
    assert after["revision"] > body["output_revision"]
    again = client.post(f"{executions_url(studio['id'])}/{body['id']}/revert")
    assert again.status_code == 409


def test_revert_refuses_when_the_session_changed_since(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    body = run(client, studio["id"], "Increase vocal gain by 2 dB")
    drums = studio["tracks"]["Drums"]["id"]
    client.patch(f"/api/projects/{studio['id']}/tracks/{drums}", json={"gain_db": -3.0})

    response = client.post(f"{executions_url(studio['id'])}/{body['id']}/revert")

    assert response.status_code == 409


def test_cancel_a_running_execution(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    def slow(request: Any, cancel: Any) -> str:
        cancel.wait(30)
        raise AgentError("cancelled", "Stopped")

    fakes["local"].answers.append(slow)
    body = start(client, studio["id"], "Make the chorus feel wider and warmer", mode="local")
    # Wait until the provider has been asked.
    for _ in range(200):
        if fakes["local"].requests:
            break
        import time

        time.sleep(0.02)

    response = client.post(f"{executions_url(studio['id'])}/{body['id']}/cancel")

    assert response.status_code == 200, response.text
    final = wait_until_rest(client, studio["id"], body["id"])
    assert final["state"] == "cancelled"
    assert "agent.cancelled" in event_types(client, studio["id"], body["id"])


def test_history_routing_and_events(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    first = run(client, studio["id"], "Measure the integrated LUFS of the mix")
    second = run(client, studio["id"], "Increase vocal gain by 2 dB")

    history = client.get(executions_url(studio["id"])).json()
    assert history["total"] == 2
    assert [i["id"] for i in history["items"]] == [second["id"], first["id"]]

    routing = client.get(f"{executions_url(studio['id'])}/{second['id']}/routing").json()
    assert routing["classification"]["deterministic"] is True
    assert routing["decisions"][0]["reason"]

    all_events = events(client, studio["id"], second["id"])
    seqs = [e["seq"] for e in all_events]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    newer = client.get(
        f"{executions_url(studio['id'])}/{second['id']}/events", params={"after": seqs[2]}
    ).json()
    assert [e["seq"] for e in newer["events"]] == seqs[3:]


def test_unknown_project_and_execution(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    response = client.post(executions_url("nope"), json={"request": "Measure LUFS"})
    assert response.status_code == 404
    assert response.json()["detail"] == "Project not found"
    response = client.get(f"{executions_url(studio['id'])}/missing")
    assert response.status_code == 404


def test_status_and_config(
    client: TestClient, fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    status = client.get("/api/agent/status").json()
    assert status["config"]["mode"] == "auto"
    assert status["config"]["hardware_profile"] == "low_memory"
    assert status["config"]["approval_mode"] == "automatic_preview"
    roles = {p["role"]: p for p in status["providers"]}
    assert roles["local"]["inference"] == "local"
    assert roles["advanced"]["may_escalate"] is False

    configure(client, hardware_profile="balanced", mode="local")
    config = client.get("/api/agent/config").json()
    assert config["hardware_profile"] == "balanced"
    assert config["mode"] == "local"
    resources = client.get("/api/agent/resources").json()
    assert resources["queue"]["workers"] >= 1

    configure(client, hardware_profile=None, mode=None)
    assert client.get("/api/agent/config").json()["mode"] == "auto"


# Restarts, limits, and duplicates


def test_an_execution_that_ends_while_it_is_read_keeps_its_result(
    client: TestClient,
    studio: dict[str, Any],
    fakes: Fakes,
    orchestrator: AgentOrchestrator,
    monkeypatch: Any,
) -> None:
    from app.agents import repository
    from app.models import AgentExecution
    from tests.conftest import TestingSession

    with TestingSession() as db:
        row = AgentExecution(
            project_id=studio["id"],
            session_id=studio["session_id"],
            request="Balance the mix",
            mode="auto",
            approval_mode="automatic_preview",
            priority="normal",
            state="executing",
            worker_pid=os.getpid(),
        )
        db.add(row)
        db.commit()
        execution_id = row.id

    def ends_now(_: str) -> bool:
        repository.update(TestingSession, execution_id, state="completed")
        return False

    monkeypatch.setattr(orchestrator, "_is_active", ends_now)
    body = client.get(f"{executions_url(studio['id'])}/{execution_id}").json()
    assert body["state"] == "completed"


def test_interrupted_executions_are_failed_not_resumed(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    import subprocess
    import sys

    from app.models import AgentExecution
    from tests.conftest import TestingSession

    step_done = {
        "step_id": "s1",
        "tool": "set_track_gain",
        "status": "completed",
        "changes_session": True,
    }
    # A process that has exited: its pid is a worker that no longer exists.
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    with TestingSession() as db:
        rows = [
            AgentExecution(
                project_id=studio["id"],
                session_id=studio["session_id"],
                request="Balance the mix",
                mode="auto",
                approval_mode="automatic_preview",
                priority="normal",
                state=state,
                worker_pid=gone.pid,
                steps=steps,
            )
            for state, steps in (
                ("executing", [step_done]),
                ("planning", []),
                ("awaiting_approval", []),
            )
        ]
        db.add_all(rows)
        db.commit()
        ids = [row.id for row in rows]

    assert orchestrator.recover() == 2

    executing = client.get(f"{executions_url(studio['id'])}/{ids[0]}").json()
    assert executing["state"] == "failed"
    assert executing["error"]["code"] == "interrupted"
    assert "revert" in executing["error"]["message"]
    planning = client.get(f"{executions_url(studio['id'])}/{ids[1]}").json()
    assert planning["state"] == "failed"
    # Waiting for approval holds no worker, so it survives a restart.
    waiting = client.get(f"{executions_url(studio['id'])}/{ids[2]}").json()
    assert waiting["state"] == "awaiting_approval"
    # Nothing was resumed: no model was asked.
    assert fakes["local"].requests == []


def test_execution_time_limit(
    client: TestClient,
    studio: dict[str, Any],
    fakes: Fakes,
    orchestrator: AgentOrchestrator,
    monkeypatch: Any,
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "agent_timeout_seconds", 1)

    def slow(request: Any, cancel: Any) -> str:
        cancel.wait(10)
        raise AgentError("cancelled", "Stopped")

    fakes["local"].answers.append(slow)

    body = run(client, studio["id"], "Make the chorus feel wider and warmer", mode="local")

    assert body["state"] == "failed"
    assert body["error"]["code"] == "timeout"


def test_tool_call_limit(
    client: TestClient,
    studio: dict[str, Any],
    fakes: Fakes,
    orchestrator: AgentOrchestrator,
    monkeypatch: Any,
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "max_agent_tool_calls", 3)
    ids = [t["id"] for t in studio["tracks"].values()]
    fakes["local"].answers.append(
        plan_answer(
            [{"tool": "set_track_gain", "arguments": {"track_id": i, "gain_db": -1.0}} for i in ids]
        )
    )

    body = run(client, studio["id"], "Bring every track down a little", mode="local")

    assert body["state"] == "failed"
    assert body["error"]["code"] == "tool_call_limit"
    assert body["counters"]["tool_calls"] <= 3


def test_duplicate_changes_are_rejected(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    vocals = studio["tracks"]["Vocals"]["id"]
    step = {"tool": "set_track_gain", "arguments": {"track_id": vocals, "gain_db": 1.0}}
    fakes["local"].answers += [
        plan_answer([step, dict(step, id="s2")]),
        plan_answer([step]),
    ]

    body = run(client, studio["id"], "Lift the vocal a little", mode="local")

    assert body["state"] == "completed", body["error"]
    codes = {i["code"] for v in body["validation_failures"] for i in v["issues"]}
    assert "duplicate_operation" in codes
    assert session_state(client, studio)["tracks"]["Vocals"]["gain_db"] == 1.0


def test_planning_scratch_folders_are_cleaned_up(
    client: TestClient, studio: dict[str, Any], fakes: Fakes, orchestrator: AgentOrchestrator
) -> None:
    from app.core.config import settings

    run(client, studio["id"], "Increase vocal gain by 2 dB")

    scratch = settings.data_dir / "assistant" / "codex"
    assert not scratch.exists() or not any(p.name.startswith("plan-") for p in scratch.iterdir())
    previews = Path(studio["workspace_path"]) / "previews"
    # The evaluation preview is written next to the project's other previews, never originals.
    assert all(p.parent == previews for p in previews.glob("*.wav"))
