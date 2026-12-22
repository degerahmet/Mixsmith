# Architecture

One FastAPI process, one SQLite file, one React app, and folders on disk. No queue, no
broker, no cloud. [AGENTS.md](../AGENTS.md) has the full module list, data model, API table,
and conventions; this page explains how the parts fit.

```mermaid
flowchart LR
  UI["React app<br/>Web Audio playback"] -->|REST, SSE| API[api/]
  MCP["MCP client"] -->|stdio| Tools[tools/ registry]
  Agent["agents/ runtime<br/>Ollama or Codex"] --> Tools
  API --> Services[services/]
  API --> Agent
  Tools --> Services
  Services --> Engine["audio/ engine<br/>pure DSP"]
  Services --> Importers["importers/<br/>pure parsing"]
  Services --> DB[(SQLite)]
  Services --> Files[("Project folders")]
```

## Rules that hold it together

1. **One way in.** The API, the MCP server, and the assistant all change a session through
   `app/services`. A session change passes `sessions.bump_revision`, which rejects stale
   writers and stores a version in the same transaction.
2. **The engine knows nothing about the app.** `app/audio` takes files, arrays, and settings
   and gives back arrays and measurements. It is deterministic: the same input gives the same
   samples.
3. **Models ask, code decides.** A model can only call typed tools with safe ranges, for one
   project, a limited number of times. The app works fully without a model.
4. **Originals are read-only.** Every result is a new file.
5. **Untrusted input stays data.** Importers get bytes and return a description
   (`importers/model.py`). They do not touch the database or choose paths.

## What happens when

**Import.** `services/imports` copies the files to a staging folder, an importer describes the
project, `assets` finds its audio, and `plan` works out tracks and the report. On confirm,
files that are used whole are copied, and edited clips are rendered into stems. If anything
fails, the new project is removed. See [importing.md](importing.md).

**Playback.** `frontend/src/audio/engine.ts` schedules every track on one audio clock.
Versions are groups that run in sync, and a switch is a crossfade. The engine lives above the
router, so changing pages does not interrupt it. Effects are not simulated in the browser.

**Render.** `services/renders` freezes the settings, a worker thread mixes and writes the
file, and the written file is measured.

**Master.** `services/masters` freezes the source, measures it, builds a chain, and renders
candidates one at a time. See [mastering-engine.md](mastering-engine.md).

**Assistant message.** Intent rules pick skills and tools, the context is cut to the model's
size, and the model's tool calls run through the toolbox. Changes are rendered before and
after, and wait for the user. See [agent-architecture.md](agent-architecture.md).

## Where to extend

| To add | Start at |
| --- | --- |
| An effect | `audio/effects.py` (model and processing), then `components/studio/effects/` |
| A tool for assistants and MCP | `tools/`, see [agent-tools.md](agent-tools.md) |
| A skill | `backend/skills/`, see [agent-skills.md](agent-skills.md) |
| A model provider | `agents/`, see [assistants.md](assistants.md) |
| A project format | A reader in `importers/` that returns `SourceProject`, then `services/imports.py`. Report everything it cannot carry over. |

## Deliberate limits

One user, one machine, one worker process. SQLite takes one writer at a time, and renders use
threads because the DSP libraries release Python's lock. The low-memory profile runs model
and audio work one after the other, for 8 GB machines.
