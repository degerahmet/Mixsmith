# Mastering tools

The assistant (Codex or Ollama) and MCP clients use these tools. They are thin wrappers over
`app/services/masters.py`, registered in `backend/app/tools/mastering.py`. There is no separate
mastering agent: the usual one loads the `mastering-engineer` and `audio-quality-control`
skills.

| Tool | Does |
| --- | --- |
| `analyze_premaster` | Measures a mix, render, or track before mastering |
| `analyze_master_reference`, `compare_master_reference` | Measures a reference; compares it with the source |
| `list_mastering_profiles` | Built-in and saved profiles |
| `create_mastering_session` | Freezes a source and prepares a chain |
| `get_mastering_session`, `get_mastering_chain` | Current state and settings |
| `generate_mastering_chain` | New chain from a profile, controls, or reference |
| `update_mastering_effect`, `bypass_mastering_effect`, `remove_mastering_effect`, `reorder_mastering_effects` | Edit the chain |
| `set_mastering_targets` | Loudness, ceiling, and limits |
| `render_master_preview` | Renders a candidate, full length or one region |
| `evaluate_master`, `compare_master_versions` | Checks and differences |
| `finalize_master` | Marks the version the user chose |
| `export_master` | Writes a delivery file |
| `get_mastering_job`, `cancel_mastering_job` | Follow or stop a job |

## Rules

- The same [limits](agent-tools.md) apply as for mixing tools: one project, tools chosen per
  message, a call limit, safe ranges, and the current revision.
- A render already corrects its own loudness. Its passes happen inside the engine and are not
  model calls, so the model does not need to render repeatedly to approach a target.
- Creating a session, rendering, and exporting run as jobs. The assistant follows its job, and
  stopping the message cancels it.
- Results are short numbers and sentences. Audio and file contents are never returned.
- Tools that change mastering settings are offered only when the message asks for a change. A
  question such as "what would you change?" gets reading tools only.
- Export is offered only when the message asks for it.
- Passing checks is not a judgment of the sound. The assistant reports measurements and asks
  you to listen.

Edits through the assistant are ordinary settings changes: they appear in the Chain tab and
can be undone there. They do not appear in the before/after card, which covers mix changes.
