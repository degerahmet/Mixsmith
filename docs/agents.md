# Agent orchestration (plan then execute)

> This is the path behind `/api/projects/{id}/agent/executions`, for API clients that want a
> checked plan before anything runs. The assistant in the studio is the conversational agent
> in [agent-architecture.md](agent-architecture.md), which also explains why both exist.

One orchestrator (`backend/app/agents/orchestrator.py`, `AgentOrchestrator`) turns a request
such as "Pull the bass back a touch" into checked, reversible changes to a session. It
combines a local model (Ollama, default `qwen3:4b`) and an advanced one (OpenAI Codex CLI,
in the cloud) behind deterministic rules:

- **Models only plan.** A provider answers with a JSON plan that matches a schema. It
  never calls a tool that changes the session. Mixsmith validates the plan, then runs it
  with its own deterministic executor over the studio tool registry (`app/tools`).
  Ollama and Codex plans therefore go through the same validation, scoping, revision,
  approval, and resource rules.
- **Rules before models.** Requests that map onto one tool with every argument given
  ("Increase vocal gain by 2 dB", "Measure the integrated LUFS") run as fixed plans with
  no model at all.
- **Local first.** Audio never leaves the machine. Codex sees compact facts (track names,
  settings, measurements), and only after you allow cloud inference.
- **Non-destructive.** Originals are never touched. Every change bumps the session
  revision, and an execution's changes can be reverted in one step.

No LangChain, LangGraph, CrewAI, AutoGen, Redis, Celery, or extra services: the agent
runs inside the FastAPI process, on a small thread pool, with its state in SQLite.

```
request ─▶ ANALYZING ─▶ CLASSIFYING ─▶ ROUTING ─▶ PLANNING ─▶ VALIDATING ─┬▶ AWAITING_APPROVAL
            measure      rules (+ an     which      fixed plan,   schema,     │   (review mode or
            the mix      optional local  provider   Ollama, or    scope,      │   risky steps)
                         re-check)       and why    Codex          safety     ▼
                                                                         EXECUTING ─▶ EVALUATING
                                                                                         │
                         COMPLETED ◀──────────── passed, or limits reached ◀─────────────┤
                         REFINING ─▶ PLANNING ◀─ failed checks (bounded) ◀───────────────┘
```

## Parts

| Module | Role |
| --- | --- |
| `orchestrator.py` | `AgentOrchestrator` (start, approve, reject, cancel, revert, recover) and the supervisor that runs one execution through the state machine |
| `classifier.py` | Deterministic task classification and fixed plans; an optional local re-check for borderline cases |
| `router.py` | Picks deterministic, local, or advanced, and records why; decides escalation |
| `context.py` | Session facts and the planning context, compressed to a token budget |
| `planner.py` | Plan JSON schema, the planning prompt, and parsing of provider answers |
| `validator.py` | Rejects unsafe or invalid plans before anything runs |
| `executor.py` | Runs validated steps through the tool registry, with revisions, caching, limits, and events |
| `roles.py` | Analysis, mixing and mastering planning roles, and the evaluation role |
| `state_machine.py` | Allowed state transitions |
| `policies.py` | Hardware profiles, limits, approval rules, safe value ranges |
| `resources.py` | Memory pressure (macOS `memorystatus`, `vm_stat`, swap; Linux `/proc`) and slots for inference and DSP |
| `scheduler.py` | Priority queue and worker threads for executions |
| `events.py` | Structured, persisted events (no chain-of-thought, no secrets) |
| `repository.py` | Execution rows; interrupted executions after a restart |

The roles are logical, not separate agents. The **supervisor** is the orchestrator's loop.
**Analysis** measures the mix and the relevant tracks with read-only tools. **Mixing** and
**mastering** shape the planning prompt; mastering is interface-only in this phase.
**Evaluation** compares measurements before and after. **Execution** is deterministic
code, never a model.

## Modes and routing

`AI_PROVIDER_MODE` (or Settings → AI assistants, or `mode` on one request):

| Mode | Behaviour |
| --- | --- |
| `auto` (default) | Fixed plans when possible; simple and moderate tasks go to Ollama; complex tasks go to Codex when cloud escalation is permitted, otherwise to Ollama with a recorded warning |
| `local` | Ollama only. Fails with `provider_unavailable` if Ollama or the model is missing. Never escalates |
| `advanced` | Codex only. Fails with `consent_required` or `provider_unavailable`; never falls back silently |

| Task | Example | Route in auto |
| --- | --- | --- |
| Measurement | "Measure the integrated LUFS", "Detect clipping" | Fixed plan |
| One explicit change | "Increase vocal gain by 2 dB", "Mute the drums" | Fixed plan |
| Unsupported | "Convert to MP3" | Fails honestly (`unsupported_operation`) |
| Simple | "Apply a high-pass filter", "Explain…", "Generate a basic mastering plan" | Ollama |
| Complex | Resolve masking, mix many stems, reference matching, conflicting requirements, diagnosing repeated failures | Codex if permitted, else Ollama with a warning |

Complexity comes from rules first (`classifier.py`: markers, subjective goals, the number of
actions). Only borderline scores, in auto mode, ask the local model to re-check, and only
when that could change the route.

Cloud is **permitted** only if all of these hold: `CODEX_CLI_ENABLED`, `ALLOW_CLOUD_ESCALATION`
(or the Settings switch), and cloud consent in Settings. Every routing decision is stored
with its reason, warnings, and what was considered (`GET .../executions/{id}/routing`).

### Escalation and fallback

Escalation from Ollama to Codex happens only in **auto** mode, only when cloud is
permitted and Codex is available, and only for a named reason: local plans that keep
failing validation, unusable answers or a provider error that persist after retries, a
task that does not fit the local context window, or quality checks still failing after the
local refinements. Slowness alone never
escalates. Each escalation is an event (`agent.provider.escalated`) and a routing record.

Provider errors are retried up to `MAX_PROVIDER_RETRIES`. A complex task that stayed local
is reported as **degraded**, never as a plain success.

## Plans and validation

A provider returns a `PlanDraft`: an objective, a summary, steps (`tool`, `arguments`,
`depends_on`, `purpose`), and optional targets. Ollama gets the JSON schema as `format`
(Ollama 0.5 or newer; plain JSON mode before), with temperature 0, seed 0, `think: false`
for thinking models, `num_ctx` from the profile, and a bounded `num_predict`. Codex gets
it as `--output-schema` (strict: arguments travel as an `arguments_json` string). Codex
plans in an empty scratch folder with the MCP server in `--read-only` mode, so it can look
at the session but cannot change it.

`PlanValidator` refuses, with a code per issue:

| Code | Reason |
| --- | --- |
| `unknown_tool`, `tool_not_allowed` | Not in the registry, or not allowed for this task |
| `invalid_arguments` | Fails the tool's Pydantic input model |
| `unknown_track`, `unknown_reference` | Refers to something not in the session |
| `forbidden_project`, `forbidden_session` | Another project or session |
| `stale_revision` | The session changed since the plan was made |
| `unknown_dependency`, `circular_dependency`, `duplicate_step_id` | Broken step graph |
| `too_many_steps` | More than `MAX_AGENT_PROCESSING_STEPS` |
| `unsafe_value` | Paths, shell syntax, code, or values outside safe ranges (gain changes over 12 dB, extreme EQ or compression) |
| `export_not_requested` | Writes an export the request did not ask for |
| `duplicate_operation`, `repeated_failed_operation` | Repeats a change, or one that already failed |

A rejected plan goes back to the model with the issues (bounded by `MAX_AGENT_ITERATIONS`),
then escalates or fails. Valid plans get `project_id`, `session_id`, and
`expected_revision` filled in by Mixsmith, never by the model.

## Approval

`AGENT_APPROVAL_MODE` (or `approval_mode` on one request):

| Mode | What waits for you |
| --- | --- |
| `review` | Every step that is not read-only |
| `automatic_preview` (default) | Destructive steps, and exports you did not ask for. Reversible changes and previews run, then the result is evaluated |
| `analysis_only` | Nothing changes. Plans are proposed and reported as `not_applied` |

A waiting execution holds no worker. Approve with the plan id you reviewed
(`POST .../approve {"plan_id": ...}`). It is validated again against the current session
first, and an approval of a plan that is no longer current is refused (409).

## Evaluation and refinement

After changes, the executor renders a preview and the evaluation role compares it with the
measurements from before: no new clipping, true peak under the ceiling, loudness on target
or not moved unexpectedly, crest factor not collapsed, stereo correlation healthy. These
are **technical measurements only**: they say whether targets were met and nothing
regressed, not whether it sounds better. If checks fail, the planner may refine on top of
the current state (bounded by `MAX_AGENT_REFINEMENTS`, from the profile). If a refinement
cannot be planned, the applied changes stay and the result lists the issues.

## Limits and the state machine

| Limit | Setting | Default |
| --- | --- | --- |
| Planning iterations | `MAX_AGENT_ITERATIONS` | 8 |
| Refinements | `MAX_AGENT_REFINEMENTS` | profile (2) |
| Tool calls | `MAX_AGENT_TOOL_CALLS` | 20 |
| Steps per plan | `MAX_AGENT_PROCESSING_STEPS` | 20 |
| Provider retries | `MAX_PROVIDER_RETRIES` | 1 |
| Duration | `AGENT_TIMEOUT_SECONDS` | 300 |
| Local context | `OLLAMA_CONTEXT_WINDOW` | profile (4096) |

Transitions not listed in `state_machine.py` raise, so a bug cannot skip validation or
approval. Interrupted executions (the server stopped mid-run) are marked `failed` with
`interrupted` on startup and are never resumed automatically, because a half-applied
change must be looked at, not repeated. Waiting for approval survives restarts.

## Resources (Mac mini M2, 8 GB)

`AGENT_HARDWARE_PROFILE`:

| Profile | Inference at once | DSP at once | Executions at once | Context | Notes |
| --- | --- | --- | --- | --- | --- |
| `low_memory` (default) | 1 | 1 | 1 | 4096 | Inference and DSP never overlap; the model is unloaded under memory pressure |
| `balanced` | 1 | 2 | 2 | 8192 | |
| `performance` | 2 | 4 | 4 | 16384 | 3 refinements |

Before heavy work the resource manager reads memory pressure (macOS
`kern.memorystatus_vm_pressure_level`, `vm_stat`, `vm.swapusage`; Linux `/proc/meminfo` and
PSI). Sustained critical pressure, or free memory under a quarter of the reserve, defers
work (`agent.resources.waiting`) until it eases or the execution times out. Ollama's
`keep_alive` (`OLLAMA_KEEP_ALIVE`) controls how long the model stays loaded. A 4 B model in
4-bit quantisation needs about 2.5 to 3 GB.

## Events

Every step is an event, stored in `agent_execution_events` with a sequence number:
`agent.queued`, `agent.started`, `agent.state.changed`, `agent.analysis.*`,
`agent.task.classified`, `agent.provider.selected|escalated|retry`,
`agent.plan.created|validated|rejected`, `agent.approval.required|granted`,
`agent.tool.started|completed|failed`, `agent.render.*`, `agent.evaluation.completed`,
`agent.refinement.started`, `agent.resources.waiting`, `agent.reverted`,
`agent.completed|failed|cancelled`. Events carry facts (states, tools, durations,
measurements), never model reasoning, prompts, or secrets (`events.redact`). Read them with
`GET .../events?after=<seq>&wait=<seconds>`; Phase 7 adds an SSE stream over the same log.

## API

| Method and path | Purpose |
| --- | --- |
| `POST /api/projects/{id}/agent/executions` | Start (`request`, optional `session_id`, `mode`, `approval_mode`, `priority`), 202 |
| `GET /api/projects/{id}/agent/executions` | History, most recent first |
| `GET .../executions/{eid}` | State, routing, analysis, plan, steps, evaluation, result, counters |
| `GET .../executions/{eid}/plan`, `/routing` | The current and earlier plans; classification and routing decisions |
| `GET .../executions/{eid}/events?after=&wait=` | Events after a sequence number (long poll) |
| `POST .../executions/{eid}/approve`, `/reject`, `/cancel`, `/revert` | Decide on a waiting plan, stop, undo |
| `GET /api/agent/status` | Effective config, provider availability and capabilities, resources, queue |
| `GET /api/agent/resources` | Memory, slots, queue |
| `GET/PATCH /api/agent/config` | Mode, approval, hardware profile, cloud escalation, local model (saved in `DATA_DIR/assistant.json`) |

Typed frontend contracts: `frontend/src/api/agent.ts` and `frontend/src/hooks/useAgent.ts`.

## Benchmark

```bash
cd backend
.venv/bin/python scripts/benchmark_agents.py --json results.json            # rules and fixed plans
.venv/bin/python scripts/benchmark_agents.py --ollama --model qwen3:4b       # + local plans
.venv/bin/python scripts/benchmark_agents.py --codex --allow-cloud           # + Codex (cloud)
```

It runs in a throwaway data folder on synthetic, seeded stems, and reports only what ran:
missing providers are listed as skipped with the reason.

## Tests

`tests/test_agent_api.py` (executions over HTTP), `tests/test_agent_units.py` (classifier,
router, validator, state machine, resources, scheduler, context), and
`tests/test_agent_providers.py` (the real Ollama adapter against a fake Ollama server, the
real Codex adapter against a fake `codex`). `tests/agent_helpers.py` has a scripted
provider for deterministic orchestration tests.
