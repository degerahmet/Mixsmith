# Tests and evaluation

| What | Command | Needs |
| --- | --- | --- |
| Backend: API, DSP, imports, agents, MCP | `cd backend && .venv/bin/pytest` | Nothing else |
| Backend lint and types | `.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy app` | |
| Migrations | `DATA_DIR=$(mktemp -d) .venv/bin/alembic upgrade head`, then `alembic check` | |
| Frontend | `cd frontend && npm run lint && npm run format:check && npm run typecheck && npm test && npm run build` | |
| Browser | `cd frontend && npx playwright install chromium && npm run e2e` | `backend/.venv` |
| Whole setup | `python3 scripts/dev.py --check` | Python and Node |

## What is real and what is simulated

- **Audio is real.** DSP tests process generated tones, impulses, noise, and silence, and
  measure the result. Where possible they compare with an independent measurement: FFmpeg's
  EBU R 128 meter for loudness and true peak, and a null test for imported mixes. Tests that
  need FFmpeg are skipped without it.
- **Browser tests are real.** They run Chromium against the real backend with an empty data
  folder, and record what the page sends to the speakers to find gaps, clicks, and level
  differences. The assistant in them is a scripted Ollama server (`e2e/fakeOllama.mjs`).
- **AI models are simulated.** Provider tests use a scripted Ollama server and a stand-in for
  the Codex CLI. They cover malformed tool calls, timeouts, small contexts, and missing
  models. They do not show how well a real model works.
- **The vocal separation model is simulated** by a script with the same command line. See
  [vocal-separation.md](vocal-separation.md) for the real one.
- **jsdom has no audio.** Component tests use a fake audio context. Only the browser tests say
  something about playback.

## Optional checks with real providers

These are never part of CI. See [agent-runtime.md](agent-runtime.md#tests).

## Before and after, for your ears

```bash
cd backend
.venv/bin/python -m app.evaluation --out /tmp/evaluation                       # the demo song
.venv/bin/python -m app.evaluation --before mix.wav --after master.wav --out /tmp/evaluation
```

This writes a report with both sets of measurements, loudness-matched files `X` and `Y` in
random order, the key, and a listening sheet. Fill in the sheet before you open the key. The
report says what changed and never which one is better.

## Not covered by any automated test

- Real playback on speakers, and dropouts on slow machines
- Memory use with a real model on an 8 GB Mac
- Answers of real Ollama and Codex models
- A wide range of real projects from each DAW
- Whether a mix or master is good

[release-checklist.md](release-checklist.md) has the exact steps for these.
