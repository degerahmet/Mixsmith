# Skills

A skill is a Markdown file with audio engineering guidance: when it applies, which tools it
needs, a workflow, and safe ranges. Skills contain no code.

| Skill | For |
| --- | --- |
| `audio-analysis` | Measuring and explaining numbers |
| `mixing-engineer` | Balance, EQ, compression, space |
| `vocal-processing` | Vocals |
| `mastering-engineer` | Mastering sessions: profiles, chain, loudness, and references |
| `reference-analysis` | Comparing with a reference track |
| `audio-quality-control` | Checking the result of a change |

The intent rules choose skills for each message, and only those are put in the prompt. When
space is short, a skill is cut down in steps to its workflow and parameter safety, and at
the end to parameter safety alone. Codex can also find all skills through its own skill
discovery: they are copied to `.agents/skills` in its scratch folder.

## Add a skill

1. Create `backend/skills/<name>/SKILL.md`. The folder name and `name` must match
   (lowercase words joined with `-`).
2. Start with this frontmatter. Only plain `key: value` lines are read.

   ```
   ---
   name: drum-processing
   description: What it does, and when to use it.
   allowed-tools: get_session analyze_track set_track_gain apply_eq
   metadata:
     title: Drum processing
     version: "1"
   ---
   ```
3. Write every section: Purpose, When to use, Project context, Workflow, Principles,
   Parameter safety, Common mistakes, Quality checks, Expected output, Completion criteria.
   Keep the file under 8000 characters.
4. Choose when it applies in `backend/app/agents/intents.py`.
5. Add test messages, then run `pytest tests/test_agent_context.py tests/test_agent_runtime.py`.

A file with a missing section or a wrong name is an error, not a warning. Do not tell a
model to apply fixed settings: start from measurements and give ranges.

## Not available

There is no de-esser, gate, delay, dynamic EQ, or pitch correction. Skills must not promise
them. The assistant should say so and suggest what the existing effects can do.
