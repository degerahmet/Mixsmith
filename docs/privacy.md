# Privacy

Mixsmith runs on your machine. It has no accounts, no telemetry, and no cloud storage. The
servers listen on this machine only.

| What | Where it is | Leaves your machine |
| --- | --- | --- |
| Audio, projects, renders, exports | `DATA_DIR/projects/` | Never |
| Settings, versions, feedback, sound profile, conversations | `DATA_DIR/mixsmith.db`, `assistant.json`, `mastering_profiles.json` | Only as part of an assistant request, below |
| Files waiting for an import | `DATA_DIR/imports/`, up to 24 hours | Never |
| Panel sizes, theme, volume, favorites | Your browser | Never |

## The assistants

| | Ollama | OpenAI Codex CLI |
| --- | --- | --- |
| Runs | On your machine. Other addresses are refused. | At OpenAI |
| On by default | Used only when you choose it | Off until you allow it in Settings |
| Gets | Your messages, measurements, settings, file and track names, confirmed preferences | The same |
| Gets audio | Never | Never |

Mixsmith never moves from the local to the cloud assistant by itself. Project and track names
are part of what a model sees, so rename them if they are confidential. What OpenAI does with
a request depends on your agreement with OpenAI.

## Deleting

Deleting a project moves its folder to `DATA_DIR/trash/`. Empty that folder to erase the
audio. To erase everything, stop Mixsmith and delete `DATA_DIR`.

## Network access

The app itself makes no requests to the internet. Setup downloads packages from PyPI and npm.
The optional vocal separation is set up by its own script, which also downloads a model from
Hugging Face and GitHub, after asking or with `--full`; separating itself is offline.
Ollama and Codex CLI are separate programs with their own update checks and policies.

## Reporting a problem

Logs and reports can contain project and file names. Read them before you attach them to an
issue. Do not attach music that you may not share; the demo song or generated tones are
usually enough.
