# Context management

`context_manager.build` decides what a model sees for one message. Current settings always
come from the database, never from the conversation.

## What is sent, in order

1. Core instructions
2. Preferences you confirmed
3. Project state as compact JSON: session, revision, tracks, faders, effect chains, master
   bus, selected tracks, and measurements that already exist
4. Your decisions about earlier previews
5. The chosen skills
6. Tool definitions
7. A summary of older messages
8. Recent messages and the new one

A measurement of the mix is included only if it belongs to the current revision.

## Budget

| Provider | Window | Prompt |
| --- | --- | --- |
| Ollama | `context_tokens` in Settings (default 8192), limited to what the model supports | Half; the rest is for tool results and the reply |
| Ollama under critical memory pressure | 4096 | Half |
| Codex | 48,000 | Half |

Token counts are estimates. If the parts do not fit, detail is removed in fixed steps:

1. shorter skills;
2. less detail on tracks the message is not about;
3. only the core tools.

Older messages move into the summary. The new message, your constraints ("keep the reverb"),
and the ids needed to act are never cut. If those alone do not fit, the run fails with
`context_overflow` and tells you what to do. `context.ready` events report the size used and
what was reduced.

## Memory

- **Conversation:** all messages are stored. The summary is made by rules, not by a model
  call: requests, constraints, and completed changes.
- **Preferences:** when a message states a lasting taste ("I always prefer warm vocals"),
  Mixsmith asks whether to remember it, for this project or for all. Nothing is remembered
  without a yes. The current message always wins over a preference.
- **Selected tracks:** `@name` or a channel in Agent Only adds the track's id to the message.
