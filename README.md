# Mixsmith

**A music studio on your own computer.** Bring in a song, pull the vocals out of it, balance the parts, make it sound finished, and save it. Your music never leaves your computer, and your original files are never changed. No account, no subscription.

[![License: PolyForm Noncommercial](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue.svg)](LICENSE)

![The Mixsmith studio during playback: tracks, waveforms with song sections, mixer with live meters, effects, and an assistant change waiting for review](docs/images/studio.webp)

> **This is an early version (0.1.0).** The features below work and are covered by automated tests with generated audio, a real browser, and simulated AI models. The full installation below was tested on Linux only so far. Not yet verified: the same steps on a Mac and on Windows, real AI models on an 8 GB Mac, playback on slow machines, a wide range of real DAW projects, and listening tests. See the [release checklist](docs/release-checklist.md).

**[Install it](#install)** · [Your first song](#your-first-song) · [Something went wrong?](#something-went-wrong) · [All features](#features) · [For developers](#for-developers)

## Install

You do not need to know how to program. You install two free programs, download Mixsmith, and paste one line. Plan about half an hour, most of it waiting.

**What your computer needs**

| | |
| --- | --- |
| Computer | A Mac with an Apple chip (M1 or newer) and macOS 14 or newer, or a PC with 64-bit Windows 10 or 11. On an older Intel Mac, use [Docker](#another-way-docker). |
| Memory | 8 GB to mix and master. 16 GB is better for separating vocals. |
| Free space | About 6 GB |
| Internet | Only to install. Afterwards it works offline. |

On a Mac, the Apple menu → **About This Mac** shows the chip, the memory, and the macOS version.

### Step 1: Install Python 3.13

Open the [Python 3.13 page](https://www.python.org/downloads/release/python-31317/), scroll down to **Files**, and download:

- **Mac:** *macOS installer*
- **Windows:** *Windows installer (64-bit)*

Open the downloaded file and click through it. Please take 3.13, even if a newer version is offered: vocal separation does not work with newer ones yet.

### Step 2: Install Node.js

Open [nodejs.org](https://nodejs.org/en/download), download the installer of the version marked **LTS**, open it, and click through it. The suggested settings are fine.

### Step 3: Download Mixsmith

[**Download Mixsmith (ZIP)**](https://github.com/degerahmet/mixsmith/archive/refs/heads/main.zip)

- **Mac:** double-click the ZIP. You get a folder named like `mixsmith-main`.
- **Windows:** right-click the ZIP, choose **Extract All**, and then **Extract**.

You can leave the folder in Downloads or move it. Do not put it in a folder that syncs with iCloud or OneDrive, because it gets large.

### Step 4: Start it

**Mac**

1. Open the **Terminal** app (press ⌘ and Space, type `Terminal`, press Enter).
2. Type `cd` and a space, drag the Mixsmith folder into the window, and press Enter.
3. Copy this line, paste it, and press Enter:

   ```bash
   python3.13 scripts/dev.py --full
   ```

**Windows**

1. Open the Mixsmith folder until you see folders called `backend` and `frontend`.
2. Click the address bar at the top of the window, type `powershell`, and press Enter.
3. Copy this line, paste it, and press Enter:

   ```powershell
   py -3.13 scripts/dev.py --full
   ```

This installs the **full version, with vocal separation**. The first time takes a while, because it downloads about 2 GB, and at times nothing seems to happen. That is normal. When it is done, Mixsmith opens in your browser at http://localhost:5173.

**Keep that window open while you use Mixsmith.** It is the engine; the browser is only the screen.

## Your first song

1. Click **Import project**, then **Stereo mix**. Choose a song (WAV, FLAC, MP3, or AIFF), and click **Check the file**, **Create project**, and **Open in studio**.
2. **Separate the vocals.** Click the song in the timeline, then the small microphone, then **Separate**. This takes a few minutes, and longer on a slow computer. You get two new tracks, *Vocals* and *Instrumental*, and the original track goes silent.
3. **Listen.** Press Play at the bottom. On each track, **M** silences it and **S** plays it alone. For a karaoke version, silence the vocals.
4. **Mix.** Drag the faders to make a track louder or softer.
5. **Save.** Click **Export**, then **Download WAV**.
6. **Make it sound finished (optional).** Click **Master**, **Create a master**, **Create master**, and **Render master**. Compare *Original* and *Mastered*, then save it in the **Export** tab.

You cannot break anything. Every change is kept under **History**, and you can always go back.

Separation is an estimate, so a little of one part can be heard in the other. Only use music that you have the right to use.

## Every day

| I want to | How |
| --- | --- |
| Start Mixsmith | Repeat [step 4](#step-4-start-it). It is quick after the first time. |
| Stop it | Close the Terminal or PowerShell window. Your work is already saved. |
| Find my projects | They are in a folder called `Mixsmith Projects` in your home folder (next to Documents). **Settings** in Mixsmith shows it too. |
| Make a backup | Stop Mixsmith, and copy the `Mixsmith Projects` folder to another disk. |
| Update | Stop Mixsmith, download it again ([step 3](#step-3-download-mixsmith)), and do step 4 with the new folder. Your projects stay. You can then delete the old folder, but only if **Settings** shows your projects in `Mixsmith Projects` and not inside the old folder. |
| Remove it | Delete the `mixsmith-main` folder. Delete the `Mixsmith Projects` folder too **only if you no longer want your projects**. |

## Something went wrong?

| What you see | What to do |
| --- | --- |
| `command not found: python3.13`, or `py` is not recognized | Python 3.13 is missing. Do step 1 again, then open a **new** Terminal or PowerShell window. |
| `can't open file ... scripts/dev.py` | The window is not in the Mixsmith folder. Do the first two points of step 4 again. |
| `Node 22.22 or newer ... is required` | Do step 2, then open a new window. |
| `Port 8000 is in use` or `Port 5173 is in use` | Mixsmith is probably running already. Open http://localhost:5173. |
| `only ... MB is free` | The disk is too full. Free some space, and do step 4 again. |
| `Vocal separation was not installed` | The rest of Mixsmith works. The line above it says why. Do step 4 again to retry. |
| "There was not enough memory" while separating | Close other programs and browser tabs, and try again. |
| The browser page does not load | Look at the window from step 4. It must be open. If it shows an error, close it and do step 4 again. |

More answers: [troubleshooting](docs/troubleshooting.md). Still stuck? [Open an issue](https://github.com/degerahmet/mixsmith/issues) and paste the last lines from the window. Issues are public, so remove names you want to keep private.

## Optional: an AI helper

You can ask an assistant for help in plain words, such as "make the vocals clearer". It is not needed for anything above. It sees measurements and settings, never your audio.

The private way runs on your computer: install [Ollama](https://ollama.com/download), run `ollama pull qwen3:4b` in Terminal or PowerShell (about 2.5 GB), and choose it under **Choose assistant** in the studio. See [assistants](docs/assistants.md).

## Another way: Docker

If you already use [Docker](https://docs.docker.com/get-started/get-docker/), or have an Intel Mac, this one line in the Mixsmith folder also installs the full version, without Python and Node:

```bash
docker compose -f docker-compose.full.yml up -d --build
```

Then open http://localhost:8080. The vocal model downloads in the background for a few minutes. Separating is slower than without Docker on a Mac with an Apple chip, because Docker cannot use its graphics part. Give Docker at least 6 GB of memory. Stop it with `docker compose -f docker-compose.full.yml down`; your projects are kept in a Docker volume. Do not add `-v` to that line, because it deletes them.

## Screenshots

| | |
| --- | --- |
| [![Mastering workspace](docs/images/mastering.webp)](docs/images/mastering.webp)<br>**Master.** Compare the original and the master at matched loudness, with measurements of both. | [![Agent Only view](docs/images/assistant.webp)](docs/images/assistant.webp)<br>**Ask.** A change by a local model, measured before and after. You keep or undo it. |
| [![Version comparison](docs/images/versions.webp)](docs/images/versions.webp)<br>**Compare versions.** What changed between two versions, and how the measurements moved. | [![Home page](docs/images/home.webp)](docs/images/home.webp)<br>**Home.** Your projects, all on your machine. |

Taken from the running app with its generated demo song. The assistant is `qwen3:4b` through Ollama.

## Features

**Import.** Stereo mixes, stems (also as a ZIP), and projects from REAPER, DAWproject, and Ableton Live. A report shows what is kept, changed, and lost before anything is created. Plugins, sends, and automation are not carried over. See [importing](docs/importing.md).

**Mix.** A multitrack studio with resizable panels, live gain, pan, mute, solo, and real meters. Effect chains per track, per bus, and on the master: filters, parametric EQ, compressor, multiband compressor, sidechain ducking, de-esser, gate, true-peak limiter, saturation, reverb, delay, chorus, and stereo width. Buses group tracks or share one effect through sends. Level automation makes a track louder or softer in one section of the song. Live playback follows faders, automation, pan, mute, and solo, and the fader and mute of a bus; effects and sends are heard in renders.

**Separate.** Split a finished song into vocals and instrumental with a local model. Included in the full version. See [vocal separation](docs/vocal-separation.md).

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

## For developers

You need Python 3.12+ (3.12 or 3.13 for vocal separation) and Node 22.22+. FFmpeg is optional.

```bash
git clone https://github.com/degerahmet/mixsmith.git
cd mixsmith
python3 scripts/dev.py --demo
```

This installs the locked dependencies, creates a demo song, and starts the studio at http://localhost:5173 (API docs: http://localhost:8000/docs). The [ten-minute tour](docs/quickstart.md) goes from import to a finished master.

```bash
python3 scripts/dev.py           # set up if needed, and start (make dev)
python3 scripts/dev.py --full    # also vocal separation, projects in ~/Mixsmith Projects, open the browser
python3 scripts/dev.py --check   # test the installation with an empty data folder
make licenses                    # list dependency licenses
make lock                        # update the backend lock files (needs uv)
```

To build a `.dmg` or `.exe` with everything inside, for your own computers, run `python3 desktop/build.py`: see [desktop app](docs/desktop.md).

The development stack in Docker, with hot reload:

```bash
cp .env.example .env
make up        # build and start (docker compose up)
make down      # stop it (your data in backend/data is kept)
make test      # backend tests
make lint      # Ruff, mypy, ESLint, Prettier, tsc
make format    # auto-format everything
make migrate   # apply database migrations
make revision m="add tracks"   # create a migration from model changes
make seed      # create a demo project
```

`make prod-up` runs a production-style build (nginx plus the API) on http://localhost:8080, with data in a Docker volume. Codex CLI is not available inside the containers. Ollama on your machine is. These two stacks leave vocal separation out: [how to add it](docs/vocal-separation.md#with-docker).

### Where your data lives

```
~/Mixsmith Projects/           (after --full; otherwise backend/data, or DATA_DIR in .env)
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

### Configuration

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

### Tech stack

FastAPI, SQLAlchemy 2, Alembic, Pydantic v2, SQLite · Pedalboard, NumPy, SciPy, librosa, pyloudnorm, soundfile, FFmpeg · React 19, TypeScript, Vite, TanStack Query, React Router · Pytest, Vitest, Playwright, Ruff, mypy, ESLint, Prettier · GitHub Actions CI.

Mixsmith started from a FastAPI and React starter kit. Its optional account and example `items` endpoints are still in the backend but unused by the studio.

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
| | [Desktop app](docs/desktop.md) |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and [AGENTS.md](AGENTS.md) for architecture, conventions, and the checks to run before opening a pull request.

## License

[PolyForm Noncommercial 1.0.0](LICENSE): free for noncommercial use. Commercial use is not allowed, so Mixsmith is source-available, not open source by the OSI definition. Parts derived from fastapi-react-starter are MIT licensed; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Dependencies have their own licenses, and [one of them](docs/dependency-licenses.md) means that only source code is shared for now, not images or installers.
