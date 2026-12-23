# AGENTS.md

Guidance for AI coding agents (and humans) working on Mixsmith.

## What Mixsmith is

A local-first, source-available AI mixing and mastering studio. Musicians import audio files and stems, Mixsmith mixes and masters them programmatically, and an optional assistant (OpenAI Codex CLI or a local Llama model through Ollama) suggests moves. Audio engineering capabilities are also exposed through MCP.

**Hard rules:**

- **Local first.** Audio, projects, and renders stay on the user's machine. No cloud storage, telemetry, or hosted services.
- **No accounts in the studio.** Project endpoints need no login. Do not add authentication requirements, subscriptions, or paywalls.
- **No new infrastructure.** No Redis, Celery, message queues, Postgres servers, or microservices. One FastAPI process, one SQLite file, one React app. For long-running audio jobs, start with FastAPI background tasks or a thread or process pool inside the backend.
- **Assistants never get raw audio.** Ollama must be on localhost. Codex (cloud) runs only after the user allows it in Settings, in a read-only sandbox with its shell off, in a scratch folder that holds only a copy of our skills, with only the Mixsmith MCP server scoped to one project. Never add `--dangerously-*` flags or `danger-full-access`. See [docs/assistants.md](docs/assistants.md).
- **Models ask; Mixsmith executes.** There is one conversational agent. Its model only reaches the session through `Toolbox` (tools chosen per message, one project, call limit, safe ranges, current revision), and every change is snapshotted, rendered before and after, measured, and left for the user to keep or undo. Never let a model change a session another way, never offer change tools for a message that did not ask for a change, and never switch from Ollama to Codex on your own or use Codex without consent. The orchestrator (`/agent/executions`) is stricter: models only return a JSON plan; never skip its validation or approval. Do not add LangChain, LangGraph, CrewAI, AutoGen, Redis, or Celery. See [docs/agent-architecture.md](docs/agent-architecture.md) and [docs/agents.md](docs/agents.md).
- **Never claim a model heard anything.** It sees measurements. Passing checks is not "sounds better"; the user decides by listening.
- **Originals are never modified.** Processing reads from `originals/` and writes to `previews/` or `exports/`.

## Architecture

```
frontend/  React 19 + TypeScript + Vite + TanStack Query + React Router, plain CSS on design tokens,
           Motion, Radix UI primitives, Lucide icons, Lenis (see docs/design-system.md)
backend/   FastAPI + SQLAlchemy 2 + Alembic + Pydantic v2, SQLite
  app/
    api/        HTTP routers, thin: validate input, call services, shape output
    audio/      The audio engine: pure DSP on files and NumPy arrays, no DB or HTTP
    importers/  Readers for REAPER, DAWproject, and Ableton projects: bytes in, description out
    services/   Business logic shared by the API, CLI scripts, the MCP server, and assistants
    tools/      Typed tool registry (Pydantic in/out) over services: used by MCP and Ollama
    mcp/        FastMCP stdio server wrapping the registry (`mixsmith-mcp`, `python -m app.mcp`)
    agents/     AI assistant providers behind `AgentProvider`: Codex CLI (cloud) and Ollama (local),
                the conversational runtime (intents, skills, context, toolbox, runs, events),
                and the agent orchestrator (classify, route, plan, validate, execute, evaluate)
    models/     SQLAlchemy models (import every model in models/__init__.py)
    schemas/    Pydantic request/response models
    core/       Settings (config.py), dependencies, error handlers
    db/         Engine/session (SQLite pragmas), Base, custom column types
  separator/    Optional vocal separation: worker, model manifest, and lock file of its own environment
  skills/       Audio engineering skills for the assistant (one SKILL.md per folder)
  alembic/      Migrations (batch mode, so they work on SQLite)
  tests/        Pytest, run against a throwaway SQLite data folder
```

### Data layout

Everything lives in `DATA_DIR` (default `backend/data/`, git-ignored, bind-mounted in Docker):

```
DATA_DIR/
  mixsmith.db                  SQLite database (WAL mode, foreign keys on)
  projects/<project-id>/
    originals/                 imported audio and stems, read-only by convention
    references/                reference tracks
    previews/                  short renders for the studio
      waveforms/<file>.json    cached waveform peaks per imported file
      mastering/<id>/          frozen mastering source, candidates, and their peaks
    exports/                   final mixes and masters
    session/import/            source project document and report.json of an import
    session/project.json       readable mirror of the project row (SQLite is the source of truth)
  models/separation/           vocal separation model, if installed
  imports/<id>/                staged files of an import that is not confirmed yet (24 h)
  trash/<project-id>-<time>/   workspaces of deleted projects (moved, not deleted)
```

- Workspace folders are named by project **id**, so renaming a project never moves files.
- Always build paths with `app.services.workspace.workspace_path()`. It refuses paths outside `projects/`.
- Deleting a project moves its workspace to `trash/` so audio can be recovered.

### Domain model

- `Project`: id (UUID string), name, description, `settings` (JSON, validated by `schemas.project.ProjectSettings`), `workspace_dir`, timestamps.
- `AudioSession`: a mix of a project ("Main mix", "Radio edit"), with sample rate, bit depth, and tempo. Every new project gets a "Main mix". Tracks, processing chains, and renders will hang off sessions.
- `Track`: an imported file or stem in a session: file facts (format, sample rate, channels, frames, bit depth, sha256), its name in `originals/`, mixer settings (`start_offset_seconds`, `gain_db`, `pan`, `mute`, `solo`), an ordered `effects` chain (JSON), routing (`output_bus`, `sends`), level `automation` (JSON), and a cached `analysis` of the original.
- `AudioSession` also holds the master bus: `master_gain_db` and `master_effects`.
- `AudioSession.sections`: names and places of song sections that the user edited, or null for the estimated ones. They do not change the sound, so they are not part of the revision or the history.
- `AudioSession.revision` is bumped by every change to the session, its tracks, or its master bus (`app.services.sessions.bump_revision`, a conditional `UPDATE`). Services that change a session take an optional `expected_revision`. MCP tools always pass one and get a conflict if the revision is stale. New write paths must bump the revision in the same transaction as the change.
- `SessionRevision`: the complete mixer state after every change (`app.services.history`, stored by a `before_commit` hook when `bump_revision` ran). Wrap writes in `history.source(...)` to say who made them and why. A new session or track setting must be added to the stored state, or a restore loses it. `Feedback` and `Preference` (the sound profile, confirmed by the user) go through `app.services.feedback` and `app.services.preferences`. See [docs/version-history.md](docs/version-history.md).
- `Render`: an offline mixdown (`preview` to `previews/`, `export` to `exports/`) with status (`queued`, `running`, `done`, `failed`), output options, a `mix` snapshot of every setting used, and an `analysis` of the written file.
- `Separation`: a job that turns one track into a vocal and an instrumental track and mutes the source, in one revision. Use `app.services.separations`.
- `AgentExecution`: one agent request run by the orchestrator: mode, approval mode, state (`pending` … `completed`, `failed`, `cancelled`), classification, routing decisions, plans, validation reports, step results, evaluation, result or error, counters, base and output revisions, and a `snapshot` of the mixer settings for revert. `AgentExecutionEvent` holds its numbered events.
- `AgentConversation`, `AgentMessage`, `AgentRun` (one per message: state, changes, snapshot, preview, decision), `AgentRunEvent` (numbered events), and `AgentPreference` (proposed until the user confirms it) belong to the assistant. Use them through `app.services.conversations`.
- `MasteringSession`: one frozen source (session mix, render, or track) with its measurements, profile, controls, targets, chain (`config`), undo history, and `revision`. `MasteringCandidate`: a rendered version or region preview with the exact config, analysis, and evaluation. `MasteringExport`: a delivery file and its verification. Change them only through `app.services.masters`, which queues the work; every settings change bumps the revision. See [docs/mastering-engine.md](docs/mastering-engine.md).
- `User` and `Item` come from the original starter kit (optional JWT auth plus an example resource). The studio does not use them. Do not make studio features depend on them.

### API

| Method and path | Purpose |
| --- | --- |
| `GET /health` | Liveness, database check, app version |
| `GET /api/system` | Version, data folder, database location |
| `GET/POST /api/projects` | List (paginated, most recently changed first) or create |
| `GET/PATCH/DELETE /api/projects/{id}` | Open (recreates missing folders), rename or edit notes, delete |
| `GET/PATCH /api/projects/{id}/settings` | Read or partially update project settings |
| `GET/POST /api/projects/{id}/sessions` | List or add audio sessions |
| `GET/POST /api/projects/{id}/sessions/{sid}/tracks` | List tracks, or import files (multipart `files`, optional `start_offsets`, `roles`) |
| `PUT /api/projects/{id}/sessions/{sid}/alignment` | Set several start offsets at once |
| `GET/POST /api/projects/{id}/sessions/{sid}/structure`, `PUT .../sections` | Estimated tempo, key, and sections; the user's own sections |
| `GET/PUT /api/projects/{id}/sessions/{sid}/master` | Master bus gain and effect chain |
| `GET /api/projects/{id}/sessions/{sid}/masking` | Frequency masking between audible tracks |
| `GET/POST /api/projects/{id}/sessions/{sid}/renders` | List renders, or queue one (202) |
| `GET/PATCH/DELETE /api/projects/{id}/tracks/{tid}` | Read, change mixer settings and chain, remove (file goes to trash) |
| `GET /api/projects/{id}/tracks/{tid}/file`, `/waveform`, `/analysis` | Original file, peaks, measurements (`processed`, `refresh`) |
| `GET /api/projects/{id}/tracks/{tid}/playback` | Cached stereo FLAC copy for browser playback (any input format) |
| `GET/DELETE /api/projects/{id}/renders/{rid}`, `GET .../file` | Render status and analysis, delete, download |
| `GET/PUT /api/mastering/profiles`, `DELETE .../{name}` | Built-in and custom mastering profiles (`DATA_DIR/mastering_profiles.json`) |
| `GET/POST /api/projects/{id}/references`, `GET .../{name}/analysis`, `/file`, `/waveform` | Reference tracks: import, measure, play |
| `GET/POST /api/projects/{id}/mastering`, `GET/PATCH/DELETE .../{mid}` | Mastering sessions (prepared in the background) |
| `.../mastering/{mid}/generate`, `/config`, `/targets`, `/effects`, `/effects/{eid}/reset`, `/order`, `/undo`, `/profile` | Change the chain and targets, or save them as a profile |
| `POST .../mastering/{mid}/candidates`, `/alternatives`, `GET .../reference-comparison`, `/source/file`, `/source/waveform` | Render masters (202), compare with the reference, play the source |
| `/api/projects/{id}/mastering-candidates/{cid}`, `/file`, `/waveform`, `/report`, `/compare`, `/cancel`, `/finalize`, `/exports` | One master: audio, JSON report, comparison, accept, export (202) |
| `/api/projects/{id}/mastering-exports/{eid}`, `/file`, `/cancel` | Export state, download, stop |
| `POST /api/imports`, `.../{iid}/files`, `/relink`, `/commit`, `DELETE .../{iid}` | Inspect files or a DAW project, add missing audio, create the project, or cancel |
| `GET .../sessions/{sid}/import-report` | What an import kept, changed, and lost |
| `GET .../sessions/{sid}/revisions`, `/compare`, `/{rid}`, `POST .../{rid}/restore`, `/preview` | Versions: list, compare, name or decide (`PATCH`), restore, render |
| `POST .../sessions/{sid}/previews/cleanup` | Delete unused previews (dry run by default) |
| `GET /api/projects/{id}/feedback`, `PUT/DELETE .../{type}/{target}` | Like or dislike a reply, render, or version |
| `GET/PUT/DELETE /api/preferences`, `/suggestions` | Personal Sound Profile |
| `GET /api/audio/separation` | Whether vocal separation is installed, and how to install it |
| `POST /api/projects/{id}/tracks/{tid}/separations`, `GET .../sessions/{sid}/separations`, `GET .../separations/{sep}`, `POST .../cancel` | Separate vocals into new tracks (202), follow, stop |
| `GET /api/audio/capabilities` | Supported formats and effects, FFmpeg availability |
| `GET /api/assistant`, `GET .../providers/{p}/models`, `GET/PATCH /api/assistant/config` | Assistant providers (availability, local or cloud), models, and machine-wide settings (`DATA_DIR/assistant.json`) |
| `GET /api/assistant/skills` | The assistant's skills |
| `GET/POST /api/projects/{id}/assistant/conversations`, `GET/PATCH/DELETE .../{cid}`, `GET .../{cid}/tools` | Assistant conversations, their messages, and tool history |
| `POST .../conversations/{cid}/messages`, `POST .../{cid}/cancel` | Send a message (202 with a run), stop it |
| `GET .../{cid}/runs/{rid}`, `/events` (SSE), `POST .../accept`, `/reject`, `/cancel` | Follow a run, keep or undo its changes |
| `GET /api/projects/{id}/assistant/preferences`, `POST .../{pid}/confirm`, `DELETE .../{pid}` | Remembered preferences |
| `GET/POST /api/projects/{id}/agent/executions` | Agent execution history, or start one (202, runs in the background) |
| `GET .../executions/{eid}`, `/plan`, `/routing`, `/events?after=&wait=` | State and result, plans, routing decisions, numbered events (long poll) |
| `POST .../executions/{eid}/approve`, `/reject`, `/cancel`, `/revert` | Decide on a waiting plan, stop, undo the execution's changes |
| `GET /api/agent/status`, `GET /api/agent/resources`, `GET/PATCH /api/agent/config` | Providers, memory and slots, mode, approval, hardware profile |

Errors always have the shape `{"detail": "..."}`. Validation errors add `errors: [{field, message}]`.

### Frontend routes

- `/projects`: create, open, rename, and delete projects
- `/studio/:projectId`: the studio for one project: multitrack waveforms (WaveSurfer.js), Web Audio playback with live gain, pan, mute, solo and real meters (effects are heard only in renders), mixer, track and mix analysis, renders and export, rule-based suggestions, and the assistant (streamed runs, tool cards, `@` track mentions, before/after review card), also as full-page Agent Only. Studio components live in `src/components/studio/`, playback in `src/audio/`.
- `/studio/:projectId/master`: the mastering workspace (`src/components/mastering/`): settings, loudness-matched Original/Mastered/Reference comparison (`PlaybackController.setComparison`), measurements, chain, masters, report, export, and the assistant. `?view=mixes` shows plain mix renders and the master bus, `?master=<id>` opens one master
- `/settings`: appearance (theme, reduce motion), app version, data locations, and AI assistant providers (status, local or cloud, Codex consent, Ollama model and limits)
- `/design`: design system playground, development builds only

`src/api/` holds typed fetch functions (types in `api/types.ts` mirror the Pydantic schemas), `src/hooks/` holds TanStack Query hooks, `src/components/` holds reusable UI, and `src/pages/` holds routes.

### Audio engine (`app/audio/`)

- Buffers are `float32` shaped `(channels, frames)`; `app.audio.types` has helpers.
- `io`: probe, decode (libsndfile, then Pedalboard, then FFmpeg if installed), validate (8-384 kHz, 1-8 channels), and write WAV, FLAC, or AIFF atomically (16-bit gets seeded TPDF dither).
- `dsp`: gain, pan (constant power for mono, balance for stereo), channel conversion, SoX resampling via librosa, Butterworth filters, oversampled true peak, look-ahead true-peak limiter.
- `effects`: Pydantic effect models with a `type` tag (`gain`, `pan`, `highpass`, `lowpass`, `eq`, `compressor`, `limiter`, `reverb`, `saturation`, `stereo_width`, `deesser`, `gate`, `delay`, `chorus`, `multiband`, `sidechain`). Use `parse_chain` and `dump_chain` to move chains through JSON. Pedalboard provides EQ, compression, reverb, and saturation; write new DSP in NumPy and SciPy (`dynamics`, `modulation`), because Pedalboard is GPLv3 (see docs/dependency-licenses.md).
- Sidechains: a `sidechain` effect names its source by `stored_filename` (stable across restores). `mixer.sidechain_keys` measures the source after its own chain and before its fader. Pass the keys to `prepare_track` when you process a single track.
- `routing`: `Bus` and `Send` models. A track goes to the master or through one bus (`output_bus`), and sends copies after its fader and pan to others (`sends`). Every bus feeds the master; buses never feed each other. Change them through `services/buses.py`, which keeps routing valid. History states leave out default routing, so older entries keep their hash (`history.DEFAULTS`).
- `analysis`: loudness (pyloudnorm), levels, dynamics, spectrum, clipping, stereo, silence, masking.
- `premaster`, `mastering`: pre-master measurements, profiles, chain building, bounded loudness control, reference comparison, and evaluation. Bump `ANALYSIS_VERSION` when a measurement changes. See [docs/mastering-dsp.md](docs/mastering-dsp.md).
- `separation`: runs the optional model in a separate process and environment. It must stay offline, and the backend must work without it. See [docs/vocal-separation.md](docs/vocal-separation.md).
- `structure`: estimates tempo, key, and sections from a mono signal. `None` where nothing clear is found, and letters instead of guesses such as "chorus". `services/structure.py` runs it on the originals and caches the result in `previews/structure/`.
- `automation`: `LevelChange` (start, end, dB, fade) on the timeline, applied after the chain and fader and before pan and sends. `curve_points` is the only place that turns changes into a curve; the API returns it as `level_curve` and the browser engine follows the same corners.
- `mixer`: `render(tracks, master, options, buses=...)`. Builds the mix from time zero and then cuts the requested window, so previews match exports.
- Everything must stay deterministic: no unseeded randomness, and create plugins fresh for each call.
- Agent executions run on the orchestrator's scheduler (`app/agents/scheduler.py`); heavy stages take slots from `app/agents/resources.py`, sized by the hardware profile (`low_memory` by default, for 8 GB Macs).
- Mastering jobs run one at a time on the shared audio pool (`masters._Worker`), so only one track is in memory for mastering.
- Renders run on the thread pool in `app/services/jobs.py` (size `AUDIO_WORKERS`). Other heavy endpoints are plain `def`, so FastAPI runs them in its thread pool, off the event loop.

## Coding conventions

### Backend

- Python 3.12+, `mypy --strict`, Ruff (line length 100). Type everything in `app/`.
- Keep routers thin. Put logic that the MCP server or scripts will also need in `app/services/`.
- Use the `SessionDep` dependency in routes and `SessionLocal()` in scripts.
- Timestamps use `app.db.types.UTCDateTime` with `default=utcnow`, so SQLite returns timezone-aware UTC.
- New settings go in `ProjectSettings` **with a default**, plus the matching optional field in `ProjectSettingsUpdate`. Stored JSON without the key keeps working. Mirror the change in `frontend/src/api/types.ts`.
- Importers treat input as hostile: read archives and XML only through `importers/safe.py`, never open a path that a project file names, and report everything that is not carried over (`Finding`). See [docs/importing.md](docs/importing.md).
- Dependencies are locked with hashes. After changing `pyproject.toml`, run `make lock` and check `make licenses`.
- Model changes need a migration: `make revision m="..."` or `alembic revision --autogenerate -m "..."`. Review the generated file, then run `alembic upgrade head && alembic check`.
- Unknown projects return 404 with `"Project not found"`.
- Never shell out with user-controlled strings. Validate file names and keep all file access inside the project workspace.

### Frontend

- TypeScript strict, ESLint, Prettier. No CSS or UI framework (no Tailwind, shadcn/ui, or component kits): follow the **Mixsmith design system** in [docs/design-system.md](docs/design-system.md). The playground at `/design` (dev builds) shows every shared component.
- Colors, radius, spacing, type, shadows, and motion durations come from tokens in `src/styles/tokens.css` (dark first, light under `[data-theme="light"]`). Never hardcode a color in a component or feature stylesheet; add a token for both themes instead. Put styles in the matching partial (`ui.css`, `layout.css`, `projects.css`, `studio.css`, `effects.css`, `assistant.css`), imported by `global.css`.
- Build UI from `src/components/ui/` (`Button`, `IconButton`, `Icon`, `Tabs`, `SegmentedControl`, `Slider`, `Knob`, `Switch`, `Checkbox`, `Dialog`, `Menu`, `Popover`, `Tooltip`, `useToast`, `Progress`, `Skeleton`, `AudioLines`, `SearchField`, `Reveal`). Radix (`radix-ui`) gives behaviour and accessibility; Motion (`motion/react`) gives animation. Reuse `InputField`, `TextAreaField`, `SelectField`, `useForm`, and the `Loading`, `ErrorMessage`, and `EmptyState` components.
- Icons: `<Icon name="..." />` (registry in `src/design/icons.ts`); icon-only buttons use `IconButton`, which requires a `label`. Icons animate on hover or focus, or while `active` during a real operation, never all the time.
- Track colors: color tracks with `useTrackColors` and `trackStyle` from `src/design/trackColors.ts`, and show the track name and category icon too (never color alone). Use the same color for a track everywhere.
- Motion: use presets from `src/design/motion.ts`. Never block input on an animation, never tween clip positions, the playhead, or meters, and respect reduced motion (`MotionConfig` plus the Settings switch).
- Smooth scrolling (Lenis) is for content pages only. Precision surfaces (timeline, waveforms, mixer, drop zones, chat history) keep native scrolling and carry `data-lenis-prevent`.
- Honest UI: meters and progress show real data (or an indeterminate state), no invented metadata, and unsupported features are labelled, not faked.
- Performance: per-frame updates (meters, playhead, clocks) write to the DOM in `requestAnimationFrame` and run only while playing; heavy visuals use canvas or SVG; limit `backdrop-filter`.
- Every query or mutation goes through a hook in `src/hooks/`. Mutations invalidate `["projects"]`.
- Set the page title with a `<title>` element inside the page component (React 19).
- Accessible by default: labelled fields, `role="alert"` for errors, keyboard-reachable actions.

### Tests

- Every endpoint gets tests in `backend/tests/`. `conftest.py` sets `DATA_DIR` and `DATABASE_URL` to a temporary folder **before** importing the app, empties tables, and deletes workspaces after each test.
- Frontend tests (Vitest, Testing Library) sit next to the code. `src/test/fakeBackend.ts` answers the API in memory; models are always scripted.
- Browser tests (`frontend/e2e`, Playwright) run the real backend and record the real audio output. Use them for playback, comparison, and layout. See [docs/testing.md](docs/testing.md).
- Test the files on disk too (folders created, `project.json` written, trash), not just the JSON response.

## Development

With Docker (stack bound to localhost):

```bash
cp .env.example .env
docker compose up          # http://localhost:5173 (UI), http://localhost:8000/docs (API)
make test | make lint | make format | make migrate | make seed
```

Without Docker (installs from the lock files, migrates, and starts both servers):

```bash
python3 scripts/dev.py           # --full (with vocals), --demo, --setup, --check, --api-port, --web-port
```

Desktop packages (`python3 desktop/build.py`, see [docs/desktop.md](docs/desktop.md)) start `app/desktop.py`. An installed app must not write to its own folder: put caches and logs in `DATA_DIR`. The packages contain Pedalboard, so never upload or publish them without the owner's explicit approval.

Before you finish a change, run what CI runs:

```bash
cd backend && ruff check . && ruff format --check . && mypy app && alembic upgrade head && alembic check && pytest
cd frontend && npm run lint && npm run format:check && npm run typecheck && npm test && npm run build && npm run e2e
```

Point `DATA_DIR` at a temporary folder when you run migrations or try things by hand, so real projects are untouched.

## Roadmap (next foundations)

1. ~~Studio UI for tracks, effect chains, the master bus, waveforms, analysis, and renders.~~ Done.
2. Automatic stem role detection.
3. ~~AI assistants: Codex CLI and Ollama adapters behind one interface, chosen by `settings.ai_provider`.~~ Done: `app/agents`, see [docs/assistants.md](docs/assistants.md).
4. ~~MCP server exposing `app/services` operations as tools.~~ Done: `app/tools` + `app/mcp`, see [docs/mcp/README.md](docs/mcp/README.md).
5. ~~Hybrid agent orchestration: routed Ollama and Codex planning, validated plans, deterministic execution, approval, revert.~~ Done: `app/agents/orchestrator.py`, see [docs/agents.md](docs/agents.md).
6. ~~Conversational audio engineering agent: skills, context budgets, SSE runs, before/after review.~~ Done: `app/agents/runtime.py`, see [docs/agent-architecture.md](docs/agent-architecture.md). Still open: measuring real local models on a Mac mini M2 with 8 GB.
7. ~~Intelligent mastering: profiles, adaptive chain, references, loudness control, evaluation, export.~~ Done: `app/audio/mastering.py` + `app/services/masters.py`, see [docs/mastering-engine.md](docs/mastering-engine.md). Still open: listening evaluation by people, and AAC export.
8. ~~Version history, A/B comparison across versions, feedback, and the sound profile.~~ Done: see [docs/version-history.md](docs/version-history.md).
9. ~~Import of stems and of REAPER, DAWproject, and Ableton projects.~~ Done: `app/importers`, see [docs/importing.md](docs/importing.md). Still open: testing with many real projects.
10. Release: license decisions and checks on real hardware, see [docs/release-checklist.md](docs/release-checklist.md).
