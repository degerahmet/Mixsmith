# Mixsmith MCP server

Mixsmith exposes its audio engine to external AI agents (Codex CLI, or any MCP client) over
a **local stdio** transport. The agent starts the server as a child process. Nothing listens
on a port, and nothing leaves your machine.

The tools come from one shared registry (`backend/app/tools/studio.py`). The Ollama assistant
uses the same registry, and every tool calls the same `app/services` and `app/audio` code
as the REST API. There is no separate DSP.

## Run it

```bash
cd backend
.venv/bin/pip install -e .            # installs the mixsmith-mcp command
.venv/bin/alembic upgrade head
.venv/bin/mixsmith-mcp --project <project-id>          # or: python -m app.mcp --project <id>
```

| Option | Meaning |
| --- | --- |
| `--project ID` | A project the agent may use. Repeat it for several projects. |
| `MIXSMITH_MCP_PROJECTS=id1,id2` | The same, set in the environment. |
| `--all-projects` (or `MIXSMITH_MCP_PROJECTS=*`) | Every project in `DATA_DIR`. |
| `--read-only` | Only tools that change nothing. |
| `--tools a,b` | Only these tools, with the assistant's [rules](../agent-tools.md#the-toolbox). Needs exactly one `--project`. |
| `--max-calls N`, `--session ID` | With `--tools`: a limit on calls, and the default session. |
| `DATA_DIR` | The studio's data folder. Set it explicitly: an MCP client may start the server from any folder. |

With no project named, the server refuses to start.

Config examples: [codex-config.toml](codex-config.toml) (Codex CLI, `~/.codex/config.toml`)
and [mcp.json](mcp.json) (clients that use the `mcpServers` JSON format).

## Tools

| Tool | Changes data? | What it does |
| --- | --- | --- |
| `list_projects` | no | Authorized projects, their settings, and their sessions with revisions |
| `get_session` | no | Revision, master bus, tracks with chains, reference files, recent renders |
| `list_tracks` | no | Tracks in mixer order and the session revision |
| `analyze_track` | no | Loudness, peaks, dynamics, spectrum, clipping, stereo, and silence of the original or processed track |
| `analyze_mix` | no | Renders the mix in memory and analyzes it |
| `analyze_structure` | no | Estimates tempo, key, and song sections, and returns the user's own sections if there are any |
| `analyze_reference` | no | Analyzes a file in `references/` |
| `detect_frequency_masking` | no | Bands where tracks compete |
| `set_track_gain` / `_pan` / `_mute` / `_solo` | settings | Mixer settings |
| `apply_eq` / `apply_compression` / `apply_limiter` / `apply_reverb` / `apply_deesser` / `apply_gate` / `apply_delay` / `apply_chorus` / `apply_multiband` / `apply_stereo_width` | settings | Adds an effect to a track chain (`track_id`), a master bus (`session_id`), or a bus (`session_id` and `bus_id`) |
| `apply_sidechain` | settings | Turns `track_id` down while `source_track_id` plays |
| `set_section_level` | settings | Level automation: makes tracks louder or softer in one section, or between two times |
| `create_bus` / `update_bus` / `remove_bus` | settings | Buses: groups that tracks go through, or shared effects they send to |
| `set_track_output` / `set_track_send` | settings | Routes a track through a bus, or sends a copy to one |
| `update_effect` / `remove_effect` | settings | Edits or removes the effect at an index |
| `render_preview` | new file | Short render to `previews/`, with analysis and mastering metrics |
| `get_render` | no | Render status, and optionally waits for it |
| `compare_audio_versions` | no | Compares renders, tracks, references, or the live mix (b minus a, loudness-matched spectrum) |
| `get_mastering_metrics` | no | Checks against the project's `target_lufs` and `true_peak_ceiling_db` |
| `export_audio` | new file | Full render to `exports/`. Needs `expected_revision`. |

The mastering tools are listed in [mastering-tools.md](../mastering-tools.md).

Results are structured JSON that matches each tool's output schema. Errors look like
`[code] message`, with codes `invalid_arguments`, `not_found`, `forbidden`, `conflict`,
`audio_error`, and `unknown_tool`.

## Revisions

Each session has a `revision`. Every change to the session's tracks, chains, or master bus
increments it, whether the change comes from the studio UI, the REST API, or MCP. Every tool
that changes data requires `expected_revision` and returns the new revision. If the session
changed in between (for example, you moved a fader in the studio), the call fails with
`conflict` and `current_revision`. Nothing is changed, so the agent re-reads and decides again.
The check and the increment are a single conditional `UPDATE`, so only one writer can succeed
from a given revision, even across processes.

## Safety

- **Scope:** every tool checks the project against the authorized list. Sessions, tracks, and
  renders are looked up through their project, so ids from other projects return `not_found`.
- **No paths:** no tool accepts a file system path. Reference files are bare names, resolved
  inside `references/`. `..`, folders, hidden files, and symlinks that point outside are
  refused. Output files get server-chosen names inside `previews/` or `exports/`.
- **Nothing destructive:** no tool deletes projects, tracks, renders, or files, and none
  overwrites one. Originals are never written. Removing an effect removes only a setting.
- **No commands:** no tool runs a shell or takes a command. All inputs are validated against
  the same Pydantic models and ranges the engine uses, and unknown fields are rejected.

## Using the registry from Python (Ollama)

```python
from app.db.session import SessionLocal
from app.tools import ProjectScope, ToolContext
from app.tools.studio import REGISTRY

ctx = ToolContext(session_factory=SessionLocal, scope=ProjectScope.only(project_id))
tools = REGISTRY.ollama_tools()                 # pass as "tools" to Ollama /api/chat
reply = REGISTRY.call("get_session", {"project_id": project_id, "session_id": 1}, ctx)
# {"ok": true, "result": {...}} or {"ok": false, "error": {"code": ..., "message": ...}}
```
