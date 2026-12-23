"""Tempo, key, and sections of a session, and the names the user gives the sections.

The estimate is made from the untouched originals at their place on the timeline, so faders
and effects do not change it. It is cached in previews/structure/ under a key of what it was
made from. Sections that the user saves are kept on the session and win over the estimate.
Neither changes the sound, so neither is part of the version history.
"""

import hashlib
import json
from pathlib import Path

import numpy as np
from sqlalchemy.orm import Session

from app.audio import dsp, io
from app.audio import structure as detector
from app.audio.structure import NamedSection, SongStructure
from app.models import AudioSession, Project
from app.services import tracks, workspace

FOLDER = "structure"


def _cache_file(project: Project, session: AudioSession) -> Path:
    used = sorted((t.stored_filename, round(t.start_offset_seconds, 3)) for t in session.tracks)
    text = json.dumps([detector.STRUCTURE_VERSION, used])
    key = hashlib.sha256(text.encode()).hexdigest()[:32]
    return workspace.workspace_path(project) / "previews" / FOLDER / f"{key}.json"


def cached(project: Project, session: AudioSession) -> SongStructure | None:
    """The estimate for the session's current tracks, if it was made before."""
    try:
        text = _cache_file(project, session).read_text("utf-8")
        return SongStructure.model_validate_json(text)
    except (OSError, ValueError):
        return None


def analyze(project: Project, session: AudioSession) -> SongStructure:
    """Estimate the structure, or return the cached estimate."""
    known = cached(project, session)
    if known is not None:
        return known
    rate = detector.RATE
    total = np.zeros(0)
    for track in session.tracks:
        audio, source_rate = io.load(tracks.track_path(project, track))
        # One track at a time, mono and at a low rate: long sessions stay small in memory.
        mono = dsp.resample(audio.mean(axis=0, keepdims=True), source_rate, rate)[0]
        offset = round(track.start_offset_seconds * rate)
        mono, start = mono[max(0, -offset) :], max(0, offset)
        if start + mono.size > total.size:
            total = np.pad(total, (0, start + mono.size - total.size))
        total[start : start + mono.size] += mono
    result = detector.analyze(total)
    target = _cache_file(project, session)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(result.model_dump_json(), encoding="utf-8")
    return result


def sections(session: AudioSession, estimate: SongStructure | None) -> list[NamedSection]:
    """The user's sections, or the estimated ones with plain names."""
    if session.sections:
        return [NamedSection.model_validate(item) for item in session.sections]
    return detector.name_sections(estimate.sections) if estimate else []


def save_sections(db: Session, session: AudioSession, items: list[NamedSection]) -> None:
    """Keep the user's sections. An empty list goes back to the estimate."""
    session.sections = [item.model_dump() for item in items] or None
    db.commit()
