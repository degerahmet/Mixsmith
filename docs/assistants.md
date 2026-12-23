# AI assistants

Mixsmith has two interchangeable assistant providers behind one interface
(`backend/app/agents/base.py`, `AgentProvider`):

| | OpenAI Codex CLI | Ollama |
| --- | --- | --- |
| Where the model runs | **OpenAI's cloud** | **This machine** |
| What leaves the machine | Your messages, the replies, and tool results (track names, mixer and effect settings, loudness and spectrum measurements) | Nothing |
| Raw audio sent anywhere | Never | Never |
| Login | Codex's own login (`codex login`, ChatGPT or API key). Mixsmith never reads or stores it, and needs no OpenAI API key. | None |
| Before first use | You allow cloud inference in Settings | Pull a model (`ollama pull llama3.1:8b`) |
| Tools | Mixsmith's MCP server (`python -m app.mcp --project <id>`) | The same tool registry, called directly (`app.tools.studio.REGISTRY`) |
| Tool loop | Run by Codex | Run by Mixsmith, bounded |
| Continuation | Resumes the Codex thread (`codex exec resume <thread id>`) | Replays the conversation, trimmed to the context limit |
| Streaming | Codex JSONL events, one item at a time (Codex 0.162 sends each finished message whole) | Token by token |
| Cancellation | Kills the Codex process group (Codex and the MCP server it started) | Shuts the HTTP connection down |

This document is about the providers. How the assistant works is described in
[agent-architecture.md](agent-architecture.md). The **plan-then-execute orchestrator**
([agents.md](agents.md)) uses the same two providers differently: they only return JSON
plans, which Mixsmith validates and executes itself.

Each project chooses its provider in **Project settings** (`settings.ai_provider`, and
`settings.ollama_model` for Ollama). How to reach each provider and the limits that apply
to every project are in **Settings → AI assistants**, stored in `DATA_DIR/assistant.json`.

## Keeping audio local

No studio tool returns audio data: they return measurements, settings, and file names
inside the workspace. On top of that:

- **Codex** runs in a scratch folder (`DATA_DIR/assistant/codex/<conversation>`) that holds
  only a copy of Mixsmith's skills, never in a project workspace, with:
  - `--sandbox read-only` and `-c sandbox_mode="read-only"` (resume has no `--sandbox` flag), and `approval_policy="never"`, so sandbox denials are not escalated;
  - `--ignore-user-config`, so your own Codex MCP servers, plugins, and model settings do not join the run;
  - its shell, unified exec, web search, browser, computer use, image, plugin, app, memory, hook, and multi-agent features switched off (`--disable <feature>` for each feature this CLI lists);
  - the Mixsmith MCP server scoped to the one project in the conversation, and to the tools and number of calls allowed for the message.

  Mixsmith never passes `--dangerously-bypass-approvals-and-sandbox` or
  `danger-full-access`; `build_command` refuses to produce either.
- **Ollama** URLs must be a loopback host (`localhost`, `127.0.0.0/8`, `::1`) or
  `host.docker.internal` (the host, seen from the backend container). Anything else is
  rejected, so a remote Ollama cannot be configured by mistake.

## Codex CLI

### Supported versions

| Version | Status |
| --- | --- |
| **codex-cli 0.162.1** | Tested. Help output, feature list, and real error events are recorded in `backend/tests/fixtures/codex/`. |
| 0.162.0 and later | Allowed if the capability check passes. Settings shows "not tested" for versions other than the ones above. |
| Older than 0.162.0, or missing a required flag | Refused (`unsupported_version`). Run `codex update`. |

Mixsmith reads what the installed CLI supports rather than trusting the version number:

| Check | Command | Needed for |
| --- | --- | --- |
| Version | `codex --version` | Display, minimum version |
| `exec` flags | `codex exec --help` | Required: `--json`, `--sandbox`, `--config`, `--skip-git-repo-check`. Used when present: `--ignore-user-config`, `--disable`, `--model` |
| Resume | `codex exec resume --help` | Required for continuation: `--json`, `--config` |
| Features | `codex features list` | Which features can be switched off (removed ones are skipped) |
| Models | `codex debug --help`, `codex debug models` | Model list (models with `visibility: "list"`) |
| Login | `codex login status` | "Logged in using ChatGPT" or "...API key"; any failure means not logged in |

Results are cached per executable (path, size, modification time), and availability for
30 seconds. "Check again" in Settings refreshes it.

### The command

A first turn runs:

```text
codex exec --json --skip-git-repo-check --ignore-user-config --sandbox read-only \
  -c sandbox_mode="read-only" -c approval_policy="never" -c web_search="disabled" \
  -c mcp_servers.mixsmith.command="<backend python>" \
  -c mcp_servers.mixsmith.args=["-m", "app.mcp", "--project", "<project id>",
     "--tools", "<this message's tools>", "--max-calls", "12", "--session", "<session id>"] \
  -c mcp_servers.mixsmith.cwd="<backend dir>" \
  -c mcp_servers.mixsmith.env={DATA_DIR = "...", DATABASE_URL = "sqlite:///..."} \
  -c mcp_servers.mixsmith.startup_timeout_sec=30 -c mcp_servers.mixsmith.tool_timeout_sec=660 \
  --disable shell_tool --disable unified_exec ... [--model <model>] -
```

The prompt (instructions, context, and the user's message) goes on stdin. Later turns run
`codex exec resume [same options] <thread id> -` with fresh project context and the new
message. A
non-SQLite `DATABASE_URL` is not put on the command line; the MCP server reads it from
`.env` itself.

### Events

`codex exec --json` prints one JSON object per line. Mixsmith maps them like this:

| Codex event | Mixsmith event |
| --- | --- |
| `thread.started` `{thread_id}` | `session_started` (the thread id is saved for resume) |
| `item.started` / `item.completed` with `item.type = "mcp_tool_call"` | `tool_call_started` / `tool_call_finished` |
| `item.updated` / `item.completed` with `item.type = "agent_message"` | `text_delta`, then `message` |
| `item.completed` with `item.type = "error"` | `notice` (warning) |
| `item.*` with `item.type = "command_execution"` | `tool_call_*` named `shell` (should not happen: the shell is off) |
| `error`, `turn.failed` | `error` (one per turn), then `done: failed` |
| `turn.completed` `{usage}` | `done: completed` with token usage |

Error messages are classified: usage limits become `rate_limited` (retryable), an
unavailable model `model_not_found`, a missing login `not_authenticated`, anything else
`provider_error`.

**Verified live:** `thread.started`, `turn.started`, `error`, `turn.failed`, and
`item.completed` (`error` items), with codex-cli 0.162.1 on 2026-12-22. A full successful
turn could not be recorded that day because the test account had reached its usage limit,
so `mcp_tool_call` and `agent_message` handling follows Codex's documented JSONL schema
and is covered by the fake-CLI tests. Run `MIXSMITH_LIVE_CODEX=1 pytest
tests/test_assistant_codex.py -k live` to check a real turn (it uses your quota).

The MCP connection itself is verified without a model:
`test_codex_mcp_config_starts_the_scoped_server` launches the server from exactly the
`mcp_servers.mixsmith.*` values Mixsmith passes Codex, lists its tools over stdio, and
checks that only the conversation's project is visible.

## Ollama

### Supported versions

| Ollama | What works |
| --- | --- |
| 0.8.0 and later | Everything, with tool rounds streamed |
| 0.3.0 to 0.7.x | Tool calling, with tool rounds not streamed (`stream: false`) |
| Older than 0.3.0 | Chat only: models see a read-only snapshot of the session |

Endpoints used: `GET /api/version`, `GET /api/tags`, `POST /api/show` (capabilities and
context length), `POST /api/chat`.

### Models

Settings lists installed models with Llama models first, and shows for each whether it
supports tool calling (from `/api/show` `capabilities`) and its context length. A project
picks its model in Project settings; Settings holds a default.

Models that call tools well: `llama3.1`, `llama3.2`, `llama3.3`, `qwen2.5`. Older ones
such as `llama2` have no tool support and get snapshot mode.

### The tool loop

Per user message:

1. Up to `max_tool_rounds` (default 6) chat calls with the tools offered.
2. Up to `max_tool_calls` (default 12) tool calls in total.
3. Each call is checked before it runs: the tool must exist, the arguments must be a JSON
   object (a JSON string is parsed) of at most 20,000 characters, and the registry then
   validates them against the tool's Pydantic model. Tools only reach the conversation's
   project (`ProjectScope.only`).
4. Errors go back to the model as tool results, so it can correct itself. The third
   identical call is refused, and three refused calls in a row end the turn with
   `tool_loop_limit`.
5. When a limit is reached, Mixsmith asks once more without tools for a final answer,
   and adds a notice.

**Models that write tool calls as text** (a whole message that is a JSON object like
`{"name": ..., "arguments": ...}`, optionally in a code fence, naming a real tool) have
it parsed and validated the same way. Such text is held back while it streams, so it is
not shown as the answer.

**Models without tool support** (from `/api/show`, or a "does not support tools" error)
get a read-only JSON snapshot of the project and its sessions in the system prompt, and a
notice tells the user the assistant can suggest moves but not make them. Setting tool
calling to "Off" does the same for any model.

### Context limit

`context_tokens` (default 8192) is sent as `num_ctx`, capped to the model's own context
length. What goes into it is decided by the [context manager](context-management.md). During
the tool loop, older tool results are shortened first.

## Token usage

The assistant shows the tokens of each reply and of the open conversation. Every number comes
from the provider; Mixsmith never estimates one, and shows nothing when none was reported.

| Provider | Source | When |
| --- | --- | --- |
| Ollama | `prompt_eval_count` and `eval_count`, added up over the tool rounds of a reply | After each round |
| Codex | `usage` of `turn.completed` (input includes cached input) | When the reply is done |

- Codex 0.162.1 reports the total of the **whole thread**, because `exec resume` starts from
  the saved count. `AgentConversation.session_usage` keeps the last total, and a reply gets
  the difference. If the earlier total is unknown, that reply shows no count.
- Codex reports nothing for a stopped or failed turn. Those tokens are part of the next
  reply's difference, so the conversation total still includes them.
- Input is counted for every model call, so it grows faster than the conversation does.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /api/assistant?refresh=` | Providers with info (local or cloud, data notice) and availability, plus the configuration |
| `GET /api/assistant/providers/{codex,ollama}/models` | Models to choose from |
| `GET/PATCH /api/assistant/config` | Read or partially update `assistant.json` (null or "" clears `executable` and `model`) |

Conversations, runs, and undo: [agent-runtime.md](agent-runtime.md#api). Live events:
[agent-streaming.md](agent-streaming.md).

Problems found before a run starts are normal errors with `detail` and a `code`:
`not_installed`/`unavailable` (503), `not_authenticated`/`consent_required`/
`unsupported_version` (409), `invalid_request` (400), and 409 while a run is active in the
project. Later problems end the run with `run.failed`.

Conversations are saved in SQLite. Older ones from `session/assistant/<id>.json` are
imported once and the files moved to `session/assistant/imported/`.

## Tests

```bash
cd backend
pytest tests/test_assistant_codex.py tests/test_assistant_ollama.py
```

- Codex tests run a fake `codex` (`tests/fixtures/codex/fake_codex.py`) that replays the
  recorded 0.162.1 help and feature output, records each argv, stdin, and working folder,
  and plays scripted event streams (success with a tool call, the real usage-limit
  events, a crash, a hang that is cancelled or times out).
- Ollama tests run a scripted HTTP server on 127.0.0.1 and call the real tool registry
  against a real test project.
- `MIXSMITH_LIVE_CODEX=1` adds one turn against the real, logged-in Codex CLI, and
  `MIXSMITH_LIVE_OLLAMA=<installed model>` one against the real Ollama.
