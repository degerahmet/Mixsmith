# Local models

Mixsmith uses models that you installed in [Ollama](https://ollama.com). It never downloads
one by itself.

```bash
ollama pull qwen3:4b
```

Then choose Ollama and the model in the assistant, or a default in Settings.

## What to expect

A small model follows short, concrete requests ("lower the bass by 2 dB", "why does the
vocal sound quiet?") better than broad ones ("make it professional"). It can pick a wrong
tool or stop early. The rules around it limit the damage, but they do not make it a better
engineer: always listen before you keep a change.

Models without tool calling can explain and suggest, but not change the mix. The assistant
says so.

**Not yet verified:** the test suite uses a scripted Ollama server. No real model has been
measured on an 8 GB Mac for this version. The optional test is in
[agent-runtime.md](agent-runtime.md#tests).

## Hardware profiles

Set `AGENT_HARDWARE_PROFILE`, or the profile in `PATCH /api/agent/config`.

| Profile | Memory | Model requests | Audio jobs | Model and audio work together |
| --- | --- | --- | --- | --- |
| `low_memory` (default) | 8 GB | 1 | 1 | No |
| `balanced` | 16 GB | 1 | 2 | Yes |
| `performance` | 32 GB | 2 | 4 | Yes |

On `low_memory` and `balanced`:

- if memory is tight, the model is unloaded before a render, and loads again when needed;
- if memory is critical, the context shrinks to 4096 tokens;
- while memory stays critical, heavy work waits.

Only one model is used per conversation. `OLLAMA_KEEP_ALIVE` (default `5m`) sets how long
Ollama keeps it loaded.

## Saving memory

1. Use a quantized model of about 4B parameters.
2. Lower `context_tokens` to 4096 in Settings. Long projects get less detail.
3. Close other large apps.

Nothing changes to a cloud provider when local inference fails. You get the error and decide.
