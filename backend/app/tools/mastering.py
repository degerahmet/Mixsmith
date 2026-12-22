"""Mastering tools: thin, typed wrappers over ``app.services.masters``.

Results are compact on purpose. They carry the numbers a decision needs, not waveforms,
timelines, or 1/3-octave spectra, so they fit a small local model's context and send a
cloud model nothing but measurements. ``settings_revision`` is the revision of the
mastering settings; it has nothing to do with the mix's ``revision``.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator
from sqlalchemy.orm import Session

from app.audio import mastering as engine
from app.audio.mastering import (
    PROFILES,
    BandDelta,
    BasicControls,
    Finding,
    LoudnessOutcome,
    MasteringConfig,
    MasteringTargets,
    ReferenceOptions,
)
from app.audio.premaster import PremasterReport
from app.models import MasteringCandidate, MasteringExport, MasteringSession, Project
from app.schemas.mastering import MasterFormat
from app.schemas.project import BitDepth, SampleRate
from app.services import mastering_profiles, masters
from app.tools import models as m
from app.tools.loading import (
    load_project,
    load_render,
    load_session,
    load_track,
    service_errors,
)
from app.tools.registry import (
    ConflictError,
    InvalidArgumentsError,
    NotFoundError,
    ToolContext,
    ToolRegistry,
    ToolSpec,
)

MasteringId = Annotated[str, Field(min_length=1, max_length=36, description="Mastering session id")]
CandidateId = Annotated[str, Field(min_length=1, max_length=36, description="Candidate id")]
EffectId = Annotated[
    str, Field(min_length=1, max_length=40, description="Effect id from get_mastering_chain")
]
SettingsRevision = Annotated[
    int | None,
    Field(
        default=None,
        ge=1,
        description="Mastering settings revision you last read; refuses if it changed since",
    ),
]


# Inputs


class MasterSourceInput(m.ProjectInput):
    session_id: int | None = Field(default=None, ge=1, description="Master this session's mix")
    render_id: str | None = Field(default=None, description="Master a finished full-length render")
    track_id: int | None = Field(default=None, ge=1, description="Master an imported stereo file")

    @model_validator(mode="after")
    def _one(self) -> "MasterSourceInput":
        if sum(v is not None for v in (self.session_id, self.render_id, self.track_id)) != 1:
            raise ValueError("send exactly one of session_id, render_id, or track_id")
        return self


class CreateMasteringInput(MasterSourceInput):
    profile: str = Field(default="balanced", description="A name from list_mastering_profiles")
    reference_file: m.ReferenceName | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    wait_seconds: m.WaitSeconds = 120.0


class MasteringSessionInput(m.ProjectInput):
    mastering_id: MasteringId


class CandidateInput(m.ProjectInput):
    candidate_id: CandidateId


class ReferenceInput(m.ProjectInput):
    file_name: m.ReferenceName


class CompareReferenceInput(ReferenceInput):
    mastering_id: MasteringId
    candidate_id: CandidateId | None = Field(
        default=None, description="Compare this master instead of the unmastered source"
    )


class GenerateChainInput(MasteringSessionInput):
    profile: str | None = Field(default=None, description="Omit to keep the current profile")
    controls: BasicControls | None = Field(
        default=None, description="Musical controls from -1 to 1 (intensity 0 to 1); 0 is neutral"
    )
    reference_file: m.ReferenceName | None = None
    reference_options: ReferenceOptions | None = None
    settings_revision: SettingsRevision


class UpdateMasteringEffectInput(MasteringSessionInput):
    effect_id: EffectId
    changes: dict[str, Any] = Field(min_length=1, description="Parameters to change")
    settings_revision: SettingsRevision


class BypassMasteringEffectInput(MasteringSessionInput):
    effect_id: EffectId
    bypassed: bool = True
    settings_revision: SettingsRevision


class RemoveMasteringEffectInput(MasteringSessionInput):
    effect_id: EffectId
    settings_revision: SettingsRevision


class ReorderMasteringInput(MasteringSessionInput):
    order: list[str] = Field(
        max_length=32, description="Every effect id once, in the new order; the limiter stays last"
    )
    settings_revision: SettingsRevision


class MasteringTargetsInput(MasteringSessionInput):
    integrated_lufs: float | None = Field(default=None, ge=-30.0, le=-5.0)
    true_peak_dbtp: float | None = Field(default=None, ge=-6.0, le=0.0)
    max_limiter_reduction_db: float | None = Field(default=None, ge=0.0, le=12.0)
    settings_revision: SettingsRevision


class RenderMasterInput(MasteringSessionInput):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    start_seconds: float | None = Field(default=None, ge=0.0, description="Region preview only")
    duration_seconds: float | None = Field(
        default=None,
        ge=1.0,
        le=masters.MAX_REGION_SECONDS,
        description="Omit to render and evaluate the full track",
    )
    settings_revision: SettingsRevision
    wait_seconds: m.WaitSeconds = 300.0


class CompareMastersInput(m.ProjectInput):
    candidate_id: CandidateId
    other_candidate_id: CandidateId | None = Field(
        default=None, description="Omit to compare with the unmastered source"
    )


class AcceptMasterInput(CandidateInput):
    accept_stale: bool = Field(
        default=False, description="Only if the user agreed to ignore later mix changes"
    )


class ExportMasterInput(AcceptMasterInput):
    format: MasterFormat = "wav"
    sample_rate: SampleRate | None = Field(default=None, description="Omit for the source's rate")
    bit_depth: BitDepth | None = Field(default=None, description="Omit for 24 bits")
    file_name: str | None = Field(default=None, min_length=1, max_length=200)
    wait_seconds: m.WaitSeconds = 300.0


class MasteringJobInput(m.ProjectInput):
    job_id: str = Field(min_length=1, max_length=36)
    wait_seconds: m.WaitSeconds = 0.0


class CancelMasteringJobInput(m.ProjectInput):
    job_id: str = Field(min_length=1, max_length=36)


# Outputs


class CompactReport(BaseModel):
    duration_seconds: float
    sample_rate: int
    channels: int
    integrated_lufs: float | None
    max_short_term_lufs: float | None
    loudness_range_lu: float | None
    true_peak_dbtp: float
    sample_peak_dbfs: float
    crest_factor_db: float | None
    clipped_samples: int
    stereo_correlation: float | None
    mono_sum_change_db: float | None
    # Level of each band relative to the whole signal, in dB.
    bands_db: dict[str, float | None]
    warnings: list[str]


class PremasterResult(BaseModel):
    project_id: str
    source: str
    report: CompactReport


class ReferenceReport(BaseModel):
    project_id: str
    file_name: str
    report: CompactReport


class ReferenceDifference(BaseModel):
    project_id: str
    compared: str
    source_lufs: float | None
    reference_lufs: float | None
    # Compared minus reference, after matching loudness.
    tonal_differences: list[BandDelta]
    dynamic_differences: dict[str, float | None]
    stereo_differences: dict[str, float | None]
    recommendations: list[str]


class ProfileInfo(BaseModel):
    name: str
    description: str
    target_lufs: float
    true_peak_dbtp: float
    built_in: bool


class ProfileList(BaseModel):
    profiles: list[ProfileInfo]
    note: str = "Targets are starting points, not rules. No loudness fits every release."


class ChainEffect(BaseModel):
    id: str
    stage: str
    type: str
    enabled: bool
    settings: dict[str, Any]
    reason: str


class ChainResult(BaseModel):
    project_id: str
    mastering_id: str
    settings_revision: int
    profile: str
    targets: MasteringTargets
    chain: list[ChainEffect]
    warnings: list[str]


class ReductionInfo(BaseModel):
    effect_id: str
    type: str
    max_db: float
    mean_active_db: float
    active_ratio: float


class ExportInfo(BaseModel):
    id: str
    status: str
    error: str | None
    file: str
    format: str
    sample_rate: int
    bit_depth: int | None
    integrated_lufs: float | None
    true_peak_dbtp: float | None
    warnings: list[str]


class CandidateInfo(BaseModel):
    id: str
    name: str
    status: str
    error: str | None
    profile: str
    settings_revision: int
    # The settings changed since this was rendered.
    outdated: bool
    # Region previews are neither evaluated nor exported.
    region_seconds: tuple[float, float] | None
    technical_status: str
    integrated_lufs: float | None
    true_peak_dbtp: float | None
    loudness_status: str | None
    finalized: bool


class MasteringInfo(BaseModel):
    project_id: str
    mastering_id: str
    name: str
    status: str
    error: str | None
    source_kind: str
    # Why the source is out of date, or null while it is current.
    stale: str | None
    profile: str
    reference_file: str | None
    settings_revision: int
    source: CompactReport | None
    candidates: list[CandidateInfo]


class MasterEvaluation(BaseModel):
    project_id: str
    candidate: CandidateInfo
    findings: list[Finding]
    loudness: LoudnessOutcome | None
    gain_reduction: list[ReductionInfo]
    before: CompactReport
    after: CompactReport
    explanation: str
    note: str = (
        "These are technical measurements. Nobody has listened to this master yet; ask the "
        "user to compare it with the original at matched loudness."
    )


class MasterComparison(BaseModel):
    project_id: str
    a: str
    b: str
    # Every value is b minus a.
    loudness_change_lu: float | None
    true_peak_change_db: float
    crest_factor_change_db: float | None
    loudness_range_change_lu: float | None
    stereo_correlation_change: float | None
    band_changes_db: dict[str, float | None]


class MasteringJob(BaseModel):
    """A background job. ``finished`` is false while it is queued or running."""

    project_id: str
    job_id: str
    kind: Literal["session", "candidate", "export"]
    status: str
    stage: str | None
    finished: bool
    error: str | None
    session: MasteringInfo | None = None
    evaluation: MasterEvaluation | None = None
    candidate: CandidateInfo | None = None
    export: ExportInfo | None = None


# Shaping


@contextmanager
def _errors() -> Iterator[None]:
    with service_errors():
        try:
            yield
        except masters.MasteringConflictError as exc:
            raise ConflictError(str(exc)) from exc
        except (masters.MasteringError, mastering_profiles.ProfileError) as exc:
            raise InvalidArgumentsError(str(exc)) from exc


def compact(report: PremasterReport) -> CompactReport:
    base = report.base
    return CompactReport(
        duration_seconds=round(base.duration_seconds, 2),
        sample_rate=base.sample_rate,
        channels=base.channels,
        integrated_lufs=base.loudness.integrated_lufs,
        max_short_term_lufs=base.loudness.max_short_term_lufs,
        loudness_range_lu=base.loudness.loudness_range_lu,
        true_peak_dbtp=base.levels.true_peak_dbtp,
        sample_peak_dbfs=base.levels.sample_peak_dbfs,
        crest_factor_db=report.median_crest_factor_db,
        clipped_samples=base.clipping.clipped_samples,
        stereo_correlation=base.stereo.correlation if base.stereo else None,
        mono_sum_change_db=report.mono_sum_change_db,
        bands_db={
            name: None if band is None else round(band.relative_db, 1)
            for name, band in report.bands.items()
        },
        warnings=report.warnings,
    )


def candidate_info(row: MasteringCandidate) -> CandidateInfo:
    report = PremasterReport.model_validate(row.analysis) if row.analysis else None
    region = None
    if row.duration_seconds is not None:
        start = row.start_seconds or 0.0
        region = (round(start, 2), round(start + row.duration_seconds, 2))
    return CandidateInfo(
        id=row.id,
        name=row.name,
        status=row.status,
        error=row.error,
        profile=row.config["profile"],
        settings_revision=row.settings_revision,
        outdated=masters.is_stale(row.mastering, row),
        region_seconds=region,
        technical_status=row.evaluation["status"] if row.evaluation else "unavailable",
        integrated_lufs=report.base.loudness.integrated_lufs if report else None,
        true_peak_dbtp=report.base.levels.true_peak_dbtp if report else None,
        loudness_status=row.loudness["status"] if row.loudness else None,
        finalized=row.finalized_at is not None,
    )


def mastering_info(db: Session, item: MasteringSession) -> MasteringInfo:
    return MasteringInfo(
        project_id=item.project_id,
        mastering_id=item.id,
        name=item.name,
        status=item.status,
        error=item.error,
        source_kind=item.source_kind,
        stale=masters.staleness(db, item),
        profile=item.profile["name"],
        reference_file=item.reference_file,
        settings_revision=item.revision,
        source=compact(masters.report_of(item)) if item.source_analysis else None,
        candidates=[candidate_info(row) for row in item.candidates],
    )


def chain_result(item: MasteringSession) -> ChainResult:
    config: MasteringConfig = masters.config_of(item)
    return ChainResult(
        project_id=item.project_id,
        mastering_id=item.id,
        settings_revision=item.revision,
        profile=config.profile,
        targets=config.targets,
        chain=[
            ChainEffect(
                id=stage.id,
                stage=stage.stage,
                type=stage.effect.type,
                enabled=stage.effect.enabled,
                settings=stage.effect.model_dump(mode="json", exclude={"type", "enabled"}),
                reason=stage.reason,
            )
            for stage in config.chain
        ],
        warnings=masters.report_of(item).warnings,
    )


def evaluation(project: Project, row: MasteringCandidate) -> MasterEvaluation:
    found = engine.Evaluation.model_validate(row.evaluation) if row.evaluation else None
    return MasterEvaluation(
        project_id=project.id,
        candidate=candidate_info(row),
        findings=found.findings if found else [],
        loudness=LoudnessOutcome.model_validate(row.loudness) if row.loudness else None,
        gain_reduction=[
            ReductionInfo(
                effect_id=g["stage_id"],
                type=g["type"],
                max_db=g["max_db"],
                mean_active_db=g["mean_active_db"],
                active_ratio=g["active_ratio"],
            )
            for g in row.gain_reduction
        ],
        before=compact(masters.report_of(row.mastering)),
        after=compact(masters.candidate_report(row)),
        explanation=row.explanation,
    )


def export_info(row: MasteringExport) -> ExportInfo:
    facts = row.verification or {}
    return ExportInfo(
        id=row.id,
        status=row.status,
        error=row.error,
        file=f"exports/{row.file_name}",
        format=row.format,
        sample_rate=row.sample_rate,
        bit_depth=row.bit_depth,
        integrated_lufs=facts.get("integrated_lufs"),
        true_peak_dbtp=facts.get("true_peak_dbtp"),
        warnings=row.warnings,
    )


def job_result(
    db: Session, project: Project, row: MasteringSession | MasteringCandidate | MasteringExport
) -> MasteringJob:
    done = row.status not in ("queued", "running", "preparing")
    common: dict[str, Any] = {
        "project_id": project.id,
        "job_id": row.id,
        "status": row.status,
        "finished": done,
        "error": row.error,
    }
    if isinstance(row, MasteringSession):
        return MasteringJob(
            **common, kind="session", stage=None, session=mastering_info(db, row) if done else None
        )
    if isinstance(row, MasteringCandidate):
        return MasteringJob(
            **common,
            kind="candidate",
            stage=row.stage,
            candidate=candidate_info(row),
            evaluation=evaluation(project, row) if row.status == "done" else None,
        )
    return MasteringJob(**common, kind="export", stage=row.stage, export=export_info(row))


# Loading


def _item(db: Session, project: Project, key: str) -> MasteringSession:
    item = masters.get(db, project, key)
    if item is None:
        raise NotFoundError("Mastering session not found")
    return item


def _candidate(db: Session, project: Project, key: str) -> MasteringCandidate:
    row = masters.get_candidate(db, project, key)
    if row is None:
        raise NotFoundError("Mastering candidate not found")
    return row


def _job(
    db: Session, project: Project, key: str
) -> MasteringSession | MasteringCandidate | MasteringExport:
    row = (
        masters.get_candidate(db, project, key)
        or masters.get_export(db, project, key)
        or masters.get(db, project, key)
    )
    if row is None:
        raise NotFoundError("Mastering job not found")
    return row


# Handlers


def analyze_premaster(ctx: ToolContext, args: MasterSourceInput) -> PremasterResult:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        source, report = masters.measure_source(
            project,
            session=load_session(db, project, args.session_id) if args.session_id else None,
            render=load_render(db, project, args.render_id) if args.render_id else None,
            track=load_track(db, project, args.track_id) if args.track_id else None,
        )
        return PremasterResult(project_id=project.id, source=source, report=compact(report))


def analyze_master_reference(ctx: ToolContext, args: ReferenceInput) -> ReferenceReport:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        report = masters.reference_report(project, args.file_name)
        return ReferenceReport(
            project_id=project.id, file_name=args.file_name, report=compact(report)
        )


def compare_master_reference(ctx: ToolContext, args: CompareReferenceInput) -> ReferenceDifference:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = _item(db, project, args.mastering_id)
        compared, ours = "source", masters.report_of(item)
        if args.candidate_id is not None:
            row = _candidate(db, project, args.candidate_id)
            compared, ours = row.name, masters.candidate_report(row)
        result = engine.compare_reference(ours, masters.reference_report(project, args.file_name))
        return ReferenceDifference(
            project_id=project.id,
            compared=compared,
            **result.model_dump(exclude={"true_peak_difference_db"}),
        )


def list_mastering_profiles(ctx: ToolContext, _: m.NoInput) -> ProfileList:
    with _errors():
        custom = mastering_profiles.load_custom()
    return ProfileList(
        profiles=[
            ProfileInfo(
                name=p.name,
                description=p.description,
                target_lufs=p.target_lufs,
                true_peak_dbtp=p.true_peak_ceiling_db,
                built_in=p.name in PROFILES,
            )
            for p in (*PROFILES.values(), *custom.values())
        ]
    )


def create_mastering_session(ctx: ToolContext, args: CreateMasteringInput) -> MasteringJob:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = masters.create(
            db,
            project,
            name=args.name,
            session=load_session(db, project, args.session_id) if args.session_id else None,
            render=load_render(db, project, args.render_id) if args.render_id else None,
            track=load_track(db, project, args.track_id) if args.track_id else None,
            profile=args.profile,
            reference_file=args.reference_file,
        )
        return job_result(db, project, masters.wait_for(db, item, args.wait_seconds))


def get_mastering_session(ctx: ToolContext, args: MasteringSessionInput) -> MasteringInfo:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        return mastering_info(db, _item(db, project, args.mastering_id))


def get_mastering_chain(ctx: ToolContext, args: MasteringSessionInput) -> ChainResult:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        return chain_result(_item(db, project, args.mastering_id))


def generate_mastering_chain(ctx: ToolContext, args: GenerateChainInput) -> ChainResult:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = masters.generate(
            db,
            project,
            _item(db, project, args.mastering_id),
            profile=args.profile,
            controls=args.controls,
            reference_file=args.reference_file,
            reference_options=args.reference_options,
            expected_revision=args.settings_revision,
        )
        return chain_result(item)


def update_mastering_effect(ctx: ToolContext, args: UpdateMasteringEffectInput) -> ChainResult:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = _item(db, project, args.mastering_id)
        return chain_result(
            masters.update_effect(db, item, args.effect_id, args.changes, args.settings_revision)
        )


def bypass_mastering_effect(ctx: ToolContext, args: BypassMasteringEffectInput) -> ChainResult:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = _item(db, project, args.mastering_id)
        changes = {"enabled": not args.bypassed}
        return chain_result(
            masters.update_effect(db, item, args.effect_id, changes, args.settings_revision)
        )


def remove_mastering_effect(ctx: ToolContext, args: RemoveMasteringEffectInput) -> ChainResult:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = _item(db, project, args.mastering_id)
        return chain_result(masters.remove_effect(db, item, args.effect_id, args.settings_revision))


def reorder_mastering_effects(ctx: ToolContext, args: ReorderMasteringInput) -> ChainResult:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = _item(db, project, args.mastering_id)
        return chain_result(masters.reorder(db, item, args.order, args.settings_revision))


def set_mastering_targets(ctx: ToolContext, args: MasteringTargetsInput) -> ChainResult:
    changes = {
        name: value
        for name in ("integrated_lufs", "true_peak_dbtp", "max_limiter_reduction_db")
        if (value := getattr(args, name)) is not None
    }
    if not changes:
        raise InvalidArgumentsError("Send at least one target to change")
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        item = _item(db, project, args.mastering_id)
        return chain_result(masters.set_targets(db, item, changes, args.settings_revision))


def render_master_preview(ctx: ToolContext, args: RenderMasterInput) -> MasteringJob:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        row = masters.create_candidate(
            db,
            _item(db, project, args.mastering_id),
            name=args.name,
            start_seconds=args.start_seconds,
            duration_seconds=args.duration_seconds,
            expected_revision=args.settings_revision,
        )
        return job_result(db, project, masters.wait_for(db, row, args.wait_seconds))


def evaluate_master(ctx: ToolContext, args: CandidateInput) -> MasterEvaluation:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        return evaluation(project, _candidate(db, project, args.candidate_id))


def compare_master_versions(ctx: ToolContext, args: CompareMastersInput) -> MasterComparison:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        b = _candidate(db, project, args.candidate_id)
        a = _candidate(db, project, args.other_candidate_id) if args.other_candidate_id else None
        masters.compare(b, a)  # refuses region previews and unfinished candidates
        before = compact(masters.candidate_report(a) if a else masters.report_of(b.mastering))
        after = compact(masters.candidate_report(b))

        def change(name: str) -> float | None:
            old, new = getattr(before, name), getattr(after, name)
            return None if old is None or new is None else round(new - old, 2)

        bands = {}
        for name, value in after.bands_db.items():
            old = before.bands_db.get(name)
            bands[name] = None if value is None or old is None else round(value - old, 1)
        return MasterComparison(
            project_id=project.id,
            a=a.name if a else "source",
            b=b.name,
            loudness_change_lu=change("integrated_lufs"),
            true_peak_change_db=round(after.true_peak_dbtp - before.true_peak_dbtp, 2),
            crest_factor_change_db=change("crest_factor_db"),
            loudness_range_change_lu=change("loudness_range_lu"),
            stereo_correlation_change=change("stereo_correlation"),
            band_changes_db=bands,
        )


def finalize_master(ctx: ToolContext, args: AcceptMasterInput) -> CandidateInfo:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        row = _candidate(db, project, args.candidate_id)
        return candidate_info(masters.finalize(db, row, accept_stale=args.accept_stale))


def export_master(ctx: ToolContext, args: ExportMasterInput) -> MasteringJob:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        row = masters.create_export(
            db,
            project,
            _candidate(db, project, args.candidate_id),
            file_format=args.format,
            sample_rate=args.sample_rate,
            bit_depth=args.bit_depth,
            file_name=args.file_name,
            accept_stale=args.accept_stale,
        )
        return job_result(db, project, masters.wait_for(db, row, args.wait_seconds))


def get_mastering_job(ctx: ToolContext, args: MasteringJobInput) -> MasteringJob:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        row = _job(db, project, args.job_id)
        return job_result(db, project, masters.wait_for(db, row, args.wait_seconds))


def cancel_mastering_job(ctx: ToolContext, args: CancelMasteringJobInput) -> MasteringJob:
    with ctx.db() as db, _errors():
        project = load_project(ctx, db, args.project_id)
        row = _job(db, project, args.job_id)
        if isinstance(row, MasteringSession):
            raise InvalidArgumentsError("Preparing a mastering session cannot be cancelled")
        masters.cancel(db, row)
        return job_result(db, project, row)


_EDIT = " Changes only the mastering settings; render_master_preview makes them audible."


def register(registry: ToolRegistry) -> None:
    """Add the mastering tools. Called once, by ``app.tools.studio.build_registry``."""

    def add(
        handler: Any,
        title: str,
        description: str,
        input_model: type[BaseModel],
        output_model: type[BaseModel],
        **hints: bool,
    ) -> None:
        registry.register(
            ToolSpec(
                name=handler.__name__,
                title=title,
                description=description,
                input_model=input_model,
                output_model=output_model,
                handler=handler,
                category="mastering",
                **hints,
            )
        )

    read = {"read_only": True, "idempotent": True}
    add(
        analyze_premaster,
        "Analyze a mix before mastering",
        "Measure a mix, render, or stereo track before mastering: loudness, true peak, "
        "dynamics, seven tonal bands, stereo, and warnings. Creates nothing.",
        MasterSourceInput,
        PremasterResult,
        **read,
    )
    add(
        analyze_master_reference,
        "Analyze a mastering reference",
        "Measure a reference track from references/ with the same report as analyze_premaster.",
        ReferenceInput,
        ReferenceReport,
        **read,
    )
    add(
        compare_master_reference,
        "Compare with a reference",
        "Compare the source or a finished candidate with a reference: loudness-matched tone, "
        "dynamics, stereo, and recommendations.",
        CompareReferenceInput,
        ReferenceDifference,
        **read,
    )
    add(
        list_mastering_profiles,
        "List mastering profiles",
        "List the mastering profiles with their targets, including the user's own.",
        m.NoInput,
        ProfileList,
        **read,
    )
    add(
        create_mastering_session,
        "Create a mastering session",
        "Start mastering one source: a session's mix, a full-length render, or a stereo track. "
        "Measures it and builds an adaptive chain for the profile. The source is never modified.",
        CreateMasteringInput,
        MasteringJob,
    )
    add(
        get_mastering_session,
        "Get a mastering session",
        "Get a mastering session: source measurements, settings revision, whether the mix "
        "changed since, and all candidates with their technical status.",
        MasteringSessionInput,
        MasteringInfo,
        **read,
    )
    add(
        generate_mastering_chain,
        "Generate the mastering chain",
        "Rebuild the chain from the measurements for a profile, musical controls, or a "
        "reference. Replaces manual chain edits." + _EDIT,
        GenerateChainInput,
        ChainResult,
    )
    add(
        get_mastering_chain,
        "Get the mastering chain",
        "Get targets and every effect of the mastering chain with id, settings, and reason.",
        MasteringSessionInput,
        ChainResult,
        **read,
    )
    add(
        update_mastering_effect,
        "Update a mastering effect",
        "Change parameters of one mastering effect by id." + _EDIT,
        UpdateMasteringEffectInput,
        ChainResult,
    )
    add(
        bypass_mastering_effect,
        "Bypass a mastering effect",
        "Bypass one mastering effect, or turn it back on with bypassed=false." + _EDIT,
        BypassMasteringEffectInput,
        ChainResult,
        idempotent=True,
    )
    add(
        remove_mastering_effect,
        "Remove a mastering effect",
        "Remove one effect from the mastering chain." + _EDIT,
        RemoveMasteringEffectInput,
        ChainResult,
    )
    add(
        reorder_mastering_effects,
        "Reorder the mastering chain",
        "Put the mastering effects in a new order; the final limiter stays last." + _EDIT,
        ReorderMasteringInput,
        ChainResult,
        idempotent=True,
    )
    add(
        set_mastering_targets,
        "Set mastering targets",
        "Set the loudness target, true-peak ceiling, or the limiter's allowed reduction." + _EDIT,
        MasteringTargetsInput,
        ChainResult,
        idempotent=True,
    )
    add(
        render_master_preview,
        "Render a master",
        "Render the current mastering settings as a new candidate and evaluate it. Loudness is "
        "corrected inside this call (at most 3 passes), so do not repeat it to get closer.",
        RenderMasterInput,
        MasteringJob,
    )
    add(
        evaluate_master,
        "Evaluate a master",
        "Get the technical checks of a finished candidate with before and after measurements.",
        CandidateInput,
        MasterEvaluation,
        **read,
    )
    add(
        compare_master_versions,
        "Compare master versions",
        "Compare a candidate with another one, or with the unmastered source, as b minus a.",
        CompareMastersInput,
        MasterComparison,
        **read,
    )
    add(
        finalize_master,
        "Finalize a master",
        "Mark a candidate as the final master. Only after the user listened and chose it.",
        AcceptMasterInput,
        CandidateInfo,
        idempotent=True,
    )
    add(
        export_master,
        "Export a master",
        "Write a candidate to a new WAV, FLAC, or MP3 file in exports/ and verify the file. "
        "Only when the user asked for a file. Never overwrites.",
        ExportMasterInput,
        MasteringJob,
    )
    add(
        get_mastering_job,
        "Get a mastering job",
        "Get the state of a mastering job (session, candidate, or export) by job_id.",
        MasteringJobInput,
        MasteringJob,
        **read,
    )
    add(
        cancel_mastering_job,
        "Cancel a mastering job",
        "Stop a candidate render or an export that is queued or running.",
        CancelMasteringJobInput,
        MasteringJob,
        idempotent=True,
    )
