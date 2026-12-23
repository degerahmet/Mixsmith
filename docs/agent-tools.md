# Agent tools

Tools are defined once, in `backend/app/tools/studio.py` and `mastering.py`
([mastering tools](mastering-tools.md)), with Pydantic input and output
models. The Ollama loop, the MCP server for Codex, and the plan executor all use this
registry. The full list is in [mcp/README.md](mcp/README.md#tools).

## Which tools a message gets

The tools of the chosen skills, at most 16, minus:

- tools that change the mix, if the message does not ask for a change;
- `export_audio`, unless an export is asked for;
- effects and routing few messages need (de-esser, gate, delay, chorus, stereo width,
  multiband, sidechain, buses, sends, song structure, section levels), unless the words point at them (`HINTED` in `tool_selection.py`) or, for a
  follow-up such as "do it", the exchange before it;
- tools that cannot help now (masking with one track, removing effects when there are none, changing
  a bus when there is none).

In a small context only the core tools stay, plus at most two that the message named.

The model sees compact schemas. Ids and revisions are filled in for it.

## The toolbox

`Toolbox` checks every call:

| Rule | Reason |
| --- | --- |
| Only this message's tools and this project | A model cannot reach anything else |
| Limited number of calls | No endless loops |
| A failing call is not repeated unchanged more than three times, a measurement not repeated without a change, the same effect not added twice | Small models repeat themselves |
| Values inside `SAFE_RANGES`, and at most 12 dB of track or bus fader change at once | No extreme settings |
| The revision must be current | Your own edits are not overwritten |
| Heavy work waits for a slot | Playback stays smooth on small machines |

Problems come back to the model as `{"ok": false, "error": {"code", "message"}}`, so it can
correct itself.

For Codex, the MCP server starts with the same rules:

```bash
python -m app.mcp --project <id> --tools get_session,analyze_track --max-calls 12 --session 1
```

## Add a tool

1. Put the logic in `app/services/` or `app/audio/`, and the models in `app/tools/models.py`.
2. Register a `ToolSpec` in `app/tools/studio.py`. Set `read_only` correctly: tools that are
   not read-only are offered only when a change is asked for.
3. If it changes a session, take `expected_revision` and go through a service that bumps it.
4. Add limits to `SAFE_RANGES`, and to `HEAVY_TOOLS` if it processes audio
   (`app/agents/policies.py`).
5. List it in the skills that need it.
6. Give it a readable title in `describeTool` (`frontend/src/components/assistant/format.ts`).

Tools must never return audio data, accept file paths outside the project, or run commands.
