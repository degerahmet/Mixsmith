"""Tracks, alignment, the master bus, waveforms, and analysis.

CPU-heavy endpoints are plain ``def`` functions, so FastAPI runs them in its worker
thread pool rather than on the event loop.
"""

from typing import Annotated, Any, cast

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.projects import get_project
from app.audio.analysis import AnalysisReport, MaskingReport
from app.audio.effects import dump_chain, parse_chain
from app.audio.io import AudioFormat
from app.audio.types import AudioError
from app.audio.waveform import DEFAULT_BUCKETS, WaveformPeaks
from app.core.deps import SessionDep
from app.db.types import utcnow
from app.models import AudioSession, Project, Track
from app.schemas.audio import (
    MAX_OFFSET_SECONDS,
    ROLE_MAX,
    AlignmentUpdate,
    MasterBus,
    TrackImportResult,
    TrackRead,
    TrackUpdate,
)
from app.services import tracks, workspace

router = APIRouter(prefix="/projects/{project_id}", tags=["tracks"])

NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: {"description": "Project, session, or track not found"}
}


def get_session(db: Session, project: Project, session_id: int) -> AudioSession:
    session = db.scalar(
        select(AudioSession)
        .where(AudioSession.id == session_id, AudioSession.project_id == project.id)
        .options(selectinload(AudioSession.tracks))
    )
    if session is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Session not found")
    return session


def get_track(db: Session, project: Project, track_id: int) -> Track:
    track = db.scalar(
        select(Track)
        .join(AudioSession)
        .where(Track.id == track_id, AudioSession.project_id == project.id)
    )
    if track is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Track not found")
    return track


def to_read(project: Project, track: Track) -> TrackRead:
    return TrackRead(
        id=track.id,
        session_id=track.session_id,
        position=track.position,
        name=track.name,
        role=track.role,
        source_filename=track.source_filename,
        stored_filename=track.stored_filename,
        file_path=str(tracks.track_path(project, track)),
        format=cast(AudioFormat, track.format),
        codec=track.codec,
        sample_rate=track.sample_rate,
        channels=track.channels,
        frames=track.frames,
        duration_seconds=track.duration_seconds,
        bit_depth=track.bit_depth,
        file_size=track.file_size,
        sha256=track.sha256,
        start_offset_seconds=track.start_offset_seconds,
        gain_db=track.gain_db,
        pan=track.pan,
        mute=track.mute,
        solo=track.solo,
        effects=parse_chain(track.effects),
        analyzed=track.analysis is not None,
        created_at=track.created_at,
        updated_at=track.updated_at,
    )


def audio_error(exc: Exception) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))


# Session tracks


@router.get(
    "/sessions/{session_id}/tracks",
    response_model=list[TrackRead],
    summary="List a session's tracks in mixer order",
    responses=NOT_FOUND,
)
def list_tracks(project_id: str, session_id: int, db: SessionDep) -> list[TrackRead]:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    return [to_read(project, track) for track in session.tracks]


@router.post(
    "/sessions/{session_id}/tracks",
    response_model=TrackImportResult,
    status_code=status.HTTP_201_CREATED,
    summary="Import audio files or stems into a session",
    description=(
        "Upload one or more WAV, FLAC, MP3, or AIFF files as `files`. Optionally send "
        "`start_offsets` (seconds, one per file, in the same order) to align stems on the "
        "timeline, and `roles` (one per file) such as `vocals` or `drums`. Files are "
        "validated, probed, and stored in originals/. If any file is rejected, none are kept."
    ),
    responses={
        **NOT_FOUND,
        413: {"description": "A file is larger than MAX_UPLOAD_MB"},
        422: {"description": "A file is not supported audio"},
    },
)
def import_tracks(
    project_id: str,
    session_id: int,
    db: SessionDep,
    files: Annotated[list[UploadFile], File(description="Audio files to import")],
    start_offsets: Annotated[list[float] | None, Form()] = None,
    roles: Annotated[list[str] | None, Form()] = None,
) -> TrackImportResult:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    offsets = start_offsets or []
    role_list = roles or []
    if offsets and len(offsets) != len(files):
        raise audio_error(ValueError("Send one start offset per file, or none"))
    if role_list and len(role_list) != len(files):
        raise audio_error(ValueError("Send one role per file, or none"))
    if any(abs(offset) > MAX_OFFSET_SECONDS for offset in offsets):
        raise audio_error(ValueError("Start offsets must be within an hour of zero"))
    if any(len(role) > ROLE_MAX for role in role_list):
        raise audio_error(ValueError(f"Roles are at most {ROLE_MAX} characters"))
    uploads = [
        tracks.Upload(
            filename=upload.filename or "audio",
            stream=upload.file,
            start_offset_seconds=offsets[index] if offsets else 0.0,
            role=(role_list[index].strip() or None) if role_list else None,
        )
        for index, upload in enumerate(files)
    ]
    project.updated_at = utcnow()
    try:
        created, warnings = tracks.import_tracks(db, project, session, uploads)
    except tracks.ImportRejectedError as exc:
        code = (
            status.HTTP_413_CONTENT_TOO_LARGE
            if exc.too_large
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(code, str(exc)) from exc
    return TrackImportResult(
        tracks=[to_read(project, track) for track in created], warnings=warnings
    )


@router.put(
    "/sessions/{session_id}/alignment",
    response_model=list[TrackRead],
    summary="Set the start offsets of several tracks at once",
    responses=NOT_FOUND,
)
def align_tracks(
    project_id: str, session_id: int, payload: AlignmentUpdate, db: SessionDep
) -> list[TrackRead]:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    by_id = {track.id: track for track in session.tracks}
    missing = [item.track_id for item in payload.offsets if item.track_id not in by_id]
    if missing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Track {missing[0]} is not in this session")
    for item in payload.offsets:
        by_id[item.track_id].start_offset_seconds = item.start_offset_seconds
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(get_project(db, project_id))
    return [to_read(project, track) for track in get_session(db, project, session_id).tracks]


@router.get(
    "/sessions/{session_id}/master",
    response_model=MasterBus,
    summary="Get the master bus gain and effect chain",
    responses=NOT_FOUND,
)
def read_master(project_id: str, session_id: int, db: SessionDep) -> MasterBus:
    session = get_session(db, get_project(db, project_id), session_id)
    return MasterBus(gain_db=session.master_gain_db, effects=parse_chain(session.master_effects))


@router.put(
    "/sessions/{session_id}/master",
    response_model=MasterBus,
    summary="Replace the master bus gain and effect chain",
    responses=NOT_FOUND,
)
def update_master(
    project_id: str, session_id: int, payload: MasterBus, db: SessionDep
) -> MasterBus:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    session.master_gain_db = payload.gain_db
    session.master_effects = dump_chain(payload.effects)
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(get_project(db, project_id))
    return MasterBus(gain_db=session.master_gain_db, effects=parse_chain(session.master_effects))


@router.get(
    "/sessions/{session_id}/masking",
    response_model=MaskingReport,
    summary="Find frequency bands where the session's tracks compete",
    description=(
        "Compares every pair of audible tracks band by band. With `processed` (the "
        "default) each track is measured after its effect chain, gain, and pan."
    ),
    responses=NOT_FOUND,
)
def session_masking(
    project_id: str, session_id: int, db: SessionDep, processed: bool = True
) -> MaskingReport:
    project = get_project(db, project_id)
    session = get_session(db, project, session_id)
    try:
        return tracks.session_masking(project, session, processed=processed)
    except AudioError as exc:
        raise audio_error(exc) from exc


# Single tracks


@router.get(
    "/tracks/{track_id}", response_model=TrackRead, summary="Get a track", responses=NOT_FOUND
)
def read_track(project_id: str, track_id: int, db: SessionDep) -> TrackRead:
    project = get_project(db, project_id)
    return to_read(project, get_track(db, project, track_id))


@router.patch(
    "/tracks/{track_id}",
    response_model=TrackRead,
    summary="Change a track's name, alignment, gain, pan, mute, solo, or effect chain",
    responses=NOT_FOUND,
)
def update_track(project_id: str, track_id: int, payload: TrackUpdate, db: SessionDep) -> TrackRead:
    project = get_project(db, project_id)
    track = get_track(db, project, track_id)
    changes: dict[str, object] = payload.model_dump(exclude_unset=True)
    if "effects" in changes and payload.effects is not None:
        changes["effects"] = dump_chain(payload.effects)
    project.updated_at = utcnow()
    return to_read(project, tracks.update_track(db, project, track, changes))


@router.delete(
    "/tracks/{track_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a track and move its original file to the trash folder",
    responses=NOT_FOUND,
)
def delete_track(project_id: str, track_id: int, db: SessionDep) -> None:
    project = get_project(db, project_id)
    track = get_track(db, project, track_id)
    project.updated_at = utcnow()
    tracks.delete_track(db, project, track)


@router.get(
    "/tracks/{track_id}/file",
    response_class=FileResponse,
    summary="Download a track's original audio file",
    responses=NOT_FOUND,
)
def track_file(project_id: str, track_id: int, db: SessionDep) -> FileResponse:
    project = get_project(db, project_id)
    track = get_track(db, project, track_id)
    path = tracks.track_path(project, track)
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The original file is missing")
    return FileResponse(path, filename=track.source_filename)


@router.get(
    "/tracks/{track_id}/playback",
    response_class=FileResponse,
    summary="Download a browser-friendly FLAC copy of a track for live playback",
    responses=NOT_FOUND,
)
def track_playback(project_id: str, track_id: int, db: SessionDep) -> FileResponse:
    project = get_project(db, project_id)
    track = get_track(db, project, track_id)
    try:
        path = tracks.playback_file(project, track)
    except AudioError as exc:
        raise audio_error(exc) from exc
    return FileResponse(path, media_type="audio/flac")


@router.get(
    "/tracks/{track_id}/waveform",
    response_model=WaveformPeaks,
    summary="Get min and max peaks for drawing a track's waveform",
    responses=NOT_FOUND,
)
def track_waveform(
    project_id: str,
    track_id: int,
    db: SessionDep,
    buckets: Annotated[int, Query(ge=1, le=DEFAULT_BUCKETS)] = 1024,
) -> WaveformPeaks:
    project = get_project(db, project_id)
    track = get_track(db, project, track_id)
    try:
        return tracks.get_waveform(project, track, buckets)
    except AudioError as exc:
        raise audio_error(exc) from exc


@router.get(
    "/tracks/{track_id}/analysis",
    response_model=AnalysisReport,
    summary="Measure loudness, peaks, dynamics, spectrum, clipping, stereo, and silence",
    description=(
        "Analyzes the original file (cached; pass `refresh` to measure again), or with "
        "`processed` the track after its effect chain, gain, and pan."
    ),
    responses=NOT_FOUND,
)
def track_analysis(
    project_id: str,
    track_id: int,
    db: SessionDep,
    processed: bool = False,
    refresh: bool = False,
) -> AnalysisReport:
    project = get_project(db, project_id)
    track = get_track(db, project, track_id)
    try:
        return tracks.analyze_track(db, project, track, processed=processed, refresh=refresh)
    except AudioError as exc:
        raise audio_error(exc) from exc
