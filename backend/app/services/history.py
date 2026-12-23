"""Version history: every committed change to a session becomes a ``SessionRevision``.

``sessions.bump_revision`` is the one gate all session writes pass through, so it marks the
session here, and a ``before_commit`` hook stores the resulting state in the same
transaction. Services therefore cannot change a session without leaving a history entry,
and a failed or rolled back write leaves none.

Entries are never edited once anything depends on them. The one exception is a short merge
window: moving the same control again within ``MERGE_SECONDS`` (keyboard steps on a fader),
or several changes of one agent execution, extend the newest entry while nothing refers to
it, so one gesture reads as one edit.

Playback, panel sizes, and other workspace state never pass through here.
"""

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import timedelta
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import event, exists, select
from sqlalchemy.orm import Session

from app.db.types import utcnow
from app.models import AudioSession, Feedback, Render, SessionRevision, Track

MERGE_SECONDS = 2.0
SUMMARY_MAX = 300
_PENDING = "mixsmith_history_pending"

# What identifies a source file. Stored with every revision so a track that was removed
# later can be rebuilt from its original.
SOURCE_FIELDS = (
    "source_filename",
    "stored_filename",
    "format",
    "codec",
    "sample_rate",
    "channels",
    "frames",
    "duration_seconds",
    "bit_depth",
    "file_size",
    "sha256",
)
SETTING_FIELDS = (
    "name",
    "role",
    "position",
    "start_offset_seconds",
    "gain_db",
    "pan",
    "mute",
    "solo",
    "effects",
    "output_bus",
    "sends",
    "automation",
)
# Settings added after histories existed. A default is left out of the state, so a session
# that does not use them keeps the hash it always had.
DEFAULTS: dict[str, Any] = {"output_bus": None, "sends": [], "automation": []}


@dataclass(frozen=True)
class Source:
    """Who is changing the session, and why. Applies to commits inside ``source(...)``."""

    author: str = "user"
    kind: str | None = None
    summary: str | None = None
    explanation: str | None = None
    execution_id: str | None = None
    parent_id: str | None = None
    request_id: str | None = None


_source: ContextVar[Source] = ContextVar("mixsmith_history_source", default=Source())  # noqa: B039


@contextmanager
def source(**values: Any) -> Iterator[None]:
    """Describe the changes committed inside the block. Nested blocks inherit."""
    token = _source.set(replace(_source.get(), **values))
    try:
        yield
    finally:
        _source.reset(token)


# State


def capture_state(db: Session, session_id: int) -> dict[str, Any]:
    """The session as stored, read with plain column queries so it never depends on what
    the ORM happens to have loaded."""
    row = db.execute(
        select(
            AudioSession.sample_rate,
            AudioSession.bit_depth,
            AudioSession.tempo_bpm,
            AudioSession.master_gain_db,
            AudioSession.master_effects,
            AudioSession.buses,
        ).where(AudioSession.id == session_id)
    ).one()
    columns = [getattr(Track, name) for name in ("id", *SOURCE_FIELDS, *SETTING_FIELDS)]
    tracks = db.execute(
        select(*columns).where(Track.session_id == session_id).order_by(Track.position, Track.id)
    ).mappings()
    state = {
        "format": {
            "sample_rate": row.sample_rate,
            "bit_depth": row.bit_depth,
            "tempo_bpm": row.tempo_bpm,
        },
        "tracks": [
            {
                name: value
                for name, value in track.items()
                if name not in DEFAULTS or (value or DEFAULTS[name]) != DEFAULTS[name]
            }
            for track in tracks
        ],
        "master": {"gain_db": row.master_gain_db, "effects": list(row.master_effects or [])},
    }
    if row.buses:
        state["buses"] = list(row.buses)
    return state


def setting(track: dict[str, Any], name: str) -> Any:
    """A setting of a track in a stored state, also when it is left out as a default."""
    return track.get(name, DEFAULTS[name]) if name in DEFAULTS else track[name]


def state_hash(state: dict[str, Any]) -> str:
    """Hash of everything that affects the session. Database ids are left out: a restored
    track gets a new id but is the same track."""
    tracks = [{k: v for k, v in t.items() if k != "id"} for t in state["tracks"]]
    text = json.dumps({**state, "tracks": tracks}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


# Describing changes

_FIELD_LABELS = {
    "gain_db": "gain",
    "pan": "pan",
    "start_offset_seconds": "start",
    "name": "name",
    "role": "role",
    "position": "position",
}
_UNITS = {"gain_db": " dB", "start_offset_seconds": " s"}


def _number(value: Any) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


def _effect_changes(who: str, before: list[Any], after: list[Any]) -> list[str]:
    old_types = [e["type"] for e in before]
    new_types = [e["type"] for e in after]
    if old_types != new_types and sorted(old_types) == sorted(new_types):
        return [f"{who}: reordered effects"]
    lines: list[str] = []
    matcher = SequenceMatcher(a=old_types, b=new_types, autojunk=False)
    for tag, a0, a1, b0, b1 in matcher.get_opcodes():
        if tag == "equal":
            for old, new in zip(before[a0:a1], after[b0:b1], strict=True):
                changed = [k for k in new if old.get(k) != new.get(k)]
                if not changed:
                    continue
                simple = [
                    f"{k.replace('_', ' ')} {_number(old.get(k))} → {_number(new[k])}"
                    for k in changed
                    # A sidechain's source is a file name, which means nothing to a reader.
                    if not isinstance(new[k], (list, dict)) and k != "source"
                ]
                detail = ", ".join(simple[:3]) or ", ".join(k.replace("_", " ") for k in changed)
                lines.append(f"{who}: {new['type']} {detail}")
            continue
        lines += [f"{who}: removed {t}" for t in old_types[a0:a1]]
        lines += [f"{who}: added {t}" for t in new_types[b0:b1]]
    return lines


def _effect_scope(prefix: str, before: list[Any], after: list[Any]) -> list[str]:
    if [e["type"] for e in before] != [e["type"] for e in after]:
        return [f"{prefix}:chain"]
    return [
        f"{prefix}:{index}:{name}"
        for index, (old, new) in enumerate(zip(before, after, strict=True))
        for name in new
        if old.get(name) != new.get(name)
    ]


def _bus_changes(before: list[Any], after: list[Any]) -> tuple[list[str], list[str]]:
    lines: list[str] = []
    scope: list[str] = []
    old, new = {b["id"]: b for b in before}, {b["id"]: b for b in after}
    for verb, some, others in (("Added", new, old), ("Removed", old, new)):
        for key, bus in some.items():
            if key not in others:
                lines.append(f"{verb} bus {bus['name']}")
                scope.append(f"bus:{key}")
    for key, bus in new.items():
        previous = old.get(key)
        if previous is None:
            continue
        who = f"{bus['name']} bus"
        for name in ("name", "gain_db", "mute"):
            a, b = previous[name], bus[name]
            if a == b:
                continue
            scope.append(f"bus:{key}:{name}")
            if name == "mute":
                lines.append(f"{who}: {'muted' if b else 'unmuted'}")
            else:
                unit = _UNITS.get(name, "")
                lines.append(f"{who}: {_FIELD_LABELS[name]} {_number(a)} → {_number(b)}{unit}")
        if previous["effects"] != bus["effects"]:
            scope += _effect_scope(f"bus:{key}:effects", previous["effects"], bus["effects"])
            lines += _effect_changes(who, previous["effects"], bus["effects"])
    return lines, scope


def _send_changes(
    who: str, prefix: str, before: list[Any], after: list[Any], names: dict[str, str]
) -> tuple[list[str], list[str]]:
    lines: list[str] = []
    scope: list[str] = []
    old, new = ({s["bus"]: s["level_db"] for s in sends} for sends in (before, after))
    for bus in dict.fromkeys([*old, *new]):
        if old.get(bus) == new.get(bus):
            continue
        name = names.get(bus, "a removed bus")
        if bus not in new:
            lines.append(f"{who}: removed send to {name}")
        else:
            lines.append(f"{who}: send to {name} at {_number(new[bus])} dB")
        # Only moving the level is a sweep that may merge with the next one.
        scope.append(f"{prefix}:level:{bus}" if bus in old and bus in new else f"{prefix}:sends")
    return lines, scope


def _time(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}".removesuffix(".0")


def _level_changes(who: str, before: list[Any], after: list[Any]) -> list[str]:
    old = {(c["start_seconds"], c["end_seconds"]): c for c in before}
    new = {(c["start_seconds"], c["end_seconds"]): c for c in after}
    lines = []
    for span in sorted({*old, *new}):
        if old.get(span) == new.get(span):
            continue
        where = f"{who}: level from {_time(span[0])} to {_time(span[1])}"
        lines.append(
            f"{where} {new[span]['gain_db']:+g} dB" if span in new else f"{where} back to normal"
        )
    return lines


def diff(before: dict[str, Any], after: dict[str, Any]) -> tuple[list[str], list[str]]:
    """What changed between two states: readable lines, and the settings touched."""
    lines: list[str] = []
    scope: list[str] = []
    buses = [*before.get("buses", []), *after.get("buses", [])]
    bus_names = {bus["id"]: str(bus["name"]) for bus in buses}
    old = {t["stored_filename"]: t for t in before["tracks"]}
    new = {t["stored_filename"]: t for t in after["tracks"]}
    for key, track in new.items():
        if key not in old:
            lines.append(f"Added track {track['name']}")
            scope.append(f"track:{key}")
    for key, track in old.items():
        if key not in new:
            lines.append(f"Removed track {track['name']}")
            scope.append(f"track:{key}")
    for key, track in new.items():
        previous = old.get(key)
        if previous is None:
            continue
        who = track["name"]
        for name in SETTING_FIELDS:
            a, b = setting(previous, name), setting(track, name)
            if a == b:
                continue
            if name == "sends":
                more = _send_changes(who, f"track:{key}", a, b, bus_names)
                lines += more[0]
                scope += more[1]
                continue
            if name == "effects":
                scope += _effect_scope(f"track:{key}:effects", a, b)
                lines += _effect_changes(who, a, b)
                continue
            scope.append(f"track:{key}:{name}")
            if name == "automation":
                lines += _level_changes(who, a, b)
            elif name == "output_bus":
                lines.append(f"{who}: output to {bus_names.get(b, 'the master')}")
            elif name in ("mute", "solo"):
                lines.append(f"{who}: {'' if b else 'un'}{name}{'d' if name == 'mute' else 'ed'}")
            else:
                unit = _UNITS.get(name, "")
                lines.append(f"{who}: {_FIELD_LABELS[name]} {_number(a)} → {_number(b)}{unit}")
    more = _bus_changes(before.get("buses", []), after.get("buses", []))
    lines += more[0]
    scope += more[1]
    if before["master"]["gain_db"] != after["master"]["gain_db"]:
        scope.append("master:gain_db")
        lines.append(
            f"Master: gain {_number(before['master']['gain_db'])} → "
            f"{_number(after['master']['gain_db'])} dB"
        )
    a, b = before["master"]["effects"], after["master"]["effects"]
    if a != b:
        scope += _effect_scope("master:effects", a, b)
        lines += _effect_changes("Master", a, b)
    for name, value in after["format"].items():
        if before["format"].get(name) != value:
            scope.append(f"format:{name}")
            lines.append(
                f"Session: {name.replace('_', ' ')} {before['format'].get(name)} → {value}"
            )
    return lines, scope


def summarize(lines: list[str]) -> str:
    if not lines:
        return "No audible change"
    added = [line for line in lines if line.startswith("Added track ")]
    if len(added) == len(lines) and len(added) > 1:
        return f"Added {len(added)} tracks"
    text = lines[0] if len(lines) == 1 else f"{lines[0]} and {len(lines) - 1} more"
    return text[:SUMMARY_MAX]


# Recording


def head(db: Session, session_id: int) -> SessionRevision | None:
    """The entry that holds the current state: the one with the highest number."""
    return db.scalar(
        select(SessionRevision)
        .where(SessionRevision.session_id == session_id)
        .order_by(SessionRevision.number.desc())
        .limit(1)
    )


def at_revision(db: Session, session_id: int, number: int) -> SessionRevision | None:
    """The entry that held the state at a session revision."""
    return db.scalar(
        select(SessionRevision)
        .where(SessionRevision.session_id == session_id, SessionRevision.number <= number)
        .order_by(SessionRevision.number.desc())
        .limit(1)
    )


def ensure_baseline(db: Session, session_id: int) -> None:
    """Before the first tracked change, keep the state it starts from.

    Only matters for sessions made before version history existed; a new, empty session
    gets its baseline from its first import instead.
    """
    with db.no_autoflush:
        if db.scalar(select(exists().where(SessionRevision.session_id == session_id))):
            return
        state = capture_state(db, session_id)
        if not state["tracks"]:
            return
        number = db.scalar(select(AudioSession.revision).where(AudioSession.id == session_id))
    db.add(
        SessionRevision(
            session_id=session_id,
            number=number,
            kind="baseline",
            author="user",
            summary="Session before version history began",
            changes=[],
            scope=[],
            state=state,
            state_hash=state_hash(state),
        )
    )


def mark_changed(db: Session, session_id: int, number: int) -> None:
    db.info.setdefault(_PENDING, {})[session_id] = number


@event.listens_for(Session, "before_commit")
def _record_pending(db: Session) -> None:
    pending: dict[int, int] | None = db.info.pop(_PENDING, None)
    if not pending:
        return
    db.flush()
    for session_id, number in pending.items():
        _record(db, session_id, number)


@event.listens_for(Session, "after_rollback")
def _forget_pending(db: Session) -> None:
    db.info.pop(_PENDING, None)


def is_referenced(db: Session, revision: SessionRevision) -> bool:
    """True once something depends on the entry, so it must not change any more."""
    if revision.label or revision.decision or revision.metrics or revision.request_id:
        return True
    return bool(
        db.scalar(
            select(
                exists().where(Render.revision_id == revision.id)
                | exists().where(Feedback.revision_id == revision.id)
                | exists().where(SessionRevision.parent_id == revision.id)
            )
        )
    )


def _is_separate_decision(scope: str) -> bool:
    """Switches, renames, and added or removed items stand alone, however quickly they
    follow each other. Only continuous controls (faders, knobs) are swept."""
    return (scope.count(":") == 1 and scope.startswith(("track:", "bus:"))) or scope.rsplit(":", 1)[
        1
    ] in (
        "mute",
        "solo",
        "name",
        "role",
        "position",
        "output_bus",
        "sends",
        "chain",
        "bypass",
        "enabled",
    )


def _can_merge(db: Session, last: SessionRevision, by: Source, kind: str, scope: list[str]) -> bool:
    if kind != "edit" or last.kind != "edit" or last.author != by.author:
        return False
    if last.execution_id != by.execution_id or last.parent_id is None:
        return False
    if by.execution_id is None:
        recent = utcnow() - last.updated_at <= timedelta(seconds=MERGE_SECONDS)
        if not recent or by.author != "user" or set(scope) != set(last.scope):
            return False
        if not scope or any(_is_separate_decision(item) for item in scope):
            return False
    return not is_referenced(db, last)


def _record(db: Session, session_id: int, number: int) -> None:
    state = capture_state(db, session_id)
    digest = state_hash(state)
    last = head(db, session_id)
    by = _source.get()
    if last is not None and last.state_hash == digest:
        return
    if last is None and not state["tracks"]:
        return
    if last is None:
        kind, lines, scope = "import", *diff(_EMPTY | {"format": state["format"]}, state)
    else:
        lines, scope = diff(last.state, state)
        imported = any(line.startswith("Added track ") for line in lines)
        kind = by.kind or ("import" if imported else "edit")
        if _can_merge(db, last, by, kind, scope):
            parent = db.get(SessionRevision, last.parent_id)
            if parent is not None:
                if parent.state_hash == digest:
                    # The gesture ended where it began: nothing happened.
                    db.delete(last)
                    db.flush()
                    return
                lines, scope = diff(parent.state, state)
                last.number = number
                last.state, last.state_hash = state, digest
                last.changes, last.scope = lines, scope
                last.summary = by.summary or summarize(lines)
                last.explanation = by.explanation or last.explanation
                last.updated_at = utcnow()
                db.flush()
                return
    db.add(
        SessionRevision(
            session_id=session_id,
            number=number,
            parent_id=by.parent_id or (last.id if last else None),
            kind=by.kind or kind,
            author=by.author,
            summary=(by.summary or summarize(lines))[:SUMMARY_MAX],
            changes=lines,
            scope=scope,
            explanation=by.explanation,
            state=state,
            state_hash=digest,
            execution_id=by.execution_id,
            request_id=by.request_id,
        )
    )
    db.flush()


_EMPTY: dict[str, Any] = {"tracks": [], "master": {"gain_db": 0.0, "effects": []}, "format": {}}


# Measurements


def compact_metrics(render: Render) -> dict[str, Any] | None:
    """Key figures of a render, kept on the revision after the file is gone."""
    report = render.analysis
    if not report:
        return None
    loudness, levels = report["loudness"], report["levels"]
    return {
        "render_id": render.id,
        "integrated_lufs": loudness.get("integrated_lufs"),
        "loudness_range_lu": loudness.get("loudness_range_lu"),
        "true_peak_dbtp": levels.get("true_peak_dbtp"),
        "sample_peak_dbfs": levels.get("sample_peak_dbfs"),
        "crest_factor_db": levels.get("crest_factor_db"),
        "plr_db": levels.get("plr_db"),
        "clipped_samples": report["clipping"].get("clipped_samples"),
        "stereo_correlation": report["stereo"].get("correlation"),
        "duration_seconds": report.get("duration_seconds"),
    }
