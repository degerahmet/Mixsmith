# Mixsmith

A local-first AI mixing and mastering studio. Import a finished mix, stems, or a DAW project, mix and master it, compare versions at matched loudness, and export. An optional assistant (a local model through Ollama, or your own Codex CLI) can measure, suggest, and make changes that you review. Your audio never leaves your machine.

[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

![The Mixsmith studio during playback: tracks, waveforms with song sections, mixer with live meters, effects, and an assistant change waiting for review](docs/images/studio.webp)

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

#### Vocal separation with Docker

Splitting a song into vocals and instrumental is optional, so the normal image leaves it out. To add it:

1. Turn it on in `.env` and rebuild. This adds about 1.6 GB to the backend image:

   ```bash
   echo "WITH_VOCALS=true" >> .env
   docker compose up --build -d
   ```

2. Download the model once (about 0.9 GB, checked against its hash). It is kept in `backend/data`, so rebuilding does not download it again:

   ```bash
   docker compose exec backend python -m separator.download_model
   ```

3. In the studio, select a track and press the microphone button.

Give Docker at least 6 GB of memory (Docker Desktop: **Settings → Resources**): a 16-second test already used up to 3.6 GB, and long songs need more. Containers use the processor only, so a whole song takes many minutes. On an Apple Silicon Mac, the [install without Docker](docs/vocal-separation.md#install) can use the graphics chip.

For the production stack, use `docker compose -f docker-compose.prod.yml` in both steps. Its model is kept in the data volume. To remove vocal separation, set `WITH_VOCALS=false`, rebuild, and delete `models/separation` in the data folder.

## Screenshots

| | |
| --- | --- |
| [![Mastering workspace](docs/images/mastering.webp)](docs/images/mastering.webp)<br>**Master.** Compare the original and the master at matched loudness, with measurements of both. | [![Agent Only view](docs/images/assistant.webp)](docs/images/assistant.webp)<br>**Ask.** A change by a local model, measured before and after. You keep or undo it. |
| [![Version comparison](docs/images/versions.webp)](docs/images/versions.webp)<br>**Compare versions.** What changed between two versions, and how the measurements moved. | [![Home page](docs/images/home.webp)](docs/images/home.webp)<br>**Home.** Your projects, all on your machine. |

Taken from the running app with its generated demo song. The assistant is `qwen3:4b` through Ollama.

## Features

**Import.** Stereo mixes, stems (also as a ZIP), and projects from REAPER, DAWproject, and Ableton Live. A report shows what is kept, changed, and lost before anything is created. Plugins, sends, and automation are not carried over. See [importing](docs/importing.md).

**Mix.** A multitrack studio with resizable panels, live gain, pan, mute, solo, and real meters. Effect chains per track, per bus, and on the master: filters, parametric EQ, compressor, multiband compressor, sidechain ducking, de-esser, gate, true-peak limiter, saturation, reverb, delay, chorus, and stereo width. Buses group tracks or share one effect through sends. Level automation makes a track louder or softer in one section of the song. Live playback follows faders, automation, pan, mute, and solo, and the fader and mute of a bus; effects and sends are heard in renders.

**Separate.** Split a finished song into vocals and instrumental with a local model. Optional, and installed on its own. See [vocal separation](docs/vocal-separation.md).

**Measure.** Tempo, key, and song sections (estimates that you can correct: rename, move, split, and join sections), loudness (LUFS), loudness range, sample and true peak, dynamics, spectrum, clipping, stereo correlation, and masking between tracks.

**Master.** Ten profiles plus your own, an adaptive chain you can edit, loudness and true-peak targets, reference tracks, a technical report, and WAV, FLAC, or MP3 export that is read back and measured. See [mastering](docs/mastering-engine.md).

**Compare and go back.** Every change is a version you can name, preview, compare without a gap at matched loudness, and restore. Feedback can become a sound profile, only with your yes. See [versions](docs/version-history.md).

**Ask.** An assistant that sees measurements and settings, never audio. Changes come with a before and after, and you keep or undo them. Everything works without it. See [assistants](docs/assistants.md) and [local models](docs/local-models.md), and below for its [skills](#assistant-skills) and [guardrails](#guardrails).

**Connect.** A local MCP server gives the same tools to agents such as Codex CLI. See [MCP](docs/mcp/README.md).

Original files are never modified. There are no accounts, no telemetry, and no cloud services.

## Assistant skills

A skill is a [text file](backend/skills) with a workflow, safe ranges, and common mistakes for one job. All of these are active. Mixsmith picks the ones that fit each message (two to five for most requests), so a small local model is not flooded. Messages in English work best; common Turkish studio words are understood too.

| Skill | What it is for | Try saying |
| --- | --- | --- |
| `audio-analysis` | Measure and explain loudness, peaks, tone, dynamics, stereo | "How loud is my mix?" |
| `gain-staging` | First balance and headroom, with faders and pan only | "Give me a rough balance" |
| `mixing-engineer` | General mixing across several tracks | "Balance vocals, drums, bass, and guitar" |
| `drum-processing` | Punch, attack, cymbals, transients | "Make the drums punchier" |
| `low-end` | Bass, sub, and kick against bass | "Tighten the kick and bass" |
| `guitar-processing` | Mud, fizz, doubles, room for the vocal | "Make the guitar warmer" |
| `keys-synths` | Piano, organ, pads, synths | "Make the pads sit behind the vocal" |
| `stereo-depth` | Left to right, front to back, mono compatibility | "Give the mix more depth" |
| `vocal-processing` | Clarity, harshness, sibilance, level of the lead vocal | "Make the vocals clearer" |
| `backing-vocals` | Harmonies, doubles, ad-libs behind the lead | "Tuck the backing vocals in, turn them down" |
| `arrangement-analysis` | Which parts fight for the same frequencies | "What is masking my vocal?" |
| `mastering-engineer` | Profiles, chain, loudness target, true peak | "Master this for streaming" |
| `reference-analysis` | Differences from a reference track | "Compare it with my reference" |
| `audio-quality-control` | Technical checks after a change or before an export | "Is anything wrong with the mix?" |
| `delivery-check` | Fit for streaming, club, video, or broadcast, and the export | "Is it ready for Spotify?" |
| `teaching` | Explains each decision so you can repeat it | "Teach me how to EQ this guitar" |

The ranges in skills are common starting points, not rules. How skills are chosen and how to add one: [skills](docs/agent-skills.md).

## Guardrails

These are enforced by code, not only by instructions to the model.

| Guardrail | What happens |
| --- | --- |
| Originals are safe | Processing reads your files and writes new ones. No tool can edit or delete an imported file. |
| Only what you asked for | A question gets read-only tools. Tools that change the mix are offered only when the message asks for a change, and export tools only when it asks for an export. |
| One project | The assistant reaches the open project only. It has no shell and no free file access. |
| You decide | After a change to the mix, Mixsmith renders and measures before and after. You keep or undo. If two tracks fit a name, it asks first. |
| Technical checks | New clipping, true peak over the project's ceiling, unexpected loudness change, lost dynamics, and mono problems are reported. The model gets at most 2 tries to correct them (3 on the `performance` profile). |
| Safe ranges | EQ within ±12 dB per band, compressor ratio up to 20, limiter drive up to 12 dB, reverb and delay level up to 0.6, delay feedback up to 0.7, saturation drive up to 18 dB, de-esser cut up to 12 dB, sidechain ducking up to 18 dB. Faders of tracks and buses between -60 and +12 dB, at most 12 dB per move; sends and section levels up to +6 dB. Mastering ranges are tighter. You can still set any value by hand. |
| Limits | At most 16 tools and 12 tool calls per message by default, plus a time limit. Repeated failing calls and duplicate effects are refused. |
| No overwriting your edits | A change based on an old version of the session is refused, also when you edit while the assistant works. |
| Text is not a command | Track and file names are marked as labels. They cannot add tools, reach another project, or raise a limit. |
| Local stays local | Ollama must run on your machine. Codex is a cloud service: it is off until you allow it, gets measurements and settings but never audio, and is never switched to automatically. |

What guardrails cannot do: the assistant cannot hear. It works from measurements, and passing every check does not mean that it sounds better. The safe ranges and limits apply to the built-in assistant; another agent that you connect through [MCP](docs/mcp/README.md) is held to the engine's own ranges. Details: [agent architecture](docs/agent-architecture.md).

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
