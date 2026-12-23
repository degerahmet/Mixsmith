"""Tracks: importing audio into a session, mixer settings, waveforms, and analysis.

Imported files land in the project's originals/ folder under a new, unique name and are
never written to again. Waveform overviews are cached in previews/waveforms/.
"""

import hashlib
import json
import re
import shutil
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audio import analysis, dsp, io, mixer, waveform
from app.audio.automation import (
    LevelChange,
    dump_automation,
    parse_automation,
    set_level,
)
from app.audio.effects import Effect, dump_chain, parse_chain
from app.audio.routing import Send, dump, parse_buses, parse_sends
from app.audio.types import AudioError
from app.core.config import settings
from app.db.types import utcnow
from app.models import AudioSession, Project, Track
from app.services import buses, sessions, workspace

_CHUNK = 1 << 20
_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")
WAVEFORM_DIR = "waveforms"
PLAYBACK_DIR = "playback"


class ImportRejectedError(Exception):
    """An uploaded file was rejected. Nothing from the request was kept."""

    def __init__(self, message: str, *, too_large: bool = False) -> None:
        super().__init__(message)
        self.too_large = too_large


@dataclass
class Upload:
    filename: str
    stream: BinaryIO
    start_offset_seconds: float = 0.0
    role: str | None = None
    # Set when the file comes from a project that already has a mix.
    name: str | None = None
    gain_db: float = 0.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    effects: list[Effect] = field(default_factory=list)
    # Buses of the session, when the file takes the place of a track that is routed.
    output_bus: str | None = None
    sends: list[Send] = field(default_factory=list)
    automation: list[LevelChange] = field(default_factory=list)


def originals_dir(project: Project) -> Path:
    return workspace.workspace_path(project) / "originals"


def track_path(project: Project, track: Track) -> Path:
    """The original file of a track, refusing names that would leave originals/."""
    folder = originals_dir(project)
    path = (folder / track.stored_filename).resolve()
    if path.parent != folder.resolve():
        raise workspace.WorkspaceError(f"Track file {track.stored_filename!r} is outside {folder}")
    return path


def find_original(project: Project, stored_filename: str) -> Path | None:
    """Where an original is now: in originals/, or in the trash if its track was deleted."""
    if stored_filename != Path(stored_filename).name or stored_filename.startswith("."):
        raise workspace.WorkspaceError(f"Track file {stored_filename!r} is not a plain file name")
    folder = originals_dir(project).resolve()
    path = (folder / stored_filename).resolve()
    if path.parent != folder:
        raise workspace.WorkspaceError(f"Track file {stored_filename!r} is outside {folder}")
    if path.is_file():
        return path
    trashed = workspace.trash_root().glob(f"{project.workspace_dir}-track-*")
    for item in sorted(trashed, reverse=True):
        candidate = item / stored_filename
        if candidate.is_file() and not candidate.is_symlink():
            return candidate
    return None


def waveform_path(project: Project, track: Track) -> Path:
    folder = workspace.workspace_path(project) / "previews" / WAVEFORM_DIR
    return folder / f"{Path(track.stored_filename).name}.json"


def playback_paths(project: Project, track: Track) -> tuple[Path, Path]:
    """Where the live playback copy may be: FLAC, or WAV for audio above full scale."""
    folder = workspace.workspace_path(project) / "previews" / PLAYBACK_DIR
    stem = Path(track.stored_filename).stem
    return folder / f"{stem}.flac", folder / f"{stem}.wav"


def playback_file(project: Project, track: Track) -> Path:
    """A browser-friendly copy of the original for the studio's live playback.

    Browsers cannot all decode AIFF, and more than two channels play inconsistently, so
    the studio plays a stereo (or mono) 24-bit FLAC at the original sample rate. Audio
    that peaks above full scale, as a separated stem can, becomes a 32-bit float WAV,
    because FLAC would clip it before the channel gain. The copy is made on first request
    and cached in previews/playback/.
    """
    flac, wav = playback_paths(project, track)
    for cached in (flac, wav):
        if cached.is_file():
            return cached
    audio, rate = io.load(track_path(project, track))
    if audio.shape[0] > 2:
        audio = dsp.to_channels(audio, 2)
    if max(audio.max(initial=0.0), -audio.min(initial=0.0)) > 1.0:
        io.write(wav, audio, rate, bit_depth=32)
        return wav
    io.write(flac, audio, rate, file_format="flac", bit_depth=24)
    return flac


def safe_filename(name: str) -> str:
    """A file name safe to store: no folders, no odd characters, never hidden or empty."""
    base = Path(name.replace("\\", "/")).name
    stem, suffix = Path(base).stem, Path(base).suffix.lower()
    stem = _UNSAFE.sub("_", stem).strip(" ._-")[:100] or "audio"
    return f"{stem}{suffix}"


def _display_name(filename: str) -> str:
    return (Path(filename.replace("\\", "/")).stem.strip() or "Track")[:200]


def receive(upload: Upload, folder: Path, max_bytes: int) -> tuple[Path, int, str]:
    """Stream an upload to a temporary file in ``folder``. Returns (path, size, sha256)."""
    suffix = Path(safe_filename(upload.filename)).suffix
    temp = folder / f".incoming-{uuid.uuid4().hex}{suffix}"
    digest = hashlib.sha256()
    size = 0
    try:
        with temp.open("xb") as out:
            while chunk := upload.stream.read(_CHUNK):
                size += len(chunk)
                if size > max_bytes:
                    raise ImportRejectedError(
                        f"{upload.filename} is larger than {max_bytes // (1 << 20)} MB",
                        too_large=True,
                    )
                digest.update(chunk)
                out.write(chunk)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return temp, size, digest.hexdigest()


def import_tracks(
    db: Session, project: Project, session: AudioSession, uploads: Sequence[Upload]
) -> tuple[list[Track], list[str]]:
    """Import one or more files as tracks. All succeed, or none are kept.

    Every file is validated (extension, contents, sample rate, channels) and probed, and
    its waveform overview is generated. Returns the new tracks and any warnings.
    """
    if not uploads:
        raise ImportRejectedError("Choose at least one audio file")
    folder = originals_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    max_bytes = settings.max_upload_mb * (1 << 20)
    written: list[Path] = []
    warnings: list[str] = []
    tracks: list[Track] = []
    last = db.scalar(select(func.max(Track.position)).where(Track.session_id == session.id))
    # Position 0 is a real position, so test for None rather than falsiness.
    position = 0 if last is None else last + 1
    try:
        for upload in uploads:
            try:
                io.format_for(Path(upload.filename))
            except AudioError as exc:
                raise ImportRejectedError(f"{upload.filename}: {exc}") from exc
            temp, size, sha256 = receive(upload, folder, max_bytes)
            written.append(temp)
            try:
                info = io.probe(temp)
                audio, rate = io.load(temp)
            except AudioError as exc:
                raise ImportRejectedError(f"{upload.filename}: {exc}") from exc

            stored = f"{uuid.uuid4().hex[:8]}-{safe_filename(upload.filename)}"
            final = folder / stored
            temp.rename(final)
            written[-1] = final

            track = Track(
                position=position,
                name=upload.name or _display_name(upload.filename),
                role=upload.role,
                source_filename=Path(upload.filename.replace("\\", "/")).name[:255],
                stored_filename=stored,
                format=info.format,
                codec=info.codec[:64],
                sample_rate=info.sample_rate,
                channels=info.channels,
                frames=audio.shape[1],
                duration_seconds=audio.shape[1] / rate,
                bit_depth=info.bit_depth,
                file_size=size,
                sha256=sha256,
                start_offset_seconds=upload.start_offset_seconds,
                gain_db=upload.gain_db,
                pan=upload.pan,
                mute=upload.mute,
                solo=upload.solo,
                effects=dump_chain(upload.effects),
                output_bus=upload.output_bus,
                sends=dump(upload.sends),
                automation=dump_automation(upload.automation),
            )
            peaks_file = waveform_path(project, track)
            peaks_file.parent.mkdir(parents=True, exist_ok=True)
            peaks_file.write_text(waveform.peaks(audio, rate).model_dump_json(), encoding="utf-8")
            written.append(peaks_file)

            warnings.extend(_warnings(upload.filename, info, session))
            session.tracks.append(track)
            tracks.append(track)
            position += 1

        durations = [t.duration_seconds for t in tracks]
        if len(tracks) > 1 and max(durations) - min(durations) > 0.01:
            warnings.append(
                f"The imported files differ in length by {max(durations) - min(durations):.2f} s. "
                "Stems bounced from one session are usually the same length; check alignment."
            )
        sessions.bump_revision(db, session)
        db.commit()
    except BaseException:
        db.rollback()
        for path in written:
            path.unlink(missing_ok=True)
        raise
    for track in tracks:
        db.refresh(track)
    workspace.write_metadata(project)
    return tracks, warnings


def _warnings(filename: str, info: io.AudioInfo, session: AudioSession) -> list[str]:
    notes = []
    if info.sample_rate != session.sample_rate:
        notes.append(
            f"{filename} is {info.sample_rate} Hz; it will be resampled to the session's "
            f"{session.sample_rate} Hz when mixing."
        )
    if info.channels > 2:
        notes.append(f"{filename} has {info.channels} channels; it will be downmixed to stereo.")
    if info.format == "mp3":
        notes.append(f"{filename} is lossy MP3. Use WAV, FLAC, or AIFF stems when you can.")
    return notes


def update_track(
    db: Session,
    project: Project,
    track: Track,
    changes: dict[str, object],
    *,
    expected_revision: int | None = None,
) -> Track:
    """Change mixer settings. With ``expected_revision``, refuse if the session moved on."""
    if "effects" in changes:
        changes["effects"] = dump_chain(parse_chain(changes["effects"]))
    if "automation" in changes:
        changes["automation"] = dump_automation(parse_automation(changes["automation"]))
    if "output_bus" in changes or "sends" in changes:
        sends = parse_sends(changes.get("sends", track.sends))
        output = changes.get("output_bus", track.output_bus)
        buses.check_routing(track.session, None if output is None else str(output), sends)
        changes["sends"] = dump(sends)
    sessions.bump_revision(db, track.session, expected_revision)
    for name, value in changes.items():
        setattr(track, name, value)
    project.updated_at = utcnow()
    db.commit()
    db.refresh(track)
    workspace.write_metadata(project)
    return track


def delete_track(db: Session, project: Project, track: Track) -> Path | None:
    """Remove a track and move its original file to the trash folder."""
    source = track_path(project, track)
    peaks_file = waveform_path(project, track)
    playback = playback_paths(project, track)
    sessions.bump_revision(db, track.session)
    db.delete(track)
    db.commit()
    db.expire(project)
    workspace.write_metadata(project)
    if not source.exists():
        return None
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = workspace.trash_root() / f"{project.workspace_dir}-track-{track.id}-{stamp}"
    target.mkdir(parents=True, exist_ok=True)
    shutil.move(source, target / source.name)
    peaks_file.unlink(missing_ok=True)
    for copy in playback:
        copy.unlink(missing_ok=True)
    return target


def align_tracks(
    db: Session,
    project: Project,
    session: AudioSession,
    offsets: dict[int, float],
    *,
    expected_revision: int | None = None,
) -> None:
    """Set several start offsets in one change. Every id must be a track of the session."""
    by_id = {track.id: track for track in session.tracks}
    missing = [track_id for track_id in offsets if track_id not in by_id]
    if missing:
        raise LookupError(f"Track {missing[0]} is not in this session")
    sessions.bump_revision(db, session, expected_revision)
    for track_id, offset in offsets.items():
        by_id[track_id].start_offset_seconds = offset
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(project)


def set_levels(
    db: Session,
    project: Project,
    session: AudioSession,
    track_ids: list[int],
    change: LevelChange,
    *,
    expected_revision: int | None = None,
) -> None:
    """Set the level of one stretch of time for several tracks, in one change."""
    by_id = {track.id: track for track in session.tracks}
    missing = [track_id for track_id in track_ids if track_id not in by_id]
    if missing:
        raise LookupError(f"Track {missing[0]} is not in this session")
    levels = {
        track_id: dump_automation(set_level(parse_automation(by_id[track_id].automation), change))
        for track_id in track_ids
    }
    sessions.bump_revision(db, session, expected_revision)
    for track_id, automation in levels.items():
        by_id[track_id].automation = automation
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(project)


def set_master(
    db: Session,
    project: Project,
    session: AudioSession,
    *,
    gain_db: float,
    effects: list[Effect],
    expected_revision: int | None = None,
) -> None:
    """Replace the master bus gain and chain."""
    sessions.bump_revision(db, session, expected_revision)
    session.master_gain_db = gain_db
    session.master_effects = dump_chain(effects)
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(project)


MIX_SETTING_FIELDS = (
    "gain_db",
    "pan",
    "mute",
    "solo",
    "effects",
    "output_bus",
    "sends",
    "automation",
)


def capture_mix_settings(session: AudioSession) -> dict[str, Any]:
    """The session's mixer settings (track faders, pans, mute, solo, chains, routing, buses,
    and the master bus) at its current revision, as plain JSON. ``restore_mix_settings``
    puts them back."""
    return {
        "session_id": session.id,
        "revision": session.revision,
        "master": {
            "gain_db": session.master_gain_db,
            "effects": list(session.master_effects or []),
        },
        "buses": list(session.buses or []),
        "tracks": {
            str(track.id): {name: getattr(track, name) for name in MIX_SETTING_FIELDS}
            for track in session.tracks
        },
    }


def restore_mix_settings(
    db: Session,
    project: Project,
    session: AudioSession,
    snapshot: dict[str, Any],
    *,
    expected_revision: int,
) -> int:
    """Put back settings captured by ``capture_mix_settings``, in one change (one revision).

    Tracks deleted since the snapshot are skipped; tracks added since keep their settings.
    Refuses with ``RevisionConflictError`` if the session moved past ``expected_revision``.
    Returns the new revision.
    """
    saved_tracks: dict[str, dict[str, Any]] = snapshot.get("tracks", {})
    master = snapshot.get("master", {})
    master_effects = dump_chain(parse_chain(master.get("effects", [])))
    track_values = {
        track.id: (track, saved_tracks[str(track.id)])
        for track in session.tracks
        if str(track.id) in saved_tracks
    }
    for _, values in track_values.values():
        values["effects"] = dump_chain(parse_chain(values.get("effects", [])))
    saved_buses = dump(parse_buses(snapshot["buses"])) if "buses" in snapshot else None
    revision = sessions.bump_revision(db, session, expected_revision)
    for track, values in track_values.values():
        for name in MIX_SETTING_FIELDS:
            if name in values:
                setattr(track, name, values[name])
    if saved_buses is not None:
        session.buses = saved_buses
        buses.drop_missing(session)
    session.master_gain_db = float(master.get("gain_db", session.master_gain_db))
    session.master_effects = master_effects
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(project)
    return revision


def get_waveform(project: Project, track: Track, buckets: int) -> waveform.WaveformPeaks:
    """The cached overview (regenerated if missing), merged down to ``buckets``."""
    cache = waveform_path(project, track)
    try:
        peaks = waveform.WaveformPeaks.model_validate(json.loads(cache.read_text("utf-8")))
    except (OSError, ValueError):
        audio, rate = io.load(track_path(project, track))
        peaks = waveform.peaks(audio, rate)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(peaks.model_dump_json(), encoding="utf-8")
    return waveform.downsample(peaks, buckets)


def mix_track(project: Project, track: Track) -> mixer.MixTrack:
    return mixer.MixTrack(
        path=track_path(project, track),
        name=track.name,
        start_offset_seconds=track.start_offset_seconds,
        gain_db=track.gain_db,
        pan=track.pan,
        mute=track.mute,
        solo=track.solo,
        effects=tuple(parse_chain(track.effects)),
        key=track.stored_filename,
        output_bus=track.output_bus,
        sends=tuple(parse_sends(track.sends)),
        automation=tuple(parse_automation(track.automation)),
    )


def analyze_track(
    db: Session, project: Project, track: Track, *, processed: bool = False, refresh: bool = False
) -> analysis.AnalysisReport:
    """Analyze a track's original file (cached), or the track after its chain, gain, and pan
    (before any bus).

    The original never changes, so its report is stored on the track. Processed reports
    depend on settings that do change, so they are computed on every call.
    """
    if processed:
        rate = track.session.sample_rate
        item = mix_track(project, track)
        keys = mixer.sidechain_keys(
            [item], [mix_track(project, other) for other in track.session.tracks], rate
        )
        return analysis.analyze(mixer.prepare_track(item, rate, keys=keys), rate)
    if track.analysis is not None and not refresh:
        return analysis.AnalysisReport.model_validate(track.analysis)
    audio, rate = io.load(track_path(project, track))
    report = analysis.analyze(audio, rate)
    track.analysis = report.model_dump(mode="json")
    db.commit()
    return report


def session_masking(
    project: Project, session: AudioSession, *, processed: bool = True
) -> analysis.MaskingReport:
    """Masking between the session's audible tracks, at the session sample rate."""
    rate = session.sample_rate
    pairs = [(track, mix_track(project, track)) for track in session.tracks]
    playing = {id(item) for item in mixer.audible([item for _track, item in pairs])}
    items = [item for _track, item in pairs]
    keys = mixer.sidechain_keys(items if processed else [], items, rate)
    inputs = []
    for track, item in pairs:
        if id(item) not in playing:
            continue
        if processed:
            audio = mixer.prepare_track(item, rate, keys=keys)
        else:
            raw, source_rate = io.load(item.path)
            audio = dsp.resample(raw, source_rate, rate)
        inputs.append(
            analysis.MaskingInput(
                id=track.id,
                name=track.name,
                audio=audio,
                sample_rate=rate,
                start_offset_seconds=track.start_offset_seconds,
            )
        )
    return analysis.masking(inputs)
