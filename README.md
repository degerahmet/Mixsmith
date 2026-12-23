# Mixsmith

A local-first AI mixing and mastering studio. Import a finished mix, stems, or a DAW project, mix and master it, compare versions at matched loudness, and export. An optional assistant (a local model through Ollama, or your own Codex CLI) can measure, suggest, and make changes that you review. Your audio never leaves your machine.

[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

> **Status: pre-release (0.1.0).** The features below work and are covered by automated tests with generated audio, a real browser, and simulated AI models. Not yet verified: real models on an 8 GB Mac, playback on slow machines, a wide range of real DAW projects, and listening tests. See the [release checklist](docs/release-checklist.md).

## Quickstart

You need Python 3.12+ and Node 22.22+. FFmpeg is optional.

```bash
git clone https://github.com/degerahmet/mixsmith.git
cd mixsmith
python3 scripts/dev.py --demo
```

This installs the locked dependencies, creates a demo song, and starts the studio at http://localhost:5173. Run it again any time to start; leave out `--demo` if you do not want the song. The [ten-minute tour](docs/quickstart.md) goes from import to a finished master.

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

Codex CLI is not available inside the container. Ollama on your machine is.

## Features

**Import.** Stereo mixes, stems (also as a ZIP), and projects from REAPER, DAWproject, and Ableton Live. A report shows what is kept, changed, and lost before anything is created. Plugins, sends, and automation are not carried over. See [importing](docs/importing.md).

**Mix.** A multitrack studio with resizable panels, live gain, pan, mute, solo, and real meters. Effect chains per track and on the master: filters, parametric EQ, compressor, true-peak limiter, reverb, saturation, and stereo width. Effects are heard in renders.

**Separate.** Split a finished song into vocals and instrumental with a local model. Optional, and installed on its own. See [vocal separation](docs/vocal-separation.md).

**Measure.** Loudness (LUFS), loudness range, sample and true peak, dynamics, spectrum, clipping, stereo correlation, and masking between tracks.

**Master.** Ten profiles plus your own, an adaptive chain you can edit, loudness and true-peak targets, reference tracks, a technical report, and WAV, FLAC, or MP3 export that is read back and measured. See [mastering](docs/mastering-engine.md).

**Compare and go back.** Every change is a version you can name, preview, compare without a gap at matched loudness, and restore. Feedback can become a sound profile, only with your yes. See [versions](docs/version-history.md).

**Ask.** An assistant that sees measurements and settings, never audio. Changes come with a before and after, and you keep or undo them. Everything works without it. See [assistants](docs/assistants.md) and [local models](docs/local-models.md).

**Connect.** A local MCP server gives the same tools to agents such as Codex CLI. See [MCP](docs/mcp/README.md).

Original files are never modified. There are no accounts, no telemetry, and no cloud services.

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
    session/import/            source project document and import report, if imported
  imports/                     files waiting for you to confirm an import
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
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama server; other machines are refused |
| `AGENT_HARDWARE_PROFILE` | `low_memory` | `balanced` (16 GB) or `performance` (32 GB) |
| `SECRET_KEY` | dev value | Signs tokens for the optional account endpoints the studio does not use |

[.env.example](.env.example) lists every variable.

## Common commands

```bash
python3 scripts/dev.py           # set up if needed, and start (make dev)
python3 scripts/dev.py --check   # test the installation with an empty data folder
make licenses                    # list dependency licenses
make lock                        # update the backend lock files (needs uv)
```

With the Docker stack:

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

## Documentation

| For musicians | For developers |
| --- | --- |
| [Quickstart](docs/quickstart.md) | [Architecture](docs/architecture.md) |
| [Importing music](docs/importing.md) | [Tests and evaluation](docs/testing.md) |
| [Versions and comparison](docs/version-history.md) | [MCP server](docs/mcp/README.md) and [tools](docs/agent-tools.md) |
| [Vocal separation](docs/vocal-separation.md) | |
| [Mastering](docs/mastering-engine.md) and [export](docs/audio-export.md) | [Agent](docs/agent-architecture.md) and [skills](docs/agent-skills.md) |
| [Assistants](docs/assistants.md) and [local models](docs/local-models.md) | [Design system](docs/design-system.md) |
| [Privacy](docs/privacy.md) | [Dependency licenses](docs/dependency-licenses.md) |
| [Troubleshooting](docs/troubleshooting.md) | [Release checklist](docs/release-checklist.md) |

## Tech stack

FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, SQLite · Pedalboard, NumPy, SciPy, librosa, pyloudnorm, soundfile, FFmpeg · React 19, TypeScript, Vite, TanStack Query, React Router · Pytest, Vitest, Playwright, Ruff, mypy, ESLint, Prettier · GitHub Actions CI.

Mixsmith started from a FastAPI and React starter kit. Its optional account and example `items` endpoints are still in the backend but unused by the studio.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) for architecture, conventions, and the checks to run before opening a pull request.

## License

[PolyForm Noncommercial 1.0.0](LICENSE): free for noncommercial use. Commercial use is not allowed, so Mixsmith is source-available, not open source by the OSI definition. Parts derived from fastapi-react-starter are MIT licensed; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Dependencies have their own licenses, and [one of them](docs/dependency-licenses.md) means that only source code is shared for now, not images or installers.
