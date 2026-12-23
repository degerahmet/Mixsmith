# Troubleshooting

More specific pages: [assistant](agent-troubleshooting.md), [mastering](mastering-troubleshooting.md).

## Setup

| Problem | What to do |
| --- | --- |
| "Python 3.12 or newer is required" | Install it, and run `python3.12 scripts/dev.py`. |
| "Could not create a virtual environment" | On Debian or Ubuntu: `apt install python3-venv`. |
| "Port 8000 is in use" | Mixsmith may already be running: open http://localhost:5173. Otherwise stop the other program, or pass `--api-port 8001 --web-port 5174`. |
| An installation was interrupted or behaves oddly | Delete `backend/.venv` and `frontend/node_modules`, then run the script again. Your music is not in these folders. |
| Is my installation healthy? | `python3 scripts/dev.py --check` starts it with an empty data folder, tests it, and stops. |

## Audio

| Problem | What to do |
| --- | --- |
| A file cannot be read | Open it in another program first. Mixsmith decodes WAV, FLAC, MP3, and AIFF by itself; FFmpeg helps with unusual variants. Settings shows whether FFmpeg was found. |
| "File too large" | Raise `MAX_UPLOAD_MB` in `.env` and restart. |
| I do not hear an effect | Effects are applied in renders. The live mix has gain, pan, mute, and solo. |
| Playback does not start | Browsers need a click first. Check the volume in the player, and the output device of the system. |
| Clicks or dropouts while the assistant works | Use the `low_memory` hardware profile and a smaller model, and close other large apps. |
| "Vocal separation is not installed" | It is optional: `python3 scripts/setup_vocals.py`, or with Docker [these steps](vocal-separation.md#with-docker). See [vocal separation](vocal-separation.md). |
| Separating vocals runs out of memory | Close other large apps, and stop the local assistant's model with `ollama stop <model>`. |
| Export is quieter than other songs | Mixsmith does not raise loudness on its own. Create a master, and choose a loudness target. |

## Import

| Problem | What to do |
| --- | --- |
| Audio is missing | Drop the whole project folder, or "Collect All and Save" (Live) or save with copied media (REAPER) first. |
| It sounds different from my DAW | Plugins, sends, and automation are not carried over; the report lists them. Export stems for an exact start. |
| A ZIP is refused | It may hold too many files or expand too much. Unpack it and drop the folder. |

## Data

| Problem | What to do |
| --- | --- |
| Where are my projects? | Settings shows the data folder. |
| I deleted a project | Its files are in `DATA_DIR/trash/`. |
| Move to another disk or machine | Stop Mixsmith, copy the whole data folder, and set `DATA_DIR`. |
| Backup | Stop Mixsmith and copy the data folder. It holds the database and all audio. |
| An update fails with a database error | Restore your backup, and report the migration named in the message. |

## Production stack

Behind the bundled nginx, uploads have no size limit of their own; the backend enforces
`MAX_UPLOAD_MB`. If you add another proxy, allow large bodies and turn off response buffering
for `/api/`, or the assistant's live progress arrives late.
