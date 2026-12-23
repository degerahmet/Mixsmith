# Streaming

Sending a message answers at once with a run. The browser follows the run over server-sent
events:

```
GET /api/projects/{id}/assistant/conversations/{cid}/runs/{rid}/events
```

```
id: 7
event: tool.started
data: {"run_id": "...", "seq": 7, "type": "tool.started", "data": {...}, "created_at": "..."}
```

`seq` grows within a run and never repeats. To continue after a lost connection, send
`Last-Event-ID: 7` or `?after=7`. The stream closes after the last event.

| Event | Data |
| --- | --- |
| `run.started` | provider, model, `inference` (local or cloud) |
| `state.changed` | `state` |
| `skill.selected` | intents, skills, track ids |
| `context.ready` | tokens, budget, tools, what was reduced |
| `message.delta`, `message.completed` | text; the completed message replaces its deltas |
| `tool.started`, `tool.completed`, `tool.failed` | call id, name, arguments or summary, error code |
| `render.started`, `render.progress`, `render.completed` | render id, `side` (before or after), elapsed seconds |
| `evaluation.completed`, `preview.ready` | checks, the preview |
| `usage.updated` | tokens of the run so far (Ollama, after each model answer) |
| `preference.proposed`, `notice` | text |
| `run.completed`, `run.cancelled`, `run.failed` | final state, number of changes, token usage, error. Always last |

Render progress is elapsed time, because the audio engine reports no percentage.

Text deltas and render progress are kept in memory only; everything else is stored in
`agent_run_events`. After a restart the full text is still there in `message.completed`.

## In the frontend

`src/api/runStream.ts` reads the stream, reconnects with growing pauses, and drops repeated
events. `src/hooks/assistantRuns.ts` keeps the live state outside React, so the studio panel
and Agent Only show the same run, and closing a panel does not end it. After a reload, the
conversation's `active_run_id` is followed again.
