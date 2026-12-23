# Skills

A skill is a Markdown file with audio engineering guidance: when it applies, which tools it
needs, a workflow, and safe ranges. Skills contain no code.

| Skill | For | Chosen when |
| --- | --- | --- |
| `audio-analysis` | Measuring and explaining numbers | Analysis, mixing, mastering, vocals |
| `mixing-engineer` | Balance, EQ, compression, space | A mixing request that fits no specialist, or more than two |
| `gain-staging` | First levels and headroom, faders only | "rough balance", "gain staging", "headroom" |
| `drum-processing` | Drums, attack, transients | Drums, kick, snare, cymbals, transients |
| `low-end` | Bass, sub, kick against bass | Bass, sub, 808, low end, rumble |
| `guitar-processing` | Electric and acoustic guitars | Guitar |
| `keys-synths` | Piano, organ, pads, synths | Keys, piano, synth, pad, organ |
| `stereo-depth` | Pan, depth, mono compatibility | Width, stereo, depth, panning |
| `vocal-processing` | Lead vocals | Vocals |
| `backing-vocals` | Harmonies, doubles, ad-libs | Backing vocals, harmonies |
| `arrangement-analysis` | Frequency conflicts between parts | Masking, clashing, crowded, arrangement |
| `mastering-engineer` | Mastering sessions: profiles, chain, loudness, and references | Mastering |
| `reference-analysis` | Comparing with a reference track | "reference", "sounds like" |
| `audio-quality-control` | Checking the result of a change | Every change, quality questions, exports |
| `delivery-check` | Streaming, club, video, and broadcast checks and exports | An export or readiness check that names a destination |
| `teaching` | Explaining each decision | "teach me", "step by step", "explain what you do" |

The intent rules choose skills for each message, and only those are put in the prompt. When
space is short, a skill is cut down in steps to its workflow and parameter safety, and at
the end to parameter safety alone. Codex can also find all skills through its own skill
discovery: they are copied to `.agents/skills` in its scratch folder.

To keep the prompt small, one or two specialists replace `mixing-engineer` instead of being
added to it, `backing-vocals` replaces `vocal-processing` unless the message also names the
lead, and `delivery-check` replaces `audio-quality-control` when nothing may change. A
follow-up such as "yes, do it" keeps the skills of the request before it.

## Add a skill

1. Create `backend/skills/<name>/SKILL.md`. The folder name and `name` must match
   (lowercase words joined with `-`).
2. Start with this frontmatter. Only plain `key: value` lines are read.

   ```
   ---
   name: string-processing
   description: What it does, and when to use it.
   allowed-tools: get_session analyze_track set_track_gain apply_eq
   metadata:
     title: String processing
     version: "1"
   ---
   ```
3. Write every section: Purpose, When to use, Project context, Workflow, Principles,
   Parameter safety, Common mistakes, Quality checks, Expected output, Completion criteria.
   Keep the file under 8000 characters.
4. Choose when it applies in `backend/app/agents/intents.py`: `SKILLS_FOR` for an intent,
   `SPECIALISTS` for one kind of source or goal.
5. Add it to the table above and to the README (a test compares them with the folder).
6. Add test messages, then run `pytest tests/test_agent_context.py tests/test_agent_runtime.py`.

A file with a missing section or a wrong name is an error, not a warning. Do not tell a
model to apply fixed settings: start from measurements and give ranges. The numbers in the
skills are common starting points, not measured optimums.

## Not available

There is no de-esser, gate, delay, dynamic EQ, or pitch correction, and no tool that
widens a track of a mix. Skills must not promise them. The assistant should say so and suggest what the existing effects can do.

## Loudness figures in `delivery-check`

Playback levels change, so check them before editing the skill. Read in December 2026:
[Spotify](https://support.spotify.com/ca-en/artists/article/loudness-normalization/) plays at
-14 LUFS and advises -1 dBTP, or -2 dBTP for masters louder than -14 LUFS.
[iZotope](https://www.izotope.com/en/learn/mastering-for-streaming-platforms) lists -16 LUFS
for Apple Music and about -14 to -15 LUFS for YouTube, Tidal, Amazon Music, and Deezer.
