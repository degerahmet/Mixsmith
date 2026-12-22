# Audio engineering agent: architecture

Mixsmith has one conversational agent. It reads the project, picks the skills and tools a
message needs, talks to one model (local or cloud), changes the mix through checked tools,
measures the result, and asks you to listen and decide.

```
message ─▶ intent rules ─▶ skills + tools ─▶ context ─▶ provider ⇄ toolbox ─▶ before/after
            (no model)      (6 SKILL.md)     (budgeted)  Ollama     (guarded)   renders and
                                                         or Codex               measurements
                                                                                    │
                  you: keep or undo ◀── preview card ◀── checks (at most a few corrections)
```

| Part | Where | Job |
| --- | --- | --- |
| Runtime | `app/agents/runtime.py` | One run per message: states, limits, cancel, retries, previews, keep and undo |
| Intents | `app/agents/intents.py` | Rules that read what is asked, which tracks, and whether changes or exports are allowed |
| Skills | `backend/skills/*/SKILL.md`, `app/agents/skills.py` | Audio engineering guidance, loaded only when relevant |
| Tool selection | `app/agents/tool_selection.py` | At most 16 tools per message |
| Toolbox | `app/agents/toolbox.py` | Guards every call, for both providers |
| Context manager | `app/agents/context_manager.py` | Fits project state, skills, summary, and history into the model's window |
| Providers | `app/agents/ollama.py`, `app/agents/codex.py` | Talk to the model, behind `AgentProvider` |
| Events | `app/agents/run_events.py` | Numbered events, streamed over SSE and stored |
| Conversations | `app/services/conversations.py` | Messages, runs, and preferences in SQLite |
| UI | `frontend/src/hooks/assistantRuns.ts`, `components/assistant/` | One live state shared by the studio panel and Agent Only |

Details: [runtime](agent-runtime.md), [skills](agent-skills.md), [tools](agent-tools.md),
[context](context-management.md), [streaming](agent-streaming.md),
[local models](local-models.md), [troubleshooting](agent-troubleshooting.md), and
[providers](assistants.md).

## Decisions

**One agent with skills, not several agents.** Skills are text added to one prompt. Several
agents would mean several model calls, and on an 8 GB machine each one costs seconds.

**Two paths, one set of audio services.**

| | Conversation (this document) | Plan then execute ([agents.md](agents.md)) |
| --- | --- | --- |
| Used by | The assistant in the studio | API clients: `/agent/executions` |
| The model | Calls guarded tools, sees each result, and reacts | Returns one JSON plan |
| Your approval | After: hear before and after, then keep or undo | Before (review mode), and undo after |

A conversation needs to measure, look, and then decide, which a plan written in advance
cannot do. The price is that a change is applied before you approve it. That is safe here
because originals are never written, each value is checked, the previous mixer settings are
saved first, and undo restores them.

**The model never touches the session directly.** It asks; `Toolbox` checks; the tool
registry runs the same services as the REST API. Both providers use the same rules.

**Rules decide permissions, not the model.** Whether a message may change or export
anything is read from its words. A question gets no tools that change something.

**Audio math stays in the audio engine.** Models see measurements and never compute them.
Nothing in the prompts or the UI claims that a model heard the music.

**State lives in the backend.** A run continues when the browser reloads, the panel is
closed, or you switch to Agent Only. The UI only follows it.

## Privacy

- Ollama runs on this machine, and only local addresses are accepted.
- Codex is a cloud service. It runs only after you allow it in Settings, and there is no
  automatic change from Ollama to Codex.
- No tool returns audio. What Codex receives: your messages, track names, settings, and
  measurements of the current project.
- Track names, file names, and other imported text are marked as labels in the prompt. The
  real protection is in the toolbox: text cannot add tools, reach another project, or
  raise a limit.
- Stored events have secrets removed and long values shortened.

## Room for later work

- **Mastering (Prompt 7):** add tools to the registry and list them in the
  `mastering-engineer` skill.
- **Versions and A/B (Prompt 8):** a preview already carries both revisions and both
  render ids.
- **DAW import, references, preferences:** new facts belong in `project_state` in the
  context manager.
