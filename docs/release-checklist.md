# Release checklist

For a person. Nothing here is automated on purpose: a release is published by a maintainer
after listening. Do not tag before every box in the first two sections is checked.

## 1. Decisions

- [x] Project license: PolyForm Noncommercial 1.0.0 stays, no commercial use (owner, 2026-12-23)
- [x] Pedalboard conflict: share source only for now (owner, 2026-12-23). Replace Pedalboard
      before sharing images or installers ([dependency-licenses.md](dependency-licenses.md))
- [ ] "Source-available" used everywhere, including the GitHub repository description
- [ ] Private vulnerability reporting is switched on, as CONTRIBUTING.md promises

## 2. Checks on real hardware

The owner tried Mixsmith on their Mac on 2026-12-23 and reported that it works well. Which rows
of this table that covered was not recorded, so none is marked as done.

| Check | How | Expected |
| --- | --- | --- |
| Fresh setup on macOS (Apple Silicon) | In a new clone: `python3 scripts/dev.py --check --demo` | "Check passed" |
| Desktop packages | Install the `.dmg` on a Mac and the `.exe` on a PC ([desktop.md](desktop.md)), import a song, separate it, export, quit, and start again | Works, apart from the warning about an unknown developer |
| Docker | `docker compose up --build`, open http://localhost:5173, import a file | Works; Settings finds Ollama if it runs on the host |
| Production images | `SECRET_KEY=... make prod-up`, import a file over 1 MB at http://localhost:8080 | Import succeeds |
| Real Ollama | `cd backend && MIXSMITH_LIVE_OLLAMA=qwen3:4b .venv/bin/pytest tests/test_assistant_ollama.py -k live` | Passes; otherwise note the model and the message |
| Real Codex (uses quota) | `cd backend && MIXSMITH_LIVE_CODEX=1 .venv/bin/pytest tests/test_assistant_codex.py -k live` | Passes with the version listed in assistants.md |
| Memory on an 8 GB Mac | `cd backend && .venv/bin/python scripts/benchmark_agents.py --ollama --profile low_memory --json /tmp/bench.json`, with Activity Monitor open | Memory pressure stays out of red; note peak memory and seconds |
| Vocal separation on an 8 GB Mac | `python3 scripts/setup_vocals.py`, then separate a whole song with Activity Monitor open | Finishes; note the time and peak memory of the Python process, and listen to both tracks |
| Dropouts | Play a 16-track session on speakers for five minutes while the assistant answers and a render runs | No clicks or gaps |
| Real DAW projects | Import one REAPER, one DAWproject, and one Ableton project of your own, and compare with a bounce from that program | Same timing; level differences are explained by the report |
| Listening | `cd backend && .venv/bin/python -m app.evaluation --before mix.wav --after master.wav --out /tmp/evaluation`, then fill in the sheet on two playback systems | Written notes from at least one person who did not make the master |

## 3. Automated checks

- [ ] CI is green on the release commit
- [ ] `make lock` gives no surprising change; `make licenses` shows nothing new marked `!`
- [ ] An existing data folder from the last version migrates (copy it first, then start with
      `DATA_DIR` set to the copy)

## 4. Content

- [ ] Version set in `backend/app/__init__.py` and `frontend/package.json`
- [ ] README features match what the app does; known limits are listed
- [ ] No credentials, private music, conversations, or databases in Git:
      `git ls-files | grep -iE '\.(db|wav|flac|mp3|aiff?|als|rpp|env)$'` prints nothing
- [ ] Release notes: features, limits, migration notes, and thanks

## 5. Publish

- [ ] Tag the commit, create the GitHub release, and attach only source: no Docker images,
      installers, or desktop builds
