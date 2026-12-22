# Troubleshooting the assistant

| What you see | Reason | What to do |
| --- | --- | --- |
| Ollama is "not ready" | Ollama is not running, or its address is wrong | Start Ollama and check the address in Settings |
| "model not found" | The model is not installed | `ollama pull <model>` |
| The assistant only suggests, and changes nothing | The model has no tool calling, tool calling is off, or the message was a question | Choose a model with tools, or ask for the change directly |
| "Codex needs your OK in Settings" | Cloud use is not allowed | Allow it in Settings, or use Ollama |
| Codex is not logged in | Codex has its own login | `codex login` in a terminal |
| Rate limited | The limit of your Codex account | Wait, or start a conversation with Ollama |
| "The assistant is already working" | One run per project | Wait, or stop it |
| "This message does not fit the model's context" | The message and the needed project state are too large | Shorten it, select fewer tracks, or raise `context_tokens` |
| Out of memory | The model is too large for the free memory | Use a smaller model or context, see [local-models.md](local-models.md) |
| It waits a long time before rendering | Memory is critical, or another audio job is running | Close other apps, or wait |
| "Undo changes" is disabled | The session was edited after the run | Change the values back in the mixer |
| It asks which track you mean | Several tracks fit the name | Use `@` and pick one |
| The reply was interrupted | The backend restarted during the run | Check the changes in the card, then "Try again" or "Continue" |

## Look closer

- Open a tool card in the conversation to see its arguments and result.
- `GET .../conversations/{cid}/tools` lists every call; `.../runs/{rid}/events` replays a run.
- `GET /api/agent/resources` shows memory pressure and waiting work.
- `GET /api/assistant?refresh=true` checks the providers again.

Before you share a log or a database, remember that it holds your messages and track names.
