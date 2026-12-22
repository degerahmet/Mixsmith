"""Benchmark the agent orchestration on this machine, reproducibly.

    cd backend
    .venv/bin/python scripts/benchmark_agents.py                 # rules, routing, fixed plans
    .venv/bin/python scripts/benchmark_agents.py --ollama        # + local plans (Ollama running)
    .venv/bin/python scripts/benchmark_agents.py --codex --allow-cloud   # + Codex (cloud)

Everything runs in a throwaway data folder with synthetic stems (seeded noise and sines),
so real projects are never touched and two runs see the same input. Only what actually ran
is reported: a scenario whose provider is missing is listed as skipped, with the reason,
never estimated. Codex sends the plan request (compact facts, never audio) to the cloud,
so it runs only with both --codex and --allow-cloud.

Results go to stdout as a Markdown table and, with --json, to a JSON file.
"""

import argparse
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
DATA_DIR = Path(tempfile.mkdtemp(prefix="mixsmith-bench-"))
# Before the app is imported: settings read these once.
os.environ["DATA_DIR"] = str(DATA_DIR)
os.environ["DATABASE_URL"] = f"sqlite:///{DATA_DIR / 'bench.db'}"
sys.path.insert(0, str(BACKEND))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.agents import providers  # noqa: E402
from app.agents.classifier import classify  # noqa: E402
from app.agents.config import AssistantConfig, load_config  # noqa: E402
from app.agents.context import load_facts  # noqa: E402
from app.agents.orchestrator import AgentOrchestrator, set_orchestrator  # noqa: E402
from app.agents.policies import effective_policy  # noqa: E402
from app.agents.resources import system_memory  # noqa: E402
from app.agents.router import ProviderState, Router, RoutingError  # noqa: E402
from app.core.config import APP_VERSION  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

SAMPLE_RATE = 48_000
SECONDS = 20.0

CLASSIFY_REQUESTS = [
    "Measure the integrated LUFS",
    "Detect clipping in the mix",
    "Increase vocal gain by 2 dB",
    "Mute the drums",
    "Apply a high-pass filter to the vocals",
    "Explain why the mix sounds muddy",
    "Generate a basic mastering plan",
    "Convert the mix from WAV to MP3",
    "Resolve frequency masking between the vocals and the bass",
    "Mix these stems into a balanced, punchy, radio-ready track",
    "Match the reference track's tonal balance and loudness strategy",
    "Make it louder but keep the dynamics and stay under -1 dBTP",
]
FIXED_PLAN_REQUESTS = [
    "Measure the integrated LUFS",
    "Increase vocal gain by 2 dB",
    "Mute the drums",
]
LOCAL_PLAN_REQUESTS = [
    "Tidy up the vocal low end and sit it slightly back",
    "Pull the bass back a touch so the low end is cleaner",
]
ADVANCED_PLAN_REQUESTS = ["Resolve frequency masking between the vocals and the bass"]


# Machine facts


def _sysctl(name: str) -> str | None:
    try:
        out = subprocess.run(["sysctl", "-n", name], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


def machine() -> dict[str, Any]:
    memory = system_memory()
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "model": _sysctl("hw.model"),
        "cpu": _sysctl("machdep.cpu.brand_string") or platform.processor() or None,
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "mixsmith": APP_VERSION,
        "memory": memory.to_dict(),
    }


def peak_rss_mb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes, Linux kilobytes.
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


# Setup


def stems(folder: Path) -> list[tuple[str, Path]]:
    rng = np.random.default_rng(20261222)
    t = np.arange(int(SAMPLE_RATE * SECONDS)) / SAMPLE_RATE
    signals = {
        "Vocals": 0.2 * np.sin(2 * np.pi * 220 * t) * (1 + 0.3 * np.sin(2 * np.pi * 0.5 * t)),
        "Drums": 0.25 * rng.standard_normal(t.size) * (np.sin(2 * np.pi * 2 * t) > 0.6),
        "Bass": 0.35 * np.sin(2 * np.pi * 55 * t),
        "Keys": 0.15 * np.sin(2 * np.pi * 440 * t) + 0.1 * np.sin(2 * np.pi * 660 * t),
    }
    files = []
    for name, signal in signals.items():
        path = folder / f"{name}.wav"
        sf.write(path, np.stack([signal, signal], axis=1).astype(np.float32), SAMPLE_RATE)
        files.append((name, path))
    return files


def create_project(client: TestClient) -> dict[str, Any]:
    project: dict[str, Any] = client.post("/api/projects", json={"name": "Benchmark"}).json()
    session_id = project["sessions"][0]["id"]
    files = [("files", (f"{name}.wav", path.read_bytes())) for name, path in stems(DATA_DIR)]
    response = client.post(
        f"/api/projects/{project['id']}/sessions/{session_id}/tracks", files=files
    )
    response.raise_for_status()
    project["session_id"] = session_id
    return project


def wait(client: TestClient, project_id: str, execution_id: str, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    url = f"/api/projects/{project_id}/agent/executions/{execution_id}"
    while True:
        body: dict[str, Any] = client.get(url).json()
        if body["state"] in ("completed", "failed", "cancelled", "awaiting_approval"):
            return body
        if time.monotonic() > deadline:
            client.post(f"{url}/cancel")
            final: dict[str, Any] = client.get(url).json()
            return final
        time.sleep(0.05)


# Scenarios


def bench_classify(project: dict[str, Any], runs: int) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        facts = load_facts(db, project["id"], project["session_id"])
    policy = effective_policy(AssistantConfig())
    router = Router()
    up = lambda: ProviderState(True, "local-model")  # noqa: E731
    down = lambda: ProviderState(False, None, "not running")  # noqa: E731
    rows = []
    for text in CLASSIFY_REQUESTS:
        timings = []
        result = classify(text, facts)
        for _ in range(max(runs, 20)):
            started = time.perf_counter()
            result = classify(text, facts)
            timings.append((time.perf_counter() - started) * 1e6)
        task = result.classification
        route: str
        try:
            route = router.route(task, policy, up, down).provider
        except RoutingError as exc:
            route = f"error: {exc.code}"
        rows.append(
            {
                "request": text,
                "category": task.category,
                "complexity": task.complexity,
                "deterministic": task.deterministic,
                "unsupported": task.unsupported,
                "route_auto_no_cloud": route,
                "median_us": round(statistics.median(timings), 1),
            }
        )
    return rows


def bench_executions(
    client: TestClient,
    project: dict[str, Any],
    requests: list[str],
    runs: int,
    timeout: float,
    **extra: Any,
) -> list[dict[str, Any]]:
    rows = []
    for text in requests:
        samples = []
        for _ in range(runs):
            before = system_memory()
            started = time.perf_counter()
            response = client.post(
                f"/api/projects/{project['id']}/agent/executions", json={"request": text, **extra}
            )
            response.raise_for_status()
            body = wait(client, project["id"], response.json()["id"], timeout)
            elapsed = time.perf_counter() - started
            after = system_memory()
            samples.append((elapsed, body, before, after))
            # Put the session back so every run starts from the same state.
            if body.get("revertible"):
                client.post(f"/api/projects/{project['id']}/agent/executions/{body['id']}/revert")
        times = [s[0] for s in samples]
        last = samples[-1][1]
        rows.append(
            {
                "request": text,
                "runs": runs,
                "states": sorted({s[1]["state"] for s in samples}),
                "provider": last.get("provider"),
                "model": last.get("model"),
                "median_s": round(statistics.median(times), 3),
                "max_s": round(max(times), 3),
                "tool_calls": last["counters"]["tool_calls"],
                "provider_calls": last["counters"]["provider_calls"],
                "plans": last["plan_count"],
                "validation_failures": len(last["validation_failures"]),
                "evaluation_passed": (last.get("evaluation") or {}).get("passed"),
                "error": (last.get("error") or {}).get("code"),
                "memory_pressure": [s[2].pressure for s in samples] + [samples[-1][3].pressure],
                "swap_used_mb_after": samples[-1][3].swap_used_mb,
            }
        )
    return rows


def provider_ready(provider_id: str, model: str | None) -> tuple[bool, str]:
    config = load_config()
    provider = providers.get_provider(provider_id)
    status = providers.availability(provider, config, refresh=True)
    if not status.available:
        return False, status.message or f"{provider.info.name} is not available"
    if provider_id == "ollama":
        caps = provider.model_capabilities(config, model)
        if not caps.installed:
            return False, f"model {model!r} is not installed (ollama pull {model})"
    return True, "available"


# Output


def table(rows: list[dict[str, Any]], columns: list[str]) -> str:
    head = "| " + " | ".join(columns) + " |"
    rule = "| " + " | ".join("---" for _ in columns) + " |"
    body = ["| " + " | ".join(str(row.get(c, "")) for c in columns) + " |" for row in rows]
    return "\n".join([head, rule, *body])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--runs", type=int, default=3, help="Runs per execution scenario")
    parser.add_argument("--ollama", action="store_true", help="Also benchmark local plans")
    parser.add_argument("--model", default=None, help="Ollama model (default: OLLAMA_MODEL)")
    parser.add_argument("--codex", action="store_true", help="Also benchmark Codex plans")
    parser.add_argument(
        "--allow-cloud", action="store_true", help="Required with --codex: sends plan requests"
    )
    parser.add_argument("--profile", default=None, help="low_memory, balanced, or performance")
    parser.add_argument("--timeout", type=float, default=300.0, help="Seconds per execution")
    parser.add_argument("--json", type=Path, default=None, help="Write results to this file")
    args = parser.parse_args()

    Base.metadata.create_all(engine)
    orchestrator = AgentOrchestrator()
    set_orchestrator(orchestrator)
    results: dict[str, Any] = {"machine": machine(), "data_dir": str(DATA_DIR), "skipped": []}
    started = time.perf_counter()
    try:
        with TestClient(app) as client:
            if args.profile:
                client.patch("/api/agent/config", json={"hardware_profile": args.profile})
            project = create_project(client)
            results["config"] = client.get("/api/agent/config").json()
            results["classification"] = bench_classify(project, args.runs)
            results["fixed_plans"] = bench_executions(
                client, project, FIXED_PLAN_REQUESTS, args.runs, args.timeout
            )

            model = args.model or results["config"]["local_model"]
            if args.ollama:
                if args.model:
                    client.patch("/api/agent/config", json={"local_model": args.model})
                ready, why = provider_ready("ollama", model)
                if ready:
                    results["local_plans"] = bench_executions(
                        client, project, LOCAL_PLAN_REQUESTS, args.runs, args.timeout, mode="local"
                    )
                else:
                    results["skipped"].append({"scenario": "local_plans", "reason": why})
            else:
                results["skipped"].append(
                    {"scenario": "local_plans", "reason": "--ollama not given"}
                )

            if args.codex and args.allow_cloud:
                ready, why = provider_ready("codex", None)
                if ready:
                    client.patch("/api/assistant/config", json={"codex": {"cloud_consent": True}})
                    results["advanced_plans"] = bench_executions(
                        client, project, ADVANCED_PLAN_REQUESTS, 1, args.timeout, mode="advanced"
                    )
                else:
                    results["skipped"].append({"scenario": "advanced_plans", "reason": why})
            else:
                reason = "--codex and --allow-cloud not given (Codex runs in the cloud)"
                results["skipped"].append({"scenario": "advanced_plans", "reason": reason})
            results["resources"] = client.get("/api/agent/resources").json()
    finally:
        orchestrator.shutdown()
    results["peak_rss_mb"] = round(peak_rss_mb(), 1)
    results["total_seconds"] = round(time.perf_counter() - started, 2)

    m = results["machine"]
    print(f"# Mixsmith agent benchmark ({time.strftime('%Y-%m-%d %H:%M')})\n")
    print(f"- Machine: {m['model'] or m['machine']} ({m['cpu']}), {m['cpu_count']} cores")
    print(f"- Memory: {m['memory']['total_mb']} MB, pressure {m['memory']['pressure']}")
    print(f"- Profile: {results['config']['hardware_profile']}, Python {m['python']}")
    print(f"- Peak RSS of this process: {results['peak_rss_mb']} MB\n")
    print("## Classification and routing (auto mode, no cloud)\n")
    print(
        table(
            results["classification"],
            [
                "request",
                "category",
                "complexity",
                "deterministic",
                "route_auto_no_cloud",
                "median_us",
            ],
        )
    )
    columns = [
        "request",
        "states",
        "provider",
        "model",
        "median_s",
        "max_s",
        "tool_calls",
        "provider_calls",
        "validation_failures",
        "evaluation_passed",
        "error",
    ]
    for key, title in (
        ("fixed_plans", "Fixed plans (no model)"),
        ("local_plans", "Local plans (Ollama)"),
        ("advanced_plans", "Advanced plans (Codex)"),
    ):
        if key in results:
            print(f"\n## {title}\n")
            print(table(results[key], columns))
    if results["skipped"]:
        print("\n## Skipped\n")
        for item in results["skipped"]:
            print(f"- {item['scenario']}: {item['reason']}")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2, default=str))
        print(f"\nJSON: {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
