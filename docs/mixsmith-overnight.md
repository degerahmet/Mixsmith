# Overnight implementation checkpoint

Working record for the overnight run. Status words: **verified** (tests or a browser run
prove it), **partial**, **blocked**, **pending**.

- Deadline: 2026-12-23 08:00 Europe/Istanbul (05:00 UTC). Set once; do not extend.
- Branch: `claude/project-thread-o7f6ox`. Base: `main` at `a7f2f1d`, which holds Prompts 6 and 7.
- No other writer uses this branch. It is not merged; that is the owner's decision.
- Last verified implementation commit: see "Test results". Later commits change only this file.

## Status

| Item | Status | Evidence |
| --- | --- | --- |
| 1 Projects, workspaces, settings | verified | `test_projects.py`, `test_health.py`, `test_migrations.py` |
| 2 Audio engine | verified | `test_audio_*.py`, `test_tracks_api.py`, `test_renders_api.py`; loudness within 0.1 LU and true peak within 0.1 dB of FFmpeg |
| 3 Studio, playback, meters | verified | `e2e/playback.spec.ts`, `e2e/studio.spec.ts` (recorded output) |
| 4 MCP and tools | verified | `test_mcp_server.py`, `test_tool_registry.py` |
| 5 Codex and Ollama adapters | partial | Contract tests with simulated providers pass. No real model or login was available. |
| 6 Agent and skills | partial | `test_agent_*.py`, `e2e/workflow.spec.ts` with a scripted model. Real models pending. |
| 7 Mastering | verified, without listening | `test_mastering_*.py`, `e2e/mastering.spec.ts` |
| 8 Versions, A/B, feedback, sound profile | verified | `test_versions.py`, `test_feedback.py`, `e2e/versions.spec.ts`, `src/audio/playback.test.ts` |
| UI-R Dashboard, studio, Agent Only | verified | Browser tests; screenshots reviewed in dark and light |
| Import 1 to 3 | verified with generated projects | `test_imports.py`, `e2e/imports.spec.ts`. Real projects from each DAW pending. |
| 9 Tests and evaluation | verified | [testing.md](testing.md), `test_audio_evaluation.py` |
| 10 Release preparation | partial | Setup, CI, docs, and license inventory done. License stays noncommercial (owner, 2026-12-23); only source is shared because of the Pedalboard conflict. The listed hardware checks are open. |

## Test results

Commit `2974335`, Linux, 2026-12-22:

| Command | Result |
| --- | --- |
| `pytest` (Python 3.12, locked versions) | 523 passed, 2 skipped (live Ollama and live Codex) |
| `pytest` (Python 3.13, locked versions, at `6bcde17`) | 522 passed, 2 skipped |
| `ruff check`, `ruff format --check`, `mypy app` | Clean |
| `npm run lint`, `format:check`, `typecheck`, `build` | Clean; one chunk is over 500 kB |
| `npm test` | 61 passed |
| `npm run e2e -- --trace off` | 13 passed; see below |
| `python3 scripts/dev.py --check --demo` in a new clone | Passed in 46 s |
| Data folders from `9cd5813` and `a7f2f1d`: migrate, read, edit, restore | Passed, originals unchanged |

In one full browser run the separator test failed, because it measured a panel during its
resize animation. The test now waits for the panel to rest, and passed 8 of 8 repeats under load.

After review of the pull request, two import bugs were fixed: a failed addition could lose a
file it replaced, and a group's equalizer was dropped. Three new tests failed before the fix;
`test_imports.py` now has 35 passing tests. CI runs the full suite on that commit.

Real: DSP, files, database, HTTP, browser, and recorded browser output. Simulated: every AI
model. Not run here: Docker images (no daemon; CI builds the production images), macOS.

## Main changes

- `backend/app/services/{history,versions,feedback,preferences,imports}.py`, `app/importers/`,
  `app/evaluation.py`, migration `cb6f2fc959b0`
- `frontend/src/audio/`, `src/components/versions/`, `src/components/projects/`, `e2e/`
- `scripts/dev.py`, `scripts/licenses.py`, `backend/requirements*.lock`, CI, Docker, nginx, docs

## Outstanding

- [x] Owner: license stays PolyForm Noncommercial, no commercial use (2026-12-23)
- [x] Owner: share source only for now because of the Pedalboard conflict (2026-12-23), see
      [dependency-licenses.md](dependency-licenses.md)
- [ ] Owner: hardware, real provider, real project, and listening checks in
      [release-checklist.md](release-checklist.md), section 2
- [ ] Owner: review and merge the pull request

**Next step:** review the pull request, then run section 2 of the release checklist on the Mac.
