import { type ReactNode, useEffect, useState } from "react";
import { useParams, useSearchParams } from "react-router";

import { ApiError, errorMessage } from "../api/client";
import type { AudioSession, Bus, MasterBus, ProjectDetail, Render, Track } from "../api/types";
import {
  sameSession,
  useSessionPlayback,
  usePlaybackController,
  usePlaybackState,
} from "../audio/playback";
import { Measurements, type MeasuredVersion } from "../components/mastering/Measurements";
import { MasterWorkspace } from "../components/mastering/MasterWorkspace";
import { MasterBusPanel } from "../components/mastering/MasterBusPanel";
import { NewMasterDialog } from "../components/mastering/NewMasterDialog";
import { useLoudnessMatch } from "../components/mastering/useLoudnessMatch";
import { VersionCompare } from "../components/mastering/VersionCompare";
import { VersionHistory } from "../components/mastering/VersionHistory";
import {
  MIX_KEY,
  type Side,
  type VersionKey,
  type VersionOption,
  analysisOf,
  isActiveRender,
  isComparable,
  loudnessMatch,
  playingKey,
  sessionLength,
  toPlaybackVersion,
} from "../components/mastering/versions";
import { EmptyState, ErrorMessage, Loading } from "../components/Status";
import { Button, ButtonLink } from "../components/ui/Button";
import { Icon } from "../components/ui/Icon";
import { SegmentedControl } from "../components/ui/Tabs";
import { useCreateMastering, useMasterings } from "../hooks/useMastering";
import { useProject } from "../hooks/useProjects";
import { useBuses, useCreateRender, useMaster, useRenders, useTracks } from "../hooks/useStudio";

const NO_RENDERS: Render[] = [];

export function MasteringPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId);

  if (project.isPending) {
    return (
      <div className="mastering mastering-centered">
        <title>Mastering | Mixsmith</title>
        <Loading label="Opening project" />
      </div>
    );
  }
  if (project.isError) {
    if (project.error instanceof ApiError && project.error.status === 404) {
      return (
        <div className="mastering mastering-centered">
          <title>Project not found | Mixsmith</title>
          <section className="card narrow-card">
            <h1>Project not found</h1>
            <p className="muted">It may have been deleted.</p>
            <ButtonLink to="/projects" variant="primary" icon="chevron-left">
              Back to projects
            </ButtonLink>
          </section>
        </div>
      );
    }
    return (
      <div className="mastering mastering-centered">
        <title>Mastering | Mixsmith</title>
        <ErrorMessage message={errorMessage(project.error)} onRetry={project.refetch} />
      </div>
    );
  }
  return <ProjectMastering key={project.data.id} project={project.data} />;
}

function ProjectMastering({ project }: { project: ProjectDetail }) {
  const playback = usePlaybackState();
  // Start on the session that is already playing, so playback carries on uninterrupted.
  const [sessionId, setSessionId] = useState(() =>
    playback.session?.projectId === project.id &&
    project.sessions.some((s) => s.id === playback.session?.sessionId)
      ? playback.session.sessionId
      : project.sessions[0]?.id,
  );
  const session = project.sessions.find((s) => s.id === sessionId);

  if (!session) {
    return (
      <div className="mastering mastering-centered">
        <title>{`Mastering · ${project.name} | Mixsmith`}</title>
        <ErrorMessage message="This project has no sessions." />
      </div>
    );
  }
  return (
    <SessionLoader
      key={session.id}
      project={project}
      session={session}
      onSessionChange={setSessionId}
    />
  );
}

interface SessionProps {
  project: ProjectDetail;
  session: AudioSession;
  onSessionChange: (id: number) => void;
}

function SessionLoader(props: SessionProps) {
  const { project, session } = props;
  const tracks = useTracks(project.id, session.id);
  const master = useMaster(project.id, session.id);
  const buses = useBuses(project.id, session.id);
  const failed = tracks.error ?? master.error ?? buses.error;

  // Wait for real data: loading an empty track list into the shared engine would cut off
  // the live mix that may already be playing from the studio.
  if (failed) {
    return (
      <Shell {...props}>
        <div className="mastering-centered mastering-fill">
          <ErrorMessage
            message={errorMessage(failed)}
            onRetry={() => {
              void tracks.refetch();
              void master.refetch();
              void buses.refetch();
            }}
          />
        </div>
      </Shell>
    );
  }
  if (!tracks.data || !master.data || !buses.data) {
    return (
      <Shell {...props}>
        <div className="mastering-centered mastering-fill">
          <Loading label="Loading the session" />
        </div>
      </Shell>
    );
  }
  return <Views {...props} tracks={tracks.data} master={master.data} buses={buses.data} />;
}

type LoadedProps = SessionProps & { tracks: Track[]; master: MasterBus; buses: Bus[] };

/** Masters (the default), or the session's plain renders with its master bus. */
function Views(props: LoadedProps) {
  const { project, session, tracks, master, buses } = props;
  const [params] = useSearchParams();
  useSessionPlayback(
    {
      projectId: project.id,
      projectName: project.name,
      sessionId: session.id,
      sessionName: session.name,
    },
    tracks,
    master.gain_db,
    buses,
  );
  return params.get("view") === "mixes" ? <Workspace {...props} /> : <Masters {...props} />;
}

function ViewSwitch() {
  const [params, setParams] = useSearchParams();
  return (
    <SegmentedControl
      size="sm"
      label="Mastering view"
      value={params.get("view") === "mixes" ? "mixes" : "masters"}
      items={[
        { value: "masters", label: "Masters" },
        { value: "mixes", label: "Mix renders" },
      ]}
      onValueChange={(view) =>
        setParams(
          (current) => {
            const next = new URLSearchParams(current);
            if (view === "mixes") next.set("view", "mixes");
            else next.delete("view");
            return next;
          },
          { replace: true },
        )
      }
    />
  );
}

function Masters(props: LoadedProps) {
  const { project, session, tracks } = props;
  const [params, setParams] = useSearchParams();
  const masterings = useMasterings(project.id);
  const renders = useRenders(project.id, session.id);
  const restart = useCreateMastering(project.id);
  const [creating, setCreating] = useState(false);
  const list = masterings.data ?? [];
  // The address holds the open master, so reloading or going back returns to it.
  const wanted = params.get("master");
  const openId = list.find((m) => m.id === wanted)?.id ?? list[0]?.id ?? null;

  function open(id: string | null) {
    setParams(id ? { master: id } : {}, { replace: true });
    setCreating(false);
  }

  const actions = (
    <>
      <ViewSwitch />
      {list.length > 0 && (
        <label className="ms-session">
          <span className="visually-hidden">Master</span>
          <select value={openId ?? ""} onChange={(event) => open(event.target.value)}>
            {list.map((m) => (
              <option key={m.id} value={m.id}>
                {m.name}
              </option>
            ))}
          </select>
        </label>
      )}
      <Button icon="plus" disabled={tracks.length === 0} onClick={() => setCreating(true)}>
        New master
      </Button>
    </>
  );

  return (
    <Shell {...props} actions={actions}>
      {restart.error && (
        <p className="ms-banner ms-error" role="alert">
          <Icon name="error" size={15} /> {errorMessage(restart.error)}
        </p>
      )}
      {masterings.isPending ? (
        <div className="mastering-centered mastering-fill">
          <Loading label="Loading masters" />
        </div>
      ) : masterings.error ? (
        <div className="mastering-centered mastering-fill">
          <ErrorMessage message={errorMessage(masterings.error)} onRetry={masterings.refetch} />
        </div>
      ) : openId ? (
        <MasterWorkspace
          key={openId}
          project={project}
          tracks={tracks}
          masteringId={openId}
          onDeleted={() => open(null)}
          onRestart={(item) =>
            restart.mutate(
              {
                session_id: item.source_session_id ?? session.id,
                name: item.name,
                profile: item.profile,
                controls: item.controls,
                targets: item.config?.targets,
                reference_file: item.reference_file ?? undefined,
                reference_options: item.reference_options,
              },
              { onSuccess: (created) => open(created.id) },
            )
          }
        />
      ) : (
        <div className="mastering-centered mastering-fill">
          <EmptyState title="Finish your mix" icon="sparkles">
            <p className="muted">
              {tracks.length === 0
                ? "Import audio in the studio first, then come back to master it."
                : "Mixsmith measures the mix, prepares a chain you can change, and lets you compare the result with the original at the same loudness."}
            </p>
            {tracks.length > 0 && (
              <Button variant="primary" icon="sparkles" onClick={() => setCreating(true)}>
                Create a master
              </Button>
            )}
          </EmptyState>
        </div>
      )}
      <NewMasterDialog
        key={String(creating)}
        projectId={project.id}
        session={session}
        tracks={tracks}
        renders={renders.data ?? NO_RENDERS}
        settings={project.settings}
        open={creating}
        onClose={() => setCreating(false)}
        onCreated={open}
      />
    </Shell>
  );
}

/** Page chrome: back link, title, session picker, and (when ready) render actions. */
function Shell({
  project,
  session,
  onSessionChange,
  actions,
  children,
}: SessionProps & { actions?: ReactNode; children: ReactNode }) {
  return (
    <div className="mastering">
      <title>{`Mastering · ${project.name} | Mixsmith`}</title>
      <header className="ms-header">
        <div className="ms-header-start">
          <ButtonLink to={`/studio/${project.id}`} variant="ghost" size="sm" icon="chevron-left">
            Studio
          </ButtonLink>
          <div className="ms-heading">
            <span className="eyebrow">Mastering</span>
            <h1 className="ms-title">{project.name}</h1>
          </div>
          {project.sessions.length > 1 && (
            <label className="ms-session">
              <span className="visually-hidden">Session</span>
              <select
                value={session.id}
                onChange={(event) => onSessionChange(Number(event.target.value))}
              >
                {project.sessions.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {project.sessions.length === 1 && <span className="tag tag-neutral">{session.name}</span>}
        </div>
        {actions && <div className="ms-header-actions">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

function Workspace(props: LoadedProps) {
  const { project, session, tracks, master } = props;
  const controller = usePlaybackController();
  const playback = usePlaybackState();

  const renders = useRenders(project.id, session.id);
  const preview = useCreateRender(project.id, session.id);
  const exporter = useCreateRender(project.id, session.id);
  const list = renders.data ?? NO_RENDERS;

  // Options: the live mix plus every finished whole-session render.
  const options = new Map<VersionKey, VersionOption>([[MIX_KEY, { key: MIX_KEY, render: null }]]);
  for (const render of list) {
    if (isComparable(render)) options.set(render.id, { key: render.id, render });
  }
  const newest = list.find(isComparable)?.id ?? null;

  const [aPick, setAPick] = useState<VersionKey>(MIX_KEY);
  // undefined: follow the newest finished render automatically until the user picks.
  const [bPick, setBPick] = useState<VersionKey | undefined>(undefined);
  const aKey = options.has(aPick) ? aPick : MIX_KEY;
  const bKey = bPick !== undefined && options.has(bPick) ? bPick : newest;
  const a = options.get(aKey);
  const b = bKey ? options.get(bKey) : undefined;

  const length = sessionLength(tracks);
  const thisSession = sameSession(playback.session, {
    projectId: project.id,
    projectName: project.name,
    sessionId: session.id,
    sessionName: session.name,
  });
  const nowKey = thisSession ? playingKey(playback.version) : null;
  const active: Side | null =
    nowKey === aKey ? "A" : nowKey !== null && nowKey === bKey ? "B" : null;

  function listen(side: Side) {
    const option = side === "A" ? a : b;
    if (option) controller.setVersion(toPlaybackVersion(option, length));
  }

  function pick(side: Side, key: VersionKey) {
    if (side === "A") setAPick(key);
    else setBPick(key);
    // Keep listening to the same side: swap the audio under the playhead.
    const option = options.get(key);
    if (option && active === side) controller.setVersion(toPlaybackVersion(option, length));
  }

  const [matched, setMatched] = useState(false);
  const match = loudnessMatch(analysisOf(a), analysisOf(b));
  const trimmedKey = matched && match ? (match.side === "A" ? aKey : bKey) : null;
  useLoudnessMatch(controller, trimmedKey, match?.db ?? 0);

  // Load the picked render ahead, so that the first switch is as quick as the next ones.
  useEffect(() => {
    if (thisSession && b) controller.prepareVersion(toPlaybackVersion(b, length));
  }, [controller, thisSession, b, length]);

  const busy = list.some(isActiveRender);
  const previewRunning =
    preview.isPending || list.some((r) => r.kind === "preview" && isActiveRender(r));
  const exportRunning =
    exporter.isPending || list.some((r) => r.kind === "export" && isActiveRender(r));
  const renderPreview = () => preview.mutate({ kind: "preview" });

  const measured: MeasuredVersion[] = [
    { side: "A", option: a, analysis: analysisOf(a) },
    { side: "B", option: b, analysis: analysisOf(b) },
  ];

  const actions = (
    <>
      <ViewSwitch />
      <Button icon="disc" loading={previewRunning} onClick={renderPreview}>
        {previewRunning ? "Rendering preview..." : "Render preview"}
      </Button>
      <Button
        variant="primary"
        icon="download"
        loading={exportRunning}
        onClick={() => exporter.mutate({ kind: "export" })}
      >
        {exportRunning ? "Exporting..." : "Export master"}
      </Button>
    </>
  );

  const createError = preview.error ?? exporter.error;

  return (
    <Shell {...props} actions={actions}>
      {createError && (
        <p className="ms-banner ms-error" role="alert">
          <Icon name="error" size={15} /> Could not start the render: {errorMessage(createError)}
        </p>
      )}
      <div className="ms-grid">
        <section className="panel ms-panel ms-versions" aria-labelledby="ms-versions-title">
          <header className="panel-header">
            <h2 id="ms-versions-title" className="panel-title">
              <Icon name="layers" size={15} /> Versions
            </h2>
            <span className="panel-hint">
              {busy ? "Rendering..." : "Pick A and B, then switch"}
            </span>
          </header>
          <div className="panel-body ms-scroll" data-lenis-prevent>
            <VersionCompare
              a={a}
              b={b}
              active={active}
              onListen={listen}
              matched={matched}
              onMatchedChange={setMatched}
            />
            <h3 className="section-label ms-history-title">History</h3>
            {renders.isPending ? (
              <Loading label="Loading versions" />
            ) : renders.error ? (
              <ErrorMessage message={errorMessage(renders.error)} onRetry={renders.refetch} />
            ) : (
              <VersionHistory
                projectId={project.id}
                renders={list}
                aKey={aKey}
                bKey={bKey}
                sessionUpdatedAt={session.updated_at}
                onPick={pick}
              />
            )}
            {!renders.isPending && list.length === 0 && (
              <p className="panel-hint ms-history-empty">
                No renders yet. Render a preview to get a processed version to compare.
              </p>
            )}
          </div>
        </section>

        <section className="panel ms-panel ms-measurements" aria-labelledby="ms-measure-title">
          <header className="panel-header">
            <h2 id="ms-measure-title" className="panel-title">
              <Icon name="gauge" size={15} /> Measurements
            </h2>
            <span className="panel-hint">From rendered files, with every effect applied</span>
          </header>
          <div className="panel-body ms-scroll" data-lenis-prevent>
            <Measurements
              versions={measured}
              settings={project.settings}
              onRenderPreview={renderPreview}
              rendering={previewRunning}
            />
          </div>
        </section>

        <section className="panel ms-panel ms-master" aria-labelledby="ms-bus-title">
          <header className="panel-header">
            <h2 id="ms-bus-title" className="panel-title">
              <Icon name="sliders" size={15} /> Master bus
            </h2>
          </header>
          <div className="panel-body ms-scroll" data-lenis-prevent>
            <MasterBusPanel projectId={project.id} sessionId={session.id} master={master} />
          </div>
        </section>
      </div>
    </Shell>
  );
}
