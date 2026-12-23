"""The studio tools: what an agent may read and change in a mixing project.

Handlers are thin: they check the project scope, load rows, and call ``app.services``
and ``app.audio``. There is no DSP here. Every change takes the session revision the
caller last read and returns the new one.

What is deliberately missing: deleting projects, tracks, renders, or files; importing
from arbitrary paths; and running commands. Agents can change mixer settings and effect
chains (which never touch the original audio), analyze, and write new renders.
"""

from dataclasses import replace
from typing import Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.audio import analysis
from app.audio.automation import LevelChange, parse_automation
from app.audio.effects import (
    ChorusEffect,
    CompressorEffect,
    DeEsserEffect,
    DelayEffect,
    Effect,
    GateEffect,
    HighPassEffect,
    LimiterEffect,
    LowPassEffect,
    MultibandEffect,
    ParametricEQEffect,
    ReverbEffect,
    SaturationEffect,
    SidechainEffect,
    StereoWidthEffect,
    parse_chain,
)
from app.audio.io import AudioFormat, WriteFormat
from app.audio.routing import Bus, dump, parse_sends
from app.models import AudioSession, Project, Render, Track
from app.schemas.audio import MasterBus, RenderCreate, RenderKind, RenderStatus
from app.schemas.project import ProjectSettings
from app.services import buses, chains, mastering, references, renders, structure, tracks, workspace
from app.tools import mastering as mastering_tools
from app.tools import models as m
from app.tools.loading import (
    load_project,
    load_render,
    load_session,
    load_track,
    service_errors,
)
from app.tools.registry import (
    InvalidArgumentsError,
    NotFoundError,
    ToolCategory,
    ToolContext,
    ToolRegistry,
    ToolSpec,
)

RECENT_RENDERS = 5


def load_target(db: Session, project: Project, target: m.EffectTarget) -> chains.ChainTarget:
    if target.track_id is not None:
        return load_track(db, project, target.track_id)
    assert target.session_id is not None
    session = load_session(db, project, target.session_id)
    if target.bus_id is not None:
        buses.find(session, target.bus_id)
        return chains.BusTarget(session, target.bus_id)
    return session


# Shaping output


def track_info(track: Track) -> m.TrackInfo:
    return m.TrackInfo(
        id=track.id,
        session_id=track.session_id,
        position=track.position,
        name=track.name,
        role=track.role,
        source_filename=track.source_filename,
        format=cast(AudioFormat, track.format),
        sample_rate=track.sample_rate,
        channels=track.channels,
        bit_depth=track.bit_depth,
        duration_seconds=track.duration_seconds,
        start_offset_seconds=track.start_offset_seconds,
        gain_db=track.gain_db,
        pan=track.pan,
        mute=track.mute,
        solo=track.solo,
        effects=parse_chain(track.effects),
        output_bus=track.output_bus,
        sends=parse_sends(track.sends),
        automation=parse_automation(track.automation),
        analyzed=track.analysis is not None,
    )


def render_info(project: Project, render: Render) -> m.RenderInfo:
    path = renders.render_file(project, render)
    relative = None
    if path is not None and render.status == "done":
        relative = path.relative_to(workspace.workspace_path(project)).as_posix()
    return m.RenderInfo(
        id=render.id,
        session_id=render.session_id,
        kind=cast(RenderKind, render.kind),
        status=cast(RenderStatus, render.status),
        format=cast(WriteFormat, render.format),
        sample_rate=render.sample_rate,
        bit_depth=render.bit_depth,
        channels=render.channels,
        start_seconds=render.start_seconds,
        duration_seconds=render.duration_seconds,
        tail_seconds=render.tail_seconds,
        session_revision=render.session_revision,
        file=relative,
        error=render.error,
        created_at=render.created_at,
        finished_at=render.finished_at,
    )


def project_settings(project: Project) -> ProjectSettings:
    return ProjectSettings.model_validate(project.settings or {})


def render_result(project: Project, render: Render) -> m.RenderResult:
    report = analysis.AnalysisReport.model_validate(render.analysis) if render.analysis else None
    return m.RenderResult(
        project_id=project.id,
        finished=render.status in ("done", "failed"),
        render=render_info(project, render),
        analysis=report,
        mastering=(
            mastering.mastering_metrics(report, project_settings(project)) if report else None
        ),
    )


# Read tools


def list_projects(ctx: ToolContext, _: m.NoInput) -> m.ProjectList:
    with ctx.db() as db:
        query = select(Project).options(
            selectinload(Project.sessions).selectinload(AudioSession.tracks)
        )
        if ctx.scope.project_ids is not None:
            query = query.where(Project.id.in_(ctx.scope.project_ids))
        rows = db.scalars(query.order_by(Project.updated_at.desc())).all()
        return m.ProjectList(
            projects=[
                m.ProjectSummary(
                    id=project.id,
                    name=project.name,
                    description=project.description,
                    settings=project_settings(project),
                    sessions=[
                        m.SessionSummary(
                            id=s.id,
                            name=s.name,
                            revision=s.revision,
                            sample_rate=s.sample_rate,
                            bit_depth=s.bit_depth,
                            tempo_bpm=s.tempo_bpm,
                            track_count=len(s.tracks),
                        )
                        for s in project.sessions
                    ],
                )
                for project in rows
            ]
        )


def get_session(ctx: ToolContext, args: m.SessionInput) -> m.SessionDetail:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        recent = [renders.refresh_status(db, r) for r in session.renders[:RECENT_RENDERS]]
        return m.SessionDetail(
            project_id=project.id,
            project_name=project.name,
            id=session.id,
            name=session.name,
            revision=session.revision,
            sample_rate=session.sample_rate,
            bit_depth=session.bit_depth,
            tempo_bpm=session.tempo_bpm,
            master=MasterBus(
                gain_db=session.master_gain_db, effects=parse_chain(session.master_effects)
            ),
            buses=buses.list_buses(session),
            tracks=[track_info(track) for track in session.tracks],
            references=references.list_references(project),
            recent_renders=[render_info(project, r) for r in recent],
        )


def list_tracks(ctx: ToolContext, args: m.SessionInput) -> m.TrackList:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        return m.TrackList(
            project_id=project.id,
            session_id=session.id,
            revision=session.revision,
            tracks=[track_info(track) for track in session.tracks],
        )


def get_track_details(ctx: ToolContext, args: m.TrackDetailsInput) -> m.TrackDetails:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        track = load_track(db, project, args.track_id)
        return m.TrackDetails(
            project_id=project.id,
            session_id=track.session_id,
            revision=track.session.revision,
            track=track_info(track),
            analysis=analysis.AnalysisReport.model_validate(track.analysis)
            if track.analysis
            else None,
        )


def analyze_track(ctx: ToolContext, args: m.AnalyzeTrackInput) -> m.TrackAnalysis:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        track = load_track(db, project, args.track_id)
        report = tracks.analyze_track(
            db, project, track, processed=args.processed, refresh=args.refresh
        )
        return m.TrackAnalysis(
            project_id=project.id, track_id=track.id, processed=args.processed, analysis=report
        )


def _mix_report(
    project: Project, session: AudioSession, start: float, duration: float | None
) -> analysis.AnalysisReport:
    audio, rate = renders.mix_down(project, session, start_seconds=start, duration_seconds=duration)
    return analysis.analyze(audio, rate)


def analyze_mix(ctx: ToolContext, args: m.AnalyzeMixInput) -> m.MixAnalysis:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        report = _mix_report(project, session, args.start_seconds, args.duration_seconds)
        return m.MixAnalysis(
            project_id=project.id,
            session_id=session.id,
            revision=session.revision,
            analysis=report,
        )


def analyze_structure(ctx: ToolContext, args: m.SessionInput) -> m.StructureResult:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        estimate = structure.analyze(project, session)
        return m.StructureResult(
            project_id=project.id,
            session_id=session.id,
            tempo=estimate.tempo,
            key=estimate.key,
            sections=structure.sections(session, estimate),
            sections_named_by_user=bool(session.sections),
        )


def analyze_reference(ctx: ToolContext, args: m.AnalyzeReferenceInput) -> m.ReferenceAnalysis:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        report = references.analyze_reference(project, args.file_name)
        return m.ReferenceAnalysis(project_id=project.id, file_name=args.file_name, analysis=report)


def detect_frequency_masking(ctx: ToolContext, args: m.MaskingInput) -> m.MaskingResult:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        report = tracks.session_masking(project, session, processed=args.processed)
        return m.MaskingResult(
            project_id=project.id,
            session_id=session.id,
            revision=session.revision,
            processed=args.processed,
            masking=report,
        )


# Mixer changes


def _change_track(
    ctx: ToolContext, args: m.TrackChangeBase, changes: dict[str, object]
) -> m.TrackChange:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        track = load_track(db, project, args.track_id)
        tracks.update_track(db, project, track, changes, expected_revision=args.expected_revision)
        return m.TrackChange(
            project_id=project.id,
            session_id=track.session_id,
            revision=track.session.revision,
            track=track_info(track),
        )


def set_track_gain(ctx: ToolContext, args: m.SetGainInput) -> m.TrackChange:
    return _change_track(ctx, args, {"gain_db": args.gain_db})


def set_track_pan(ctx: ToolContext, args: m.SetPanInput) -> m.TrackChange:
    return _change_track(ctx, args, {"pan": args.pan})


def set_track_mute(ctx: ToolContext, args: m.SetMuteInput) -> m.TrackChange:
    return _change_track(ctx, args, {"mute": args.mute})


def set_track_solo(ctx: ToolContext, args: m.SetSoloInput) -> m.TrackChange:
    return _change_track(ctx, args, {"solo": args.solo})


def set_section_level(ctx: ToolContext, args: m.SetSectionLevelInput) -> m.SectionLevelChange:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        for track_id in args.track_ids:
            load_track(db, project, track_id)
        start, end = args.start_seconds, args.end_seconds
        if args.section is not None:
            sections = structure.sections(session, structure.cached(project, session))
            named = {section.name.casefold(): section for section in sections}
            found = named.get(args.section.strip().casefold())
            if found is None:
                known = ", ".join(section.name for section in sections)
                raise NotFoundError(
                    f"No section is called {args.section!r}. "
                    + (f"Sections: {known}" if known else "Call analyze_structure first"),
                )
            start, end = found.start_seconds, found.end_seconds
        assert start is not None and end is not None
        change = LevelChange(
            start_seconds=start,
            end_seconds=end,
            gain_db=args.gain_db,
            fade_seconds=args.fade_seconds,
        )
        tracks.set_levels(
            db, project, session, args.track_ids, change, expected_revision=args.expected_revision
        )
        return m.SectionLevelChange(
            project_id=project.id,
            session_id=session.id,
            revision=session.revision,
            start_seconds=start,
            end_seconds=end,
            gain_db=args.gain_db,
            tracks=[
                m.TrackLevels(
                    id=track.id, name=track.name, automation=parse_automation(track.automation)
                )
                for track in session.tracks
                if track.id in args.track_ids
            ],
        )


def set_track_output(ctx: ToolContext, args: m.SetTrackOutputInput) -> m.TrackChange:
    with ctx.db() as db, service_errors():
        track = load_track(db, load_project(ctx, db, args.project_id), args.track_id)
        sends = parse_sends(track.sends)
    # A track feeds a bus once: going through it replaces a send to it.
    kept = dump(send for send in sends if send.bus != args.bus_id)
    return _change_track(ctx, args, {"output_bus": args.bus_id, "sends": kept})


def set_track_send(ctx: ToolContext, args: m.SetTrackSendInput) -> m.TrackChange:
    with ctx.db() as db, service_errors():
        track = load_track(db, load_project(ctx, db, args.project_id), args.track_id)
        others = [send for send in dump(parse_sends(track.sends)) if send["bus"] != args.bus_id]
    if not args.remove:
        others.append({"bus": args.bus_id, "level_db": args.level_db})
    return _change_track(ctx, args, {"sends": others})


# Buses


def _bus_change(
    project: Project, session: AudioSession, action: str, bus: Bus, revision: int
) -> m.BusChange:
    return m.BusChange(
        project_id=project.id,
        session_id=session.id,
        revision=revision,
        action=cast(Any, action),
        bus=bus,
        track_ids=[track.id for track in session.tracks if track.output_bus == bus.id],
    )


def create_bus(ctx: ToolContext, args: m.CreateBusInput) -> m.BusChange:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        bus, revision = buses.create(
            db,
            project,
            session,
            name=args.name,
            track_ids=args.track_ids,
            expected_revision=args.expected_revision,
        )
        return _bus_change(project, session, "created", bus, revision)


def update_bus(ctx: ToolContext, args: m.UpdateBusInput) -> m.BusChange:
    changes = args.model_dump(include={"name", "gain_db", "mute"}, exclude_none=True)
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        bus, revision = buses.update(
            db, project, session, args.bus_id, changes, expected_revision=args.expected_revision
        )
        return _bus_change(project, session, "updated", bus, revision)


def remove_bus(ctx: ToolContext, args: m.RemoveBusInput) -> m.BusChange:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        session = load_session(db, project, args.session_id)
        bus, revision = buses.delete(
            db, project, session, args.bus_id, expected_revision=args.expected_revision
        )
        return _bus_change(project, session, "removed", bus, revision)


# Effect chains


def _effect_change(
    project: Project,
    target: chains.ChainTarget,
    revision: int,
    index: int,
    action: str,
    effect: Effect,
) -> m.EffectChange:
    session = chains.session_of(target)
    return m.EffectChange(
        project_id=project.id,
        session_id=session.id,
        revision=revision,
        target=(
            "track"
            if isinstance(target, Track)
            else "bus"
            if isinstance(target, chains.BusTarget)
            else "master"
        ),
        track_id=target.id if isinstance(target, Track) else None,
        bus_id=target.bus_id if isinstance(target, chains.BusTarget) else None,
        index=index,
        action=cast(Any, action),
        effect=effect,
        chain=chains.get_chain(target),
    )


def _apply(effect_model: type[Effect]) -> Any:
    target_fields = set(m.ApplyEffectBase.model_fields)

    def handler(ctx: ToolContext, args: m.ApplyEffectBase) -> m.EffectChange:
        settings = args.model_dump(exclude=target_fields)
        with ctx.db() as db, service_errors():
            effect = effect_model.model_validate(settings)
            project = load_project(ctx, db, args.project_id)
            target = load_target(db, project, args)
            index, revision = chains.add_effect(
                db,
                project,
                target,
                effect,
                position=args.position,
                expected_revision=args.expected_revision,
            )
            return _effect_change(project, target, revision, index, "added", effect)

    return handler


def apply_sidechain(ctx: ToolContext, args: m.ApplySidechainInput) -> m.EffectChange:
    settings = args.model_dump(
        exclude={"project_id", "expected_revision", "track_id", "source_track_id"}
    )
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        track = load_track(db, project, args.track_id)
        source = load_track(db, project, args.source_track_id)
        effect = SidechainEffect(source=source.stored_filename, **settings)
        index, revision = chains.add_effect(
            db, project, track, effect, expected_revision=args.expected_revision
        )
        return _effect_change(project, track, revision, index, "added", effect)


def update_effect(ctx: ToolContext, args: m.UpdateEffectInput) -> m.EffectChange:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        target = load_target(db, project, args)
        effect, revision = chains.update_effect(
            db,
            project,
            target,
            args.index,
            args.changes,
            expected_type=args.effect_type,
            expected_revision=args.expected_revision,
        )
        return _effect_change(project, target, revision, args.index, "updated", effect)


def remove_effect(ctx: ToolContext, args: m.RemoveEffectInput) -> m.EffectChange:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        target = load_target(db, project, args)
        effect, revision = chains.remove_effect(
            db,
            project,
            target,
            args.index,
            expected_type=args.effect_type,
            expected_revision=args.expected_revision,
        )
        return _effect_change(project, target, revision, args.index, "removed", effect)


# Renders


def _queue_render(
    ctx: ToolContext,
    project_id: str,
    session_id: int,
    options: RenderCreate,
    expected_revision: int | None,
    wait_seconds: float,
) -> m.RenderResult:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, project_id)
        session = load_session(db, project, session_id)
        render = renders.create_render(
            db, project, session, options, expected_revision=expected_revision
        )
        render = renders.wait_for(db, render, wait_seconds)
        return render_result(project, render)


def render_preview(ctx: ToolContext, args: m.RenderPreviewInput) -> m.RenderResult:
    options = RenderCreate(
        kind="preview",
        format=args.format,
        start_seconds=args.start_seconds,
        duration_seconds=args.duration_seconds,
    )
    return _queue_render(
        ctx, args.project_id, args.session_id, options, args.expected_revision, args.wait_seconds
    )


def export_audio(ctx: ToolContext, args: m.ExportAudioInput) -> m.RenderResult:
    options = RenderCreate(
        kind="export",
        format=args.format,
        sample_rate=args.sample_rate,
        bit_depth=args.bit_depth,
        channels=args.channels,
        start_seconds=args.start_seconds,
        duration_seconds=args.duration_seconds,
        tail_seconds=args.tail_seconds,
    )
    return _queue_render(
        ctx, args.project_id, args.session_id, options, args.expected_revision, args.wait_seconds
    )


def get_render(ctx: ToolContext, args: m.GetRenderInput) -> m.RenderResult:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        render = load_render(db, project, args.render_id)
        render = renders.wait_for(db, render, args.wait_seconds)
        return render_result(project, render)


def cancel_render(ctx: ToolContext, args: m.CancelRenderInput) -> m.RenderResult:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        render = load_render(db, project, args.render_id)
        renders.cancel_render(db, render)
        return render_result(project, render)


# Comparison and mastering


def _source_report(
    db: Session, project: Project, source: Any
) -> tuple[str, analysis.AnalysisReport]:
    match source:
        case m.RenderSource():
            render = load_render(db, project, source.render_id)
            if render.status != "done" or render.analysis is None:
                raise InvalidArgumentsError(
                    f"Render {render.id} has not finished (it is {render.status})"
                )
            return (
                f"{render.kind} render {render.id[:8]}",
                analysis.AnalysisReport.model_validate(render.analysis),
            )
        case m.TrackSource():
            track = load_track(db, project, source.track_id)
            report = tracks.analyze_track(db, project, track, processed=source.processed)
            label = "processed" if source.processed else "original"
            return f"track {track.name!r} ({label})", report
        case m.ReferenceSource():
            return (
                f"reference {source.file_name!r}",
                references.analyze_reference(project, source.file_name),
            )
        case m.MixSource():
            session = load_session(db, project, source.session_id)
            report = _mix_report(project, session, source.start_seconds, source.duration_seconds)
            return f"live mix of {session.name!r} (revision {session.revision})", report
    raise InvalidArgumentsError("Unknown audio source")  # pragma: no cover


def compare_audio_versions(ctx: ToolContext, args: m.CompareInput) -> m.ComparisonResult:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        label_a, report_a = _source_report(db, project, args.a)
        label_b, report_b = _source_report(db, project, args.b)
        return m.ComparisonResult(
            project_id=project.id,
            a=label_a,
            b=label_b,
            comparison=analysis.compare(report_a, report_b),
        )


def get_mastering_metrics(ctx: ToolContext, args: m.MasteringInput) -> m.MasteringResult:
    with ctx.db() as db, service_errors():
        project = load_project(ctx, db, args.project_id)
        label, report = _source_report(db, project, args.source)
        return m.MasteringResult(
            project_id=project.id,
            source=label,
            metrics=mastering.mastering_metrics(report, project_settings(project)),
        )


# The registry

_CHANGE_NOTE = (
    " Pass expected_revision (the session revision you last read); the result carries the "
    "new revision. Original audio files are never modified."
)
_EFFECT_TARGET_NOTE = (
    " Set track_id for a track's chain, or session_id for that session's master bus "
    "(add bus_id for one of its buses)."
)


# Everything not named here changes a track or a chain ("mixing"). The same effect tools
# work on the master bus, so mastering is a target, not a second set of tools.
CATEGORIES: dict[str, ToolCategory] = {
    "list_projects": "project",
    "get_session": "project",
    "list_tracks": "project",
    "get_track_details": "project",
    "analyze_track": "analysis",
    "analyze_mix": "analysis",
    "analyze_structure": "analysis",
    "analyze_reference": "analysis",
    "detect_frequency_masking": "analysis",
    "get_mastering_metrics": "mastering",
    "apply_limiter": "mastering",
    "render_preview": "rendering",
    "get_render": "rendering",
    "cancel_render": "rendering",
    "compare_audio_versions": "rendering",
    "export_audio": "rendering",
}


def build_registry() -> ToolRegistry:
    registry = ToolRegistry()

    def add(spec: ToolSpec[Any, Any]) -> None:
        registry.register(replace(spec, category=CATEGORIES.get(spec.name, "mixing")))

    add(
        ToolSpec(
            name="list_projects",
            title="List projects",
            description="List the mixing projects this server may use, with their settings "
            "(loudness target, true-peak ceiling) and audio sessions (ids and revisions).",
            input_model=m.NoInput,
            output_model=m.ProjectList,
            handler=list_projects,
            read_only=True,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="get_session",
            title="Get session",
            description="Get one audio session: its revision, master bus, every track with its "
            "mixer settings and effect chain, reference files, and recent renders. Read this "
            "before changing anything.",
            input_model=m.SessionInput,
            output_model=m.SessionDetail,
            handler=get_session,
            read_only=True,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="list_tracks",
            title="List tracks",
            description="List a session's tracks in mixer order with gain, pan, mute, solo, "
            "start offset, and effect chain (indexes start at 0), plus the session revision.",
            input_model=m.SessionInput,
            output_model=m.TrackList,
            handler=list_tracks,
            read_only=True,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="get_track_details",
            title="Get track details",
            description="Get one track: mixer settings, the full effect chain with every "
            "parameter, and its cached measurements if it was analyzed before.",
            input_model=m.TrackDetailsInput,
            output_model=m.TrackDetails,
            handler=get_track_details,
            read_only=True,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="analyze_track",
            title="Analyze track",
            description="Measure one track: loudness (LUFS, LRA), peaks and true peak, "
            "dynamics, 1/3-octave spectrum, clipping, stereo image, and silence. Analyzes the "
            "untouched original by default, or with processed=true the track after its chain.",
            input_model=m.AnalyzeTrackInput,
            output_model=m.TrackAnalysis,
            handler=analyze_track,
            read_only=True,
        )
    )
    add(
        ToolSpec(
            name="analyze_mix",
            title="Analyze mix",
            description="Mix the session in memory with its current settings (nothing is "
            "written) and measure the result like analyze_track.",
            input_model=m.AnalyzeMixInput,
            output_model=m.MixAnalysis,
            handler=analyze_mix,
            read_only=True,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="analyze_structure",
            title="Analyze song structure",
            description="Estimate the song's tempo, key, and sections (start and end in "
            "seconds). Estimates can be wrong: tempo by a factor of two, and a relative key.",
            input_model=m.SessionInput,
            output_model=m.StructureResult,
            handler=analyze_structure,
            read_only=True,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="analyze_reference",
            title="Analyze reference",
            description="Measure a reference track from the project's references/ folder (file "
            "names are listed by get_session).",
            input_model=m.AnalyzeReferenceInput,
            output_model=m.ReferenceAnalysis,
            handler=analyze_reference,
            read_only=True,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="detect_frequency_masking",
            title="Detect frequency masking",
            description="Find frequency bands where audible tracks compete, pair by pair, with "
            "how much and how often they overlap. Useful before EQ moves.",
            input_model=m.MaskingInput,
            output_model=m.MaskingResult,
            handler=detect_frequency_masking,
            read_only=True,
            idempotent=True,
        )
    )
    for name, title, model, handler, what in (
        ("set_track_gain", "Set track gain", m.SetGainInput, set_track_gain, "fader gain in dB"),
        ("set_track_pan", "Set track pan", m.SetPanInput, set_track_pan, "pan position"),
        ("set_track_mute", "Mute or unmute track", m.SetMuteInput, set_track_mute, "mute"),
        ("set_track_solo", "Solo or unsolo track", m.SetSoloInput, set_track_solo, "solo"),
    ):
        add(
            ToolSpec(
                name=name,
                title=title,
                description=f"Set a track's {what}." + _CHANGE_NOTE,
                input_model=model,
                output_model=m.TrackChange,
                handler=handler,
                idempotent=True,
            )
        )
    for name, title, bus_input, bus_output, bus_handler, what in (
        (
            "set_section_level",
            "Set section level",
            m.SetSectionLevelInput,
            m.SectionLevelChange,
            set_section_level,
            "Make tracks louder or softer in one part of the song only (level automation), by "
            "section name or by time.",
        ),
        (
            "create_bus",
            "Create bus",
            m.CreateBusInput,
            m.BusChange,
            create_bus,
            "Create a bus: a group that tracks go through (track_ids), or an effect bus that "
            "tracks send to, such as a shared reverb. Add effects to it with session_id and "
            "bus_id.",
        ),
        (
            "update_bus",
            "Update bus",
            m.UpdateBusInput,
            m.BusChange,
            update_bus,
            "Change a bus's fader, mute, or name.",
        ),
        (
            "remove_bus",
            "Remove bus",
            m.RemoveBusInput,
            m.BusChange,
            remove_bus,
            "Remove a bus. Its tracks go to the master and sends to it are removed.",
        ),
        (
            "set_track_output",
            "Set track output",
            m.SetTrackOutputInput,
            m.TrackChange,
            set_track_output,
            "Route a track through a bus, or straight to the master.",
        ),
        (
            "set_track_send",
            "Set track send",
            m.SetTrackSendInput,
            m.TrackChange,
            set_track_send,
            "Send a copy of a track, after its fader and pan, to a bus.",
        ),
    ):
        add(
            ToolSpec(
                name=name,
                title=title,
                description=what + _CHANGE_NOTE,
                input_model=cast(Any, bus_input),
                output_model=cast(Any, bus_output),
                handler=cast(Any, bus_handler),
                idempotent=name not in ("create_bus", "remove_bus"),
            )
        )
    effect_inputs: tuple[tuple[str, str, type[m.ApplyEffectBase], type[Any], str], ...] = (
        (
            "apply_eq",
            "Apply EQ",
            m.ApplyEQInput,
            ParametricEQEffect,
            "a parametric EQ (peak and shelf bands)",
        ),
        (
            "apply_compression",
            "Apply compression",
            m.ApplyCompressionInput,
            CompressorEffect,
            "a compressor",
        ),
        (
            "apply_limiter",
            "Apply limiter",
            m.ApplyLimiterInput,
            LimiterEffect,
            "a look-ahead true-peak limiter (usually last on the master bus)",
        ),
        ("apply_reverb", "Apply reverb", m.ApplyReverbInput, ReverbEffect, "a reverb"),
        (
            "apply_highpass",
            "Apply high-pass filter",
            m.ApplyHighPassInput,
            HighPassEffect,
            "a high-pass filter (removes rumble and low end below frequency_hz)",
        ),
        (
            "apply_lowpass",
            "Apply low-pass filter",
            m.ApplyLowPassInput,
            LowPassEffect,
            "a low-pass filter (removes highs above frequency_hz)",
        ),
        (
            "apply_saturation",
            "Apply saturation",
            m.ApplySaturationInput,
            SaturationEffect,
            "soft saturation (adds harmonics and rounds peaks)",
        ),
        (
            "apply_stereo_width",
            "Apply stereo width",
            m.ApplyStereoWidthInput,
            StereoWidthEffect,
            "a stereo width control (stereo tracks only; a mono track stays mono)",
        ),
        (
            "apply_deesser",
            "Apply de-esser",
            m.ApplyDeEsserInput,
            DeEsserEffect,
            "a de-esser (turns the high band down only while it is loud)",
        ),
        (
            "apply_gate",
            "Apply gate",
            m.ApplyGateInput,
            GateEffect,
            "a gate (turns the track down while it is quiet, against bleed and noise)",
        ),
        (
            "apply_delay",
            "Apply delay",
            m.ApplyDelayInput,
            DelayEffect,
            "a delay (echoes with feedback)",
        ),
        (
            "apply_chorus",
            "Apply chorus",
            m.ApplyChorusInput,
            ChorusEffect,
            "a chorus (thickens and spreads the sound)",
        ),
        (
            "apply_multiband",
            "Apply multiband compression",
            m.ApplyMultibandInput,
            MultibandEffect,
            "a three-band compressor with a level for lows, mids, and highs",
        ),
    )
    for name, title, effect_input, effect, what in effect_inputs:
        add(
            ToolSpec(
                name=name,
                title=title,
                description=f"Add {what} to an effect chain, at the end or at position."
                + _EFFECT_TARGET_NOTE
                + _CHANGE_NOTE,
                input_model=effect_input,
                output_model=m.EffectChange,
                handler=_apply(cast(type[Effect], effect)),
            )
        )
    add(
        ToolSpec(
            name="apply_sidechain",
            title="Apply sidechain",
            description="Turn track_id down while source_track_id plays, for example the bass "
            "under the kick. Works on tracks only." + _CHANGE_NOTE,
            input_model=m.ApplySidechainInput,
            output_model=m.EffectChange,
            handler=apply_sidechain,
        )
    )
    add(
        ToolSpec(
            name="update_effect",
            title="Update effect",
            description="Change settings of the effect at index in a chain, such as a "
            "compressor's threshold, or enabled=false to bypass it. Values are validated "
            "against the effect's ranges." + _EFFECT_TARGET_NOTE + _CHANGE_NOTE,
            input_model=m.UpdateEffectInput,
            output_model=m.EffectChange,
            handler=update_effect,
        )
    )
    add(
        ToolSpec(
            name="remove_effect",
            title="Remove effect",
            description="Remove the effect at index from a chain. Only the setting is removed; "
            "no audio file is touched." + _EFFECT_TARGET_NOTE + _CHANGE_NOTE,
            input_model=m.RemoveEffectInput,
            output_model=m.EffectChange,
            handler=remove_effect,
        )
    )
    add(
        ToolSpec(
            name="render_preview",
            title="Render preview",
            description="Render a short excerpt of the mix (default 30 s) to the project's "
            "previews/ folder and return its analysis and mastering metrics. Waits up to "
            "wait_seconds; if it is still running, poll get_render.",
            input_model=m.RenderPreviewInput,
            output_model=m.RenderResult,
            handler=render_preview,
        )
    )
    add(
        ToolSpec(
            name="get_render",
            title="Get render",
            description="Get a render's status, workspace file, analysis, and mastering metrics; "
            "optionally wait for it to finish.",
            input_model=m.GetRenderInput,
            output_model=m.RenderResult,
            handler=get_render,
            read_only=True,
        )
    )
    add(
        ToolSpec(
            name="cancel_render",
            title="Cancel render",
            description="Stop a render that is queued or running. A finished render is kept.",
            input_model=m.CancelRenderInput,
            output_model=m.RenderResult,
            handler=cancel_render,
            idempotent=True,
        )
    )
    add(
        ToolSpec(
            name="compare_audio_versions",
            title="Compare audio versions",
            description="Compare two versions (renders, tracks, references, or the live mix): "
            "loudness, peaks, dynamics, stereo, and loudness-matched spectral differences, as "
            "b minus a.",
            input_model=m.CompareInput,
            output_model=m.ComparisonResult,
            handler=compare_audio_versions,
            read_only=True,
        )
    )
    add(
        ToolSpec(
            name="get_mastering_metrics",
            title="Get mastering metrics",
            description="Check a render or the live mix against the project's loudness target "
            "and true-peak ceiling: integrated LUFS, true peak, LRA, PLR, PSR, clipping, with "
            "notes on what to change.",
            input_model=m.MasteringInput,
            output_model=m.MasteringResult,
            handler=get_mastering_metrics,
            read_only=True,
        )
    )
    add(
        ToolSpec(
            name="export_audio",
            title="Export audio",
            description="Render the full mix to a new file in the project's exports/ folder "
            "(never overwrites). Requires expected_revision so the export matches the settings "
            "you reviewed. Waits up to wait_seconds; if still running, poll get_render.",
            input_model=m.ExportAudioInput,
            output_model=m.RenderResult,
            handler=export_audio,
        )
    )
    mastering_tools.register(registry)
    return registry


REGISTRY = build_registry()
