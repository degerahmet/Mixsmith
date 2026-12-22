# Agent runtime

`ConversationRuntime` (`backend/app/agents/runtime.py`) runs one message at a time per
project, in a worker thread.

## Lifecycle

| State | What happens |
| --- | --- |
| `preparing_context` | Intent rules, skills, tools, and context |
| `planning` | The model is working |
| `analyzing` | A tool that reads or measures is running |
| `executing_tool` | A tool that changes something is running |
| `rendering` | The same stretch of the mix is rendered before and after |
| `evaluating` | Both renders are compared with technical checks |
| `awaiting_review` | Finished with changes: listen, then keep or undo |
| `completed`, `cancelled`, `failed` | Finished |

1. The message and its run are saved. The same `client_id` never starts two runs.
2. "Undo that" and requests that could mean several tracks are answered without a model.
3. If the message may change the mix, the mixer settings are saved.
4. The model works with the tools it was given.
5. If something changed, Mixsmith renders and measures before and after.
6. If a technical check fails (for example the true peak is over the project's ceiling),
   the model gets the finding and may correct it, `max_refinements` times at most. The same
   finding twice ends the attempt.
7. You keep or undo. Passing the checks says nothing about whether it sounds better.

## Limits

| Limit | Default | Where |
| --- | --- | --- |
| Tool rounds per message (Ollama) | 6 | Settings, `max_tool_rounds` |
| Tool calls per message | 12 | Settings, `max_tool_calls` |
| Corrections | 2 (3 on `performance`) | Hardware profile, `MAX_AGENT_REFINEMENTS` |
| Attempts after a temporary provider error | 2 more | `MAX_RETRIES`, only while nothing was said or done |

There is also a time limit for the whole run. Cancelling stops the model, a waiting slot,
and a running render.

## Errors and recovery

- A failed run keeps the changes that were made, says so, and can be undone.
- "Try again" repeats the message. After a partial change the UI offers "Continue", and the
  model is told what the stopped run already did.
- Runs that were active when the backend stopped are marked failed at the next start.
- If the preview cannot be rendered, the changes stay, with the reason shown.

## Undo is safe

Undo restores the saved mixer settings only if the run's own changes are the last ones. If
you edited the session in between, undo is refused (409), so your work is never overwritten.
During a run the same protection works through the session revision: a tool call based on an
old revision returns a conflict.

## API

Base: `/api/projects/{id}/assistant/conversations`

| Method and path | Purpose |
| --- | --- |
| `GET`, `POST /` | List, or start a conversation |
| `GET`, `PATCH`, `DELETE /{cid}` | Read, rename, delete |
| `GET /{cid}/tools` | Tool calls of the conversation |
| `POST /{cid}/messages` | Send `{content, client_id?, session_id?, selected_track_ids?}`; answers 202 with the run |
| `POST /{cid}/cancel`, `POST /{cid}/runs/{rid}/cancel` | Stop |
| `GET /{cid}/runs/{rid}` | State, changes, and preview |
| `GET /{cid}/runs/{rid}/events` | [Live events](agent-streaming.md) |
| `POST /{cid}/runs/{rid}/accept`, `/reject` | Keep or undo |

`GET /api/assistant/skills` lists the skills.
`/api/projects/{id}/assistant/preferences` lists preferences; `/{pid}/confirm` and `DELETE`
answer a proposed one.

## Tests

```bash
cd backend && pytest tests/test_agent_context.py tests/test_agent_runtime.py
cd frontend && npm test
```

Providers are scripted, so no model, login, or network is needed. Optional real runs:

```bash
MIXSMITH_LIVE_OLLAMA=qwen3:4b pytest tests/test_assistant_ollama.py -k live
MIXSMITH_LIVE_CODEX=1 pytest tests/test_assistant_codex.py -k live   # uses your quota
```
