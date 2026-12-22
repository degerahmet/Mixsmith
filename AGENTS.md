# AGENTS.md

Guidance for AI coding agents (and humans) working on Mixsmith.

## What Mixsmith is

A local-first, open-source AI mixing and mastering studio. Musicians import audio files and stems, Mixsmith mixes and masters them programmatically, and an optional assistant (OpenAI Codex CLI or a local Llama model through Ollama) suggests moves. Audio engineering capabilities will also be exposed through MCP.

**Hard rules:**

- **Local first.** Audio, projects, and renders stay on the user's machine. No cloud storage, telemetry, or hosted services.
- **No accounts in the studio.** Project endpoints need no login. Do not add authentication requirements, subscriptions, or paywalls.
- **No new infrastructure.** No Redis, Celery, message queues, Postgres servers, or microservices. One FastAPI process, one SQLite file, one React app. For long-running audio jobs, start with FastAPI background tasks or a thread or process pool inside the backend.
- **Originals are never modified.** Processing reads from `originals/` and writes to `previews/` or `exports/`.

## Architecture

```
frontend/  React 19 + TypeScript + Vite + TanStack Query + React Router (plain CSS)
backend/   FastAPI + SQLAlchemy 2 + Alembic + Pydantic v2, SQLite
  app/
    api/        HTTP routers, thin: validate input, call services, shape output
    services/   Business logic shared by API, CLI scripts, and (later) the MCP server
    models/     SQLAlchemy models (import every model in models/__init__.py)
    schemas/    Pydantic request/response models
    core/       Settings (config.py), dependencies, error handlers
    db/         Engine/session (SQLite pragmas), Base, custom column types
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
    exports/                   final mixes and masters
    session/project.json       readable mirror of the project row (SQLite is the source of truth)
  trash/<project-id>-<time>/   workspaces of deleted projects (moved, not deleted)
```

- Workspace folders are named by project **id**, so renaming a project never moves files.
- Always build paths with `app.services.workspace.workspace_path()`. It refuses paths outside `projects/`.
- Deleting a project moves its workspace to `trash/` so audio can be recovered.

### Domain model

- `Project`: id (UUID string), name, description, `settings` (JSON, validated by `schemas.project.ProjectSettings`), `workspace_dir`, timestamps.
- `AudioSession`: a mix of a project ("Main mix", "Radio edit"), with sample rate, bit depth, and tempo. Every new project gets a "Main mix". Tracks, processing chains, and renders will hang off sessions.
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

Errors always have the shape `{"detail": "..."}`. Validation errors add `errors: [{field, message}]`.

### Frontend routes

- `/projects`: create, open, rename, and delete projects
- `/studio/:projectId`: the studio for one project (tracks placeholder, sessions, project settings, workspace folders)
- `/settings`: app version and data locations

`src/api/` holds typed fetch functions (types in `api/types.ts` mirror the Pydantic schemas), `src/hooks/` holds TanStack Query hooks, `src/components/` holds reusable UI, and `src/pages/` holds routes.

## Coding conventions

### Backend

- Python 3.12+, `mypy --strict`, Ruff (line length 100). Type everything in `app/`.
- Keep routers thin. Put logic that the MCP server or scripts will also need in `app/services/`.
- Use the `SessionDep` dependency in routes and `SessionLocal()` in scripts.
- Timestamps use `app.db.types.UTCDateTime` with `default=utcnow`, so SQLite returns timezone-aware UTC.
- New settings go in `ProjectSettings` **with a default**, plus the matching optional field in `ProjectSettingsUpdate`. Stored JSON without the key keeps working. Mirror the change in `frontend/src/api/types.ts`.
- Model changes need a migration: `make revision m="..."` or `alembic revision --autogenerate -m "..."`. Review the generated file, then run `alembic upgrade head && alembic check`.
- Unknown projects return 404 with `"Project not found"`.
- Never shell out with user-controlled strings. Validate file names and keep all file access inside the project workspace.

### Frontend

- TypeScript strict, ESLint, Prettier. No UI framework: extend `src/styles/global.css` using the CSS variables (light and dark mode come for free).
- Reuse `InputField`, `TextAreaField`, `SelectField`, `useForm`, and the `Loading`, `ErrorMessage`, and `EmptyState` components.
- Every query or mutation goes through a hook in `src/hooks/`. Mutations invalidate `["projects"]`.
- Set the page title with a `<title>` element inside the page component (React 19).
- Accessible by default: labelled fields, `role="alert"` for errors, keyboard-reachable actions.

### Tests

- Every endpoint gets tests in `backend/tests/`. `conftest.py` sets `DATA_DIR` and `DATABASE_URL` to a temporary folder **before** importing the app, empties tables, and deletes workspaces after each test.
- Test the files on disk too (folders created, `project.json` written, trash), not just the JSON response.

## Development

With Docker (stack bound to localhost):

```bash
cp .env.example .env
docker compose up          # http://localhost:5173 (UI), http://localhost:8000/docs (API)
make test | make lint | make format | make migrate | make seed
```

Without Docker:

```bash
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload            # http://localhost:8000

cd frontend
npm ci && npm run dev                               # http://localhost:5173, proxies /api to :8000
```

Before you finish a change, run what CI runs:

```bash
cd backend && ruff check . && ruff format --check . && mypy app && alembic upgrade head && alembic check && pytest
cd frontend && npm run lint && npm run format:check && npm run typecheck && npm run build
```

Point `DATA_DIR` at a temporary folder when you run migrations or try things by hand, so real projects are untouched.

## Roadmap (next foundations)

1. Audio import: upload files and stems into `originals/`, plus a `Track` model per session (probe format, duration, channels).
2. Analysis: loudness (LUFS, true peak), spectrum, and stem roles.
3. Programmatic mix and master chain rendering to `previews/` and `exports/`.
4. AI assistants: Codex CLI and Ollama adapters behind one interface, chosen by `settings.ai_provider`.
5. MCP server exposing `app/services` operations as tools.
