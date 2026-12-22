"""Mastering: sessions, adaptive chains, candidates, evaluation, and exports.

Rendering and analysis run in the background; poll the mastering session until its
candidates leave ``queued`` and ``running``. No AI provider is involved.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.projects import get_project
from app.api.renders import get_render
from app.api.tracks import get_session, get_track
from app.audio import analysis, mastering
from app.audio.mastering import (
    PROFILES,
    BasicControls,
    Evaluation,
    GainReduction,
    LoudnessOutcome,
    MasteringConfig,
    MasteringProfile,
    ReferenceComparison,
    ReferenceOptions,
)
from app.audio.premaster import PremasterReport
from app.audio.types import AudioError
from app.audio.waveform import DEFAULT_BUCKETS, WaveformPeaks
from app.core.deps import SessionDep
from app.models import MasteringCandidate, MasteringExport, MasteringSession, Project
from app.schemas.mastering import (
    AcceptRequest,
    AlternativesCreate,
    CandidateCreate,
    CandidateRead,
    ConfigUpdate,
    EffectAdd,
    EffectUpdate,
    ExportVerification,
    GenerateRequest,
    JobStatus,
    MasterExportCreate,
    MasterExportRead,
    MasterFormat,
    MasteringCreate,
    MasteringRead,
    MasteringRename,
    MasteringStatus,
    MasteringSummary,
    ProfileRead,
    ProfileSave,
    ReorderRequest,
    SourceInfo,
    SourceKind,
    TargetsUpdate,
    UndoRequest,
)
from app.services import mastering_profiles, masters, references, sessions, tracks

router = APIRouter(tags=["mastering"])
BASE = "/projects/{project_id}/mastering"
ITEM = BASE + "/{mastering_id}"
CANDIDATE = "/projects/{project_id}/mastering-candidates/{candidate_id}"
EXPORT = "/projects/{project_id}/mastering-exports/{export_id}"

ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"description": "Project, mastering session, candidate, or file not found"},
    409: {"description": "Settings changed, or the item is not in a state that allows this"},
    422: {"description": "Invalid settings or audio"},
}


@contextmanager
def _errors() -> Iterator[None]:
    try:
        yield
    except (masters.MasteringConflictError, sessions.RevisionConflictError) as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except references.ReferenceError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    except (masters.MasteringError, mastering_profiles.ProfileError, AudioError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc


def _item(db: Session, project: Project, mastering_id: str) -> MasteringSession:
    item = masters.get(db, project, mastering_id)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mastering session not found")
    return item


def _candidate(db: Session, project: Project, candidate_id: str) -> MasteringCandidate:
    candidate = masters.get_candidate(db, project, candidate_id)
    if candidate is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mastering candidate not found")
    return candidate


def _export(db: Session, project: Project, export_id: str) -> MasteringExport:
    export = masters.get_export(db, project, export_id)
    if export is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mastering export not found")
    return export


def _existing(path: Path | None, message: str) -> Path:
    if path is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The file is not ready yet")
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, message)
    return path


# Shaping


def export_read(project: Project, row: MasteringExport) -> MasterExportRead:
    return MasterExportRead(
        id=row.id,
        candidate_id=row.candidate_id,
        status=cast(JobStatus, row.status),
        stage=row.stage,
        error=row.error,
        format=cast(MasterFormat, row.format),
        sample_rate=row.sample_rate,
        bit_depth=row.bit_depth,
        file_name=row.file_name,
        file_path=str(masters.export_file(project, row)),
        verification=ExportVerification.model_validate(row.verification)
        if row.verification
        else None,
        warnings=row.warnings,
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


def candidate_read(project: Project, row: MasteringCandidate) -> CandidateRead:
    return CandidateRead(
        id=row.id,
        mastering_id=row.mastering_id,
        name=row.name,
        status=cast(JobStatus, row.status),
        stage=row.stage,
        error=row.error,
        start_seconds=row.start_seconds,
        duration_seconds=row.duration_seconds,
        source_revision=row.source_revision,
        settings_revision=row.settings_revision,
        outdated=masters.is_stale(row.mastering, row),
        config=MasteringConfig.model_validate(row.config),
        explanation=row.explanation,
        analysis=PremasterReport.model_validate(row.analysis) if row.analysis else None,
        evaluation=Evaluation.model_validate(row.evaluation) if row.evaluation else None,
        gain_reduction=[GainReduction.model_validate(g) for g in row.gain_reduction or []],
        loudness=LoudnessOutcome.model_validate(row.loudness) if row.loudness else None,
        finalized_at=row.finalized_at,
        processing_seconds=row.processing_seconds,
        exports=[export_read(project, e) for e in row.exports],
        created_at=row.created_at,
        finished_at=row.finished_at,
    )


def summary(db: Session, item: MasteringSession) -> MasteringSummary:
    return MasteringSummary(
        id=item.id,
        project_id=item.project_id,
        name=item.name,
        status=cast(MasteringStatus, item.status),
        error=item.error,
        source_kind=cast(SourceKind, item.source_kind),
        source_session_id=item.source_session_id,
        source_render_id=item.source_render_id,
        source_track_id=item.source_track_id,
        source_revision=item.source_revision,
        stale=masters.staleness(db, item),
        profile=item.profile["name"],
        reference_file=item.reference_file,
        revision=item.revision,
        candidate_count=len(item.candidates),
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


def detail(db: Session, project: Project, item: MasteringSession) -> MasteringRead:
    info = item.source_info or {}
    return MasteringRead(
        **summary(db, item).model_dump(),
        source_info=SourceInfo.model_validate(info) if "sha256" in info else None,
        source_analysis=PremasterReport.model_validate(item.source_analysis)
        if item.source_analysis
        else None,
        controls=BasicControls.model_validate(item.controls),
        reference_options=ReferenceOptions.model_validate(item.reference_options),
        config=MasteringConfig.model_validate(item.config) if item.config else None,
        can_undo=bool(item.history),
        candidates=[candidate_read(project, c) for c in item.candidates],
    )


# Profiles


@router.get(
    "/mastering/profiles", response_model=list[ProfileRead], summary="List mastering profiles"
)
def list_profiles() -> list[ProfileRead]:
    with _errors():
        custom = mastering_profiles.load_custom()
    return [
        *(ProfileRead(**p.model_dump(), built_in=True) for p in PROFILES.values()),
        *(ProfileRead(**p.model_dump(), built_in=False) for p in custom.values()),
    ]


@router.put(
    "/mastering/profiles",
    response_model=ProfileRead,
    summary="Save a custom profile on this machine",
    responses={422: ERRORS[422]},
)
def save_profile(payload: MasteringProfile) -> ProfileRead:
    with _errors():
        saved = mastering_profiles.save(payload)
    return ProfileRead(**saved.model_dump(), built_in=False)


@router.delete(
    "/mastering/profiles/{name}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a custom profile",
    responses={404: {"description": "No custom profile with that name"}},
)
def delete_profile(name: str) -> None:
    with _errors():
        if not mastering_profiles.delete(name):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Custom profile not found")


# References


@router.get(
    "/projects/{project_id}/references",
    response_model=list[references.ReferenceFile],
    summary="List reference tracks",
    responses={404: ERRORS[404]},
)
def list_references(project_id: str, db: SessionDep) -> list[references.ReferenceFile]:
    return references.list_references(get_project(db, project_id))


@router.post(
    "/projects/{project_id}/references",
    response_model=references.ReferenceFile,
    status_code=status.HTTP_201_CREATED,
    summary="Import a reference track into references/",
    responses=ERRORS,
)
def import_reference(
    project_id: str, db: SessionDep, file: Annotated[UploadFile, File()]
) -> references.ReferenceFile:
    project = get_project(db, project_id)
    try:
        return references.import_reference(project, file.filename or "reference", file.file)
    except tracks.ImportRejectedError as exc:
        code = (
            status.HTTP_413_CONTENT_TOO_LARGE
            if exc.too_large
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(code, str(exc)) from exc


@router.get(
    "/projects/{project_id}/references/{file_name}/analysis",
    response_model=PremasterReport,
    summary="Measure a reference track",
    responses=ERRORS,
)
def reference_analysis(project_id: str, file_name: str, db: SessionDep) -> PremasterReport:
    with _errors():
        return masters.reference_report(get_project(db, project_id), file_name)


@router.get(
    "/projects/{project_id}/references/{file_name}/file",
    response_class=FileResponse,
    summary="Get a reference track as audio the browser can play",
    responses=ERRORS,
)
def reference_file(project_id: str, file_name: str, db: SessionDep) -> FileResponse:
    with _errors():
        return FileResponse(references.playback_file(get_project(db, project_id), file_name))


@router.get(
    "/projects/{project_id}/references/{file_name}/waveform",
    response_model=WaveformPeaks,
    summary="Get a reference track's waveform",
    responses=ERRORS,
)
def reference_waveform(
    project_id: str,
    file_name: str,
    db: SessionDep,
    buckets: Annotated[int, Query(ge=1, le=DEFAULT_BUCKETS)] = 1024,
) -> WaveformPeaks:
    project = get_project(db, project_id)
    with _errors():
        path = references.reference_path(project, file_name)
        cache = references.cache_file(project, path, "waveform")
        return masters.cached_waveform(path, cache, buckets)


# Mastering sessions


@router.get(
    BASE,
    response_model=list[MasteringSummary],
    summary="List mastering sessions, newest first",
    responses={404: ERRORS[404]},
)
def list_mastering(project_id: str, db: SessionDep) -> list[MasteringSummary]:
    project = get_project(db, project_id)
    return [summary(db, item) for item in masters.list_sessions(db, project)]


@router.post(
    BASE,
    response_model=MasteringRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start mastering a mix, a render, or a stereo track",
    description="Analysis and the first adaptive chain are made in the background. Poll until "
    "`status` is `ready` or `failed`.",
    responses=ERRORS,
)
def create_mastering(project_id: str, payload: MasteringCreate, db: SessionDep) -> MasteringRead:
    project = get_project(db, project_id)
    session = get_session(db, project, payload.session_id) if payload.session_id else None
    render = get_render(db, project, payload.render_id) if payload.render_id else None
    track = get_track(db, project, payload.track_id) if payload.track_id else None
    with _errors():
        item = masters.create(
            db,
            project,
            name=payload.name,
            session=session,
            render=render,
            track=track,
            profile=payload.profile,
            controls=payload.controls,
            targets=payload.targets,
            reference_file=payload.reference_file,
            reference_options=payload.reference_options,
        )
    return detail(db, project, item)


@router.get(ITEM, response_model=MasteringRead, summary="Get a mastering session", responses=ERRORS)
def read_mastering(project_id: str, mastering_id: str, db: SessionDep) -> MasteringRead:
    project = get_project(db, project_id)
    return detail(db, project, _item(db, project, mastering_id))


@router.patch(
    ITEM, response_model=MasteringRead, summary="Rename a mastering session", responses=ERRORS
)
def rename_mastering(
    project_id: str, mastering_id: str, payload: MasteringRename, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = masters.rename(db, _item(db, project, mastering_id), payload.name)
    return detail(db, project, item)


@router.delete(
    ITEM,
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a mastering session and its previews (exports stay)",
    responses=ERRORS,
)
def delete_mastering(project_id: str, mastering_id: str, db: SessionDep) -> None:
    project = get_project(db, project_id)
    with _errors():
        masters.delete(db, project, _item(db, project, mastering_id))


@router.post(
    ITEM + "/generate",
    response_model=MasteringRead,
    summary="Rebuild the chain from the measurements",
    responses=ERRORS,
)
def generate_chain(
    project_id: str, mastering_id: str, payload: GenerateRequest, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.generate(
            db,
            project,
            item,
            profile=payload.profile,
            controls=payload.controls,
            targets=payload.targets,
            reference_file=payload.reference_file,
            clear_reference=payload.clear_reference,
            reference_options=payload.reference_options,
            expected_revision=payload.expected_revision,
        )
    return detail(db, project, item)


@router.put(
    ITEM + "/config",
    response_model=MasteringRead,
    summary="Replace the whole configuration",
    responses=ERRORS,
)
def replace_config(
    project_id: str, mastering_id: str, payload: ConfigUpdate, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.set_config(db, item, payload.config, payload.expected_revision)
    return detail(db, project, item)


@router.patch(
    ITEM + "/targets",
    response_model=MasteringRead,
    summary="Change some targets",
    responses=ERRORS,
)
def update_targets(
    project_id: str, mastering_id: str, payload: TargetsUpdate, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"expected_revision"})
    with _errors():
        item = masters.set_targets(db, item, changes, payload.expected_revision)
    return detail(db, project, item)


@router.post(
    ITEM + "/effects",
    response_model=MasteringRead,
    summary="Add an effect",
    responses=ERRORS,
)
def add_effect(
    project_id: str, mastering_id: str, payload: EffectAdd, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.add_effect(
            db, item, payload.effect, payload.stage, payload.position, payload.expected_revision
        )
    return detail(db, project, item)


@router.patch(
    ITEM + "/effects/{effect_id}",
    response_model=MasteringRead,
    summary="Change or bypass one effect",
    responses=ERRORS,
)
def update_effect(
    project_id: str, mastering_id: str, effect_id: str, payload: EffectUpdate, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.update_effect(
            db, item, effect_id, payload.changes, payload.expected_revision
        )
    return detail(db, project, item)


@router.delete(
    ITEM + "/effects/{effect_id}",
    response_model=MasteringRead,
    summary="Remove one effect",
    responses=ERRORS,
)
def remove_effect(
    project_id: str,
    mastering_id: str,
    effect_id: str,
    db: SessionDep,
    expected_revision: int | None = None,
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.remove_effect(db, item, effect_id, expected_revision)
    return detail(db, project, item)


@router.post(
    ITEM + "/profile",
    response_model=ProfileRead,
    status_code=status.HTTP_201_CREATED,
    summary="Save this session's profile, controls, and targets as a custom profile",
    responses=ERRORS,
)
def save_session_profile(
    project_id: str, mastering_id: str, payload: ProfileSave, db: SessionDep
) -> ProfileRead:
    item = _item(db, get_project(db, project_id), mastering_id)
    with _errors():
        saved = mastering_profiles.save(masters.as_profile(item, payload.name, payload.description))
    return ProfileRead(**saved.model_dump(), built_in=False)


@router.post(
    ITEM + "/effects/{effect_id}/reset",
    response_model=MasteringRead,
    summary="Reset one effect to its generated settings",
    responses=ERRORS,
)
def reset_effect(
    project_id: str, mastering_id: str, effect_id: str, payload: UndoRequest, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.reset_effect(db, project, item, effect_id, payload.expected_revision)
    return detail(db, project, item)


@router.put(
    ITEM + "/order",
    response_model=MasteringRead,
    summary="Reorder the chain (the final limiter stays last)",
    responses=ERRORS,
)
def reorder_effects(
    project_id: str, mastering_id: str, payload: ReorderRequest, db: SessionDep
) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.reorder(db, item, payload.order, payload.expected_revision)
    return detail(db, project, item)


@router.post(
    ITEM + "/undo",
    response_model=MasteringRead,
    summary="Undo the latest settings change",
    responses=ERRORS,
)
def undo(project_id: str, mastering_id: str, payload: UndoRequest, db: SessionDep) -> MasteringRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        item = masters.undo(db, item, payload.expected_revision)
    return detail(db, project, item)


@router.get(
    ITEM + "/source/file",
    response_class=FileResponse,
    summary="Get the source as audio the browser can play",
    responses=ERRORS,
)
def source_file(project_id: str, mastering_id: str, db: SessionDep) -> FileResponse:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        return FileResponse(masters.source_playback(db, project, item))


@router.get(
    ITEM + "/source/waveform",
    response_model=WaveformPeaks,
    summary="Get the source's waveform",
    responses=ERRORS,
)
def source_waveform(
    project_id: str,
    mastering_id: str,
    db: SessionDep,
    buckets: Annotated[int, Query(ge=1, le=DEFAULT_BUCKETS)] = 1024,
) -> WaveformPeaks:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        path = masters.source_path(db, project, item)
        cache = masters.folder(project, item) / "source.peaks.json"
        return masters.cached_waveform(path, cache, buckets)


@router.get(
    ITEM + "/reference-comparison",
    response_model=ReferenceComparison,
    summary="Compare the source with the chosen reference",
    responses=ERRORS,
)
def reference_comparison(project_id: str, mastering_id: str, db: SessionDep) -> ReferenceComparison:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        if item.reference_file is None:
            raise masters.MasteringConflictError("No reference track is selected")
        reference = masters.reference_report(project, item.reference_file)
        return mastering.compare_reference(masters.report_of(item), reference)


# Candidates


@router.post(
    ITEM + "/candidates",
    response_model=CandidateRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Render the current settings, in full or as a region preview",
    responses=ERRORS,
)
def create_candidate(
    project_id: str, mastering_id: str, payload: CandidateCreate, db: SessionDep
) -> CandidateRead:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        row = masters.create_candidate(
            db,
            item,
            name=payload.name,
            start_seconds=payload.start_seconds,
            duration_seconds=payload.duration_seconds,
            expected_revision=payload.expected_revision,
        )
    return candidate_read(project, row)


@router.post(
    ITEM + "/alternatives",
    response_model=list[CandidateRead],
    status_code=status.HTTP_202_ACCEPTED,
    summary="Render up to three versions with different profiles, one after another",
    responses=ERRORS,
)
def create_alternatives(
    project_id: str, mastering_id: str, payload: AlternativesCreate, db: SessionDep
) -> list[CandidateRead]:
    project = get_project(db, project_id)
    item = _item(db, project, mastering_id)
    with _errors():
        rows = masters.create_alternatives(db, project, item, payload.profiles)
    return [candidate_read(project, row) for row in rows]


@router.get(CANDIDATE, response_model=CandidateRead, summary="Get a candidate", responses=ERRORS)
def read_candidate(project_id: str, candidate_id: str, db: SessionDep) -> CandidateRead:
    project = get_project(db, project_id)
    return candidate_read(project, _candidate(db, project, candidate_id))


@router.delete(
    CANDIDATE,
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a candidate and its preview (exports stay)",
    responses=ERRORS,
)
def delete_candidate(project_id: str, candidate_id: str, db: SessionDep) -> None:
    project = get_project(db, project_id)
    with _errors():
        masters.delete_candidate(db, project, _candidate(db, project, candidate_id))


@router.get(
    CANDIDATE + "/file",
    response_class=FileResponse,
    summary="Get a candidate's audio",
    responses=ERRORS,
)
def candidate_file(project_id: str, candidate_id: str, db: SessionDep) -> FileResponse:
    project = get_project(db, project_id)
    path = masters.candidate_file(project, _candidate(db, project, candidate_id))
    return FileResponse(_existing(path, "The candidate's preview is missing. Render it again."))


@router.get(
    CANDIDATE + "/waveform",
    response_model=WaveformPeaks,
    summary="Get a candidate's waveform",
    responses=ERRORS,
)
def candidate_waveform(
    project_id: str,
    candidate_id: str,
    db: SessionDep,
    buckets: Annotated[int, Query(ge=1, le=DEFAULT_BUCKETS)] = 1024,
) -> WaveformPeaks:
    project = get_project(db, project_id)
    path = masters.candidate_file(project, _candidate(db, project, candidate_id))
    found = _existing(path, "The candidate's preview is missing. Render it again.")
    with _errors():
        return masters.cached_waveform(found, found.with_suffix(".peaks.json"), buckets)


@router.get(
    CANDIDATE + "/report",
    summary="Get the full evaluation report as JSON",
    responses=ERRORS,
)
def candidate_report(
    project_id: str, candidate_id: str, db: SessionDep, response: Response
) -> dict[str, Any]:
    project = get_project(db, project_id)
    row = _candidate(db, project, candidate_id)
    with _errors():
        report = masters.evaluation_report(db, project, row)
    response.headers["Content-Disposition"] = (
        f'inline; filename="mastering-report-{row.id[:8]}.json"'
    )
    return report


@router.get(
    CANDIDATE + "/compare",
    response_model=analysis.ComparisonReport,
    summary="Compare a candidate with another one, or with the source",
    responses=ERRORS,
)
def compare_candidates(
    project_id: str, candidate_id: str, db: SessionDep, other: str | None = None
) -> analysis.ComparisonReport:
    """How this candidate (b) differs from ``other`` (a), or from the source."""
    project = get_project(db, project_id)
    row = _candidate(db, project, candidate_id)
    with _errors():
        return masters.compare(row, _candidate(db, project, other) if other else None)


@router.post(
    CANDIDATE + "/cancel",
    response_model=CandidateRead,
    summary="Stop a queued or running render",
    responses=ERRORS,
)
def cancel_candidate(project_id: str, candidate_id: str, db: SessionDep) -> CandidateRead:
    project = get_project(db, project_id)
    row = _candidate(db, project, candidate_id)
    with _errors():
        masters.cancel(db, row)
    return candidate_read(project, row)


@router.post(
    CANDIDATE + "/finalize",
    response_model=CandidateRead,
    summary="Accept a candidate as the final master",
    responses=ERRORS,
)
def finalize_candidate(
    project_id: str, candidate_id: str, payload: AcceptRequest, db: SessionDep
) -> CandidateRead:
    project = get_project(db, project_id)
    row = _candidate(db, project, candidate_id)
    with _errors():
        masters.finalize(db, row, accept_stale=payload.accept_stale)
    return candidate_read(project, row)


# Exports


@router.post(
    CANDIDATE + "/exports",
    response_model=MasterExportRead,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Write a delivery file to exports/ and verify it",
    responses=ERRORS,
)
def create_export(
    project_id: str, candidate_id: str, payload: MasterExportCreate, db: SessionDep
) -> MasterExportRead:
    project = get_project(db, project_id)
    row = _candidate(db, project, candidate_id)
    tags = {
        name: value
        for name in ("title", "artist", "album")
        if (value := getattr(payload, name)) is not None
    }
    with _errors():
        export = masters.create_export(
            db,
            project,
            row,
            file_format=payload.format,
            sample_rate=payload.sample_rate,
            bit_depth=payload.bit_depth,
            file_name=payload.file_name,
            tags=tags,
            accept_stale=payload.accept_stale,
        )
    return export_read(project, export)


@router.get(EXPORT, response_model=MasterExportRead, summary="Get an export", responses=ERRORS)
def read_export(project_id: str, export_id: str, db: SessionDep) -> MasterExportRead:
    project = get_project(db, project_id)
    return export_read(project, _export(db, project, export_id))


@router.post(
    EXPORT + "/cancel",
    response_model=MasterExportRead,
    summary="Stop a queued or running export",
    responses=ERRORS,
)
def cancel_export(project_id: str, export_id: str, db: SessionDep) -> MasterExportRead:
    project = get_project(db, project_id)
    row = _export(db, project, export_id)
    with _errors():
        masters.cancel(db, row)
    return export_read(project, row)


@router.get(
    EXPORT + "/file",
    response_class=FileResponse,
    summary="Download a finished export",
    responses=ERRORS,
)
def export_file(project_id: str, export_id: str, db: SessionDep) -> FileResponse:
    project = get_project(db, project_id)
    row = _export(db, project, export_id)
    path = masters.export_file(project, row) if row.status == "done" else None
    found = _existing(path, "The exported file is missing from exports/")
    return FileResponse(found, filename=found.name)
