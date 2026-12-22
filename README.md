# Mixsmith

A local-first, open-source AI mixing and mastering studio. Import your audio and stems, mix and master them programmatically, and get suggestions from OpenAI Codex CLI or a local Llama model through Ollama. Your audio never leaves your machine.

[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

> **Status: early foundation.** Projects, sessions, local workspaces, and the audio engine (import, analysis, effects, offline rendering) work through the API. A local stdio MCP server exposes the engine to agents such as Codex CLI ([docs/mcp](docs/mcp/README.md)). The studio UI for the engine and AI assistants are next (see [AGENTS.md](AGENTS.md#roadmap-next-foundations)).

## Features

- Projects with create, open, rename, and delete
- A workspace folder per project on your disk: `originals/`, `references/`, `previews/`, `exports/`, `session/`
- Project settings: sample rate, bit depth, loudness target (LUFS), true peak ceiling, export format, AI assistant (none, Codex CLI, or Ollama)
- AI assistant chat in the studio: a local Llama model through Ollama (nothing leaves your machine), or your installed OpenAI Codex CLI with the login it already has (cloud, opt-in; it sees measurements and settings, never audio). See [docs/assistants.md](docs/assistants.md).
- Audio sessions per project, such as a main mix and a radio edit
- Audio import of WAV, FLAC, MP3, and AIFF files and stems, with validation, start offsets for alignment, and waveform overviews
- Analysis: integrated loudness (LUFS), loudness range, RMS, sample and true peak, crest factor, spectrum, clipping, stereo correlation, silence, and frequency masking between tracks
- Per-track and master effect chains: gain, pan, high-pass and low-pass filters, parametric EQ, compressor, true-peak limiter, reverb, and saturation
- Deterministic offline rendering in the background, with sample-rate conversion and alignment, to WAV, FLAC, or AIFF. Original files are never modified
- Mastering of a mix, render, or stereo file: ten profiles plus your own, an adaptive chain you can edit, loudness and true-peak targets, reference tracks, loudness-matched comparison, a technical report, and WAV, FLAC, or MP3 export. No AI needed. See [docs/mastering-engine.md](docs/mastering-engine.md).
- SQLite storage that persists across restarts, with no database server
- No accounts, no cloud services, nothing to sign up for
- React studio UI with Projects, Studio, and Settings pages, plus light and dark mode

## Quickstart

### With Docker

```bash
cp .env.example .env
docker compose up
```

| URL | What |
| --- | --- |
| http://localhost:5173 | Mixsmith studio |
| http://localhost:8000/docs | API docs |
| http://localhost:8000/health | Health check with version |

Your data is stored in `backend/data/` on your machine.

### Without Docker

You need Python 3.12+ and Node 22+. FFmpeg is optional: the audio engine uses it as a fallback decoder (`brew install ffmpeg` or `apt install ffmpeg`).

```bash
# Backend
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload

# Frontend, in a second terminal
cd frontend
npm ci
npm run dev
```

Then open http://localhost:5173.

## Where your data lives

```
backend/data/                  (set DATA_DIR in .env to move it, e.g. ~/Music/Mixsmith)
  mixsmith.db                  SQLite database
  projects/<project-id>/
    originals/                 imported audio and stems, never modified
    references/                reference tracks
    previews/                  renders for listening
    exports/                   final mixes and masters
    session/project.json       readable copy of the project's metadata
  trash/                       workspaces of deleted projects
```

Deleting a project moves its folder to `trash/` instead of erasing your audio. Empty that folder yourself when you are sure.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATA_DIR` | `backend/data` | Database and project workspaces |
| `DATABASE_URL` | `sqlite:///<DATA_DIR>/mixsmith.db` | Override the database location |
| `CORS_ORIGINS` | `http://localhost:5173` | Browser origins allowed to call the API |
| `ENVIRONMENT` | `development` | `production` requires a real `SECRET_KEY` |
| `AUDIO_WORKERS` | `2` | Renders that run at the same time |
| `MAX_UPLOAD_MB` | `2048` | Largest audio file accepted on import |
| `SECRET_KEY` | dev value | Signs tokens for the optional account endpoints the studio does not use |

## Common commands

```bash
make up        # build and start the dev stack
make down      # stop it (your data in backend/data is kept)
make test      # backend tests
make lint      # Ruff, mypy, ESLint, Prettier, tsc
make format    # auto-format everything
make migrate   # apply database migrations
make revision m="add tracks"   # create a migration from model changes
make seed      # create a demo project
```

`make prod-up` runs a production-style build (nginx plus the API) on http://localhost:8080, with data in a Docker volume.

## Tech stack

FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, SQLite · Pedalboard, NumPy, SciPy, librosa, pyloudnorm, soundfile, FFmpeg · React 19, TypeScript, Vite, TanStack Query, React Router · Pytest, Ruff, mypy, ESLint, Prettier · GitHub Actions CI.

Mixsmith started from a FastAPI and React starter kit. Its optional account and example `items` endpoints are still in the backend but unused by the studio.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) for architecture, conventions, and the checks to run before opening a pull request.

## License

[PolyForm Noncommercial 1.0.0](LICENSE). Parts derived from fastapi-react-starter are MIT licensed; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
