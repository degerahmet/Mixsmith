# Versions, comparison, and your sound profile

## Versions

Every change to a session is stored as a version, by whoever made it: you, the assistant, an
import, or a restore. The **History** panel in the studio lists them. Moving one control
several times within two seconds counts as one change.

You can name a version, accept or reject it, render a preview of it, and restore it. A
restore adds a new version that continues from the older one. Nothing in between is deleted,
so a restore can itself be undone. If a restored version needs an original file that is gone,
Mixsmith says which one and asks before it goes on without it.

Versions store settings, not audio: the complete mixer state, the identity of each source
file, and the measurements of its last full render. Previews can be rendered again at any
time. **Clean up previews** first shows what would be deleted. It keeps previews that are in
use, have feedback, appear in a conversation, or are the source of a master. It never touches
exports or originals.

## Comparing

Choose two versions to compare what changed: settings, measurements, and sound. Both play on
one clock, so switching is a short crossfade at the same position. With "Match loudness" on,
the louder one is turned down while you listen, because louder tends to seem better. This
changes neither files nor measurements.

Playing versus rendered: the live mix has gain, pan, mute, and solo. Effects are heard in
renders only.

## Feedback

Like or dislike a reply, a render, or a version, and say what you would want ("less reverb").
Mark technical problems as technical: they never count as taste.

## Personal Sound Profile

When the same wish comes up at least twice, Mixsmith asks whether it should remember it.
Nothing becomes a preference without your yes, and a like or dislike alone never suggests
one. In Settings you can see, change, and delete every preference.

What counts, strongest first: what you ask for now, this project's preferences, the project's
genre, then global preferences. The assistant treats a preference as a starting point and not
as an order.

Feedback and preferences are stored in the local database. If you allow a cloud assistant,
the confirmed preferences that apply are part of what it is told. See [privacy.md](privacy.md).

## For developers

`sessions.bump_revision` is the one gate for session changes, and
`app/services/history.py` stores the resulting state in the same transaction. Say who made a
change with `history.source(...)`. New session or track settings must be part of the stored
state, or a restore will lose them; `tests/test_versions.py` covers this. The API is
`/api/projects/{id}/sessions/{sid}/revisions`, `/api/projects/{id}/feedback/...`, and
`/api/preferences`.
