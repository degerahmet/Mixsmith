import { type DragEvent, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router";

import { suggestions as buildSuggestions, type Suggestion } from "../audio/suggestions";
import { usePlayback } from "../audio/usePlayback";
import { AUDIO_ACCEPT, isAudioFileName } from "../api/audio";
import { ApiError, errorMessage } from "../api/client";
import type { ProjectDetail, Render, Track } from "../api/types";
import { EmptyState, ErrorMessage, Loading } from "../components/Status";
import { AnalysisPanel } from "../components/studio/AnalysisPanel";
import { ASSISTANT_MAX, ASSISTANT_MIN, AssistantPanel } from "../components/studio/AssistantPanel";
import { Mixer } from "../components/studio/Mixer";
import { SettingsDialog } from "../components/studio/SettingsDialog";
import { StudioToolbar } from "../components/studio/StudioToolbar";
import { Timeline } from "../components/studio/Timeline";
import { useProject } from "../hooks/useProjects";
import {
  useCreateRender,
  useDeleteTrack,
  useImportTracks,
  useMasking,
  useMaster,
  useRenders,
  useTrackAnalysis,
  useTracks,
  useUpdateMaster,
  useUpdateTrack,
} from "../hooks/useStudio";

const ASSISTANT_STORAGE_KEY = "mixsmith.assistant";
const DEFAULT_ZOOM = 40;
// Stable while loading, so effects that depend on the track list do not loop.
const NO_TRACKS: Track[] = [];

export function StudioPage() {
  const { projectId = "" } = useParams();
  const project = useProject(projectId);

  if (project.isPending) {
    return (
      <div className="studio studio-centered">
        <Loading label="Opening project" />
      </div>
    );
  }
  if (project.isError) {
    if (project.error instanceof ApiError && project.error.status === 404) {
      return (
        <div className="studio studio-centered">
          <title>Project not found | Mixsmith</title>
          <section className="card narrow-card">
            <h1>Project not found</h1>
            <p className="muted">It may have been deleted.</p>
            <Link to="/projects" className="btn btn-primary">
              Back to projects
            </Link>
          </section>
        </div>
      );
    }
    return (
      <div className="studio studio-centered">
        <ErrorMessage message={errorMessage(project.error)} onRetry={project.refetch} />
      </div>
    );
  }
  return <Studio key={project.data.id} project={project.data} />;
}

function Studio({ project }: { project: ProjectDetail }) {
  const [sessionId, setSessionId] = useState(project.sessions[0]?.id);
  if (sessionId === undefined) {
    return (
      <div className="studio studio-centered">
        <ErrorMessage message="This project has no sessions." />
      </div>
    );
  }
  // A fresh studio per session, so playback and selection never mix sessions.
  return (
    <SessionStudio
      key={sessionId}
      project={project}
      sessionId={sessionId}
      onSessionChange={setSessionId}
    />
  );
}

function readAssistantPrefs(): { open: boolean; width: number } {
  try {
    const stored = JSON.parse(localStorage.getItem(ASSISTANT_STORAGE_KEY) ?? "{}") as {
      open?: unknown;
      width?: unknown;
    };
    return {
      open: typeof stored.open === "boolean" ? stored.open : true,
      width:
        typeof stored.width === "number"
          ? Math.min(ASSISTANT_MAX, Math.max(ASSISTANT_MIN, stored.width))
          : 320,
    };
  } catch {
    return { open: true, width: 320 };
  }
}

/** A render of the whole session (not a window), which can stand for the mix. */
function isFullMix(render: Render): boolean {
  return render.start_seconds === 0 && render.duration_seconds === null;
}

function isActive(render: Render): boolean {
  return render.status === "queued" || render.status === "running";
}

function isTyping(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT", "BUTTON"].includes(target.tagName))
  );
}

function SessionStudio({
  project,
  sessionId,
  onSessionChange,
}: {
  project: ProjectDetail;
  sessionId: number;
  onSessionChange: (id: number) => void;
}) {
  const tracksQuery = useTracks(project.id, sessionId);
  const masterQuery = useMaster(project.id, sessionId);
  const rendersQuery = useRenders(project.id, sessionId);
  const tracks = tracksQuery.data ?? NO_TRACKS;
  const master = masterQuery.data;
  const renders = rendersQuery.data ?? [];

  const { engine, snapshot } = usePlayback(project.id, tracks, master?.gain_db ?? 0);
  const updateTrack = useUpdateTrack(project.id, sessionId);
  const updateMaster = useUpdateMaster(project.id, sessionId);
  const deleteTrack = useDeleteTrack(project.id);
  const importTracks = useImportTracks(project.id, sessionId);
  const exportMix = useCreateRender(project.id, sessionId);
  const analyzeMix = useCreateRender(project.id, sessionId);
  const masking = useMasking(project.id, sessionId);

  const [selectedId, setSelectedId] = useState<number | undefined>(undefined);
  const selected = tracks.find((track) => track.id === selectedId) ?? tracks[0];
  const [processed, setProcessed] = useState(false);
  const trackAnalysis = useTrackAnalysis(project.id, selected, processed);

  const [zoom, setZoom] = useState(DEFAULT_ZOOM);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [assistant, setAssistant] = useState(readAssistantPrefs);
  const [importNotes, setImportNotes] = useState<string[]>([]);
  const [rejected, setRejected] = useState<string[]>([]);
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const [busySuggestion, setBusySuggestion] = useState<string | null>(null);
  const [suggestionError, setSuggestionError] = useState<string | null>(null);

  useEffect(() => {
    localStorage.setItem(ASSISTANT_STORAGE_KEY, JSON.stringify(assistant));
  }, [assistant]);

  // Space toggles playback, unless a control has focus.
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.code !== "Space" || isTyping(event.target) || settingsOpen) return;
      event.preventDefault();
      if (engine.getSnapshot().playing) engine.pause();
      else void engine.play();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [engine, settingsOpen]);

  const exportRender = renders.find((render) => render.kind === "export");
  const mixRender = renders.find(
    (render) => render.status === "done" && render.analysis !== null && isFullMix(render),
  );
  const activeMixRender = renders.find((render) => isActive(render) && isFullMix(render));

  const suggestionList = buildSuggestions({
    tracks,
    selected,
    selectedAnalysis: processed ? undefined : trackAnalysis.data,
    mixRender,
    master,
    settings: project.settings,
    masking: masking.data,
  });

  function runImport(files: File[]) {
    const audio = files.filter((file) => isAudioFileName(file.name));
    setRejected(files.filter((file) => !isAudioFileName(file.name)).map((file) => file.name));
    setImportNotes([]);
    if (audio.length === 0) return;
    importTracks.mutate(audio, {
      onSuccess: (result) => {
        setImportNotes(result.warnings);
        if (result.tracks[0]) setSelectedId(result.tracks[0].id);
      },
    });
  }

  async function runSuggestion(suggestion: Suggestion) {
    const action = suggestion.action?.run;
    if (!action) return;
    setBusySuggestion(suggestion.id);
    setSuggestionError(null);
    try {
      if (action.kind === "analyze-mix") await analyzeMix.mutateAsync({ kind: "preview" });
      else if (action.kind === "check-masking") {
        const result = await masking.refetch();
        if (result.error) throw result.error;
      } else if (action.kind === "set-master") {
        await updateMaster.commitAsync({ gain_db: action.gainDb, effects: action.effects });
      } else {
        await updateTrack.commitAsync(action.trackId, { effects: action.effects });
      }
    } catch (error) {
      setSuggestionError(errorMessage(error));
    } finally {
      setBusySuggestion(null);
    }
  }

  function hasFiles(event: DragEvent) {
    return event.dataTransfer.types.includes("Files");
  }

  const dropHandlers = {
    onDragEnter: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dragDepth.current += 1;
      setDragging(true);
    },
    onDragOver: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
    },
    onDragLeave: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      dragDepth.current = Math.max(0, dragDepth.current - 1);
      if (dragDepth.current === 0) setDragging(false);
    },
    onDrop: (event: DragEvent) => {
      if (!hasFiles(event)) return;
      event.preventDefault();
      dragDepth.current = 0;
      setDragging(false);
      runImport(Array.from(event.dataTransfer.files));
    },
  };

  const trackError = updateTrack.error ?? deleteTrack.error ?? updateMaster.error;

  return (
    <div className="studio" {...dropHandlers}>
      <title>{`${project.name} | Mixsmith`}</title>
      <StudioToolbar
        projectId={project.id}
        projectName={project.name}
        sessions={project.sessions}
        sessionId={sessionId}
        onSessionChange={onSessionChange}
        engine={engine}
        playing={snapshot.playing}
        duration={snapshot.duration}
        canPlay={tracks.length > 0}
        importing={importTracks.isPending}
        onImport={runImport}
        exportRender={exportRender}
        exportError={exportMix.error}
        canExport={tracks.length > 0}
        onExport={() => exportMix.mutate({ kind: "export" })}
        onOpenSettings={() => setSettingsOpen(true)}
        assistantOpen={assistant.open}
        onToggleAssistant={() => setAssistant((current) => ({ ...current, open: !current.open }))}
      />

      <div className="notices" aria-live="polite">
        {importTracks.isPending && (
          <p className="notice">
            <span className="spinner spinner-tiny" aria-hidden="true" /> Importing and checking
            audio files...
          </p>
        )}
        {importTracks.error && (
          <p className="notice notice-error" role="alert">
            Import failed: {errorMessage(importTracks.error)}
            <button type="button" className="notice-close" onClick={() => importTracks.reset()}>
              Dismiss
            </button>
          </p>
        )}
        {rejected.length > 0 && (
          <p className="notice notice-error" role="alert">
            Skipped {rejected.join(", ")}: use WAV, FLAC, MP3, or AIFF.
            <button type="button" className="notice-close" onClick={() => setRejected([])}>
              Dismiss
            </button>
          </p>
        )}
        {importNotes.length > 0 && (
          <div className="notice">
            <ul>
              {importNotes.map((note) => (
                <li key={note}>{note}</li>
              ))}
            </ul>
            <button type="button" className="notice-close" onClick={() => setImportNotes([])}>
              Dismiss
            </button>
          </div>
        )}
        {trackError && (
          <p className="notice notice-error" role="alert">
            Could not save the change: {errorMessage(trackError)}
            <button
              type="button"
              className="notice-close"
              onClick={() => {
                updateTrack.reset();
                deleteTrack.reset();
              }}
            >
              Dismiss
            </button>
          </p>
        )}
      </div>

      <div className="studio-body">
        <main id="main" className="studio-main" tabIndex={-1}>
          {tracksQuery.isPending ? (
            <div className="panel studio-fill">
              <Loading label="Loading tracks" />
            </div>
          ) : tracksQuery.isError ? (
            <div className="panel studio-fill">
              <ErrorMessage
                message={errorMessage(tracksQuery.error)}
                onRetry={tracksQuery.refetch}
              />
            </div>
          ) : tracks.length === 0 ? (
            <div className="panel studio-fill dropzone-empty">
              <EmptyState title="Drop audio files here">
                <p className="muted">
                  Stems or a stereo mix: WAV, FLAC, MP3, or AIFF. Files are copied into this
                  project; your originals are never changed.
                </p>
                <label className="btn btn-primary">
                  Choose files
                  <input
                    type="file"
                    accept={AUDIO_ACCEPT}
                    multiple
                    hidden
                    onChange={(event) => {
                      const files = Array.from(event.target.files ?? []);
                      event.target.value = "";
                      if (files.length > 0) runImport(files);
                    }}
                  />
                </label>
              </EmptyState>
            </div>
          ) : (
            <>
              <Timeline
                projectId={project.id}
                tracks={tracks}
                engine={engine}
                snapshot={snapshot}
                zoom={zoom}
                selectedId={selected?.id}
                onZoom={setZoom}
                onSelect={setSelectedId}
                onCommitTrack={updateTrack.commit}
                onRemoveTrack={(id) => deleteTrack.mutate(id)}
              />
              <div className="studio-lower">
                <Mixer
                  tracks={tracks}
                  master={master}
                  selectedId={selected?.id}
                  playing={snapshot.playing}
                  trackLevels={(id) => engine.trackLevels(id)}
                  masterLevels={() => engine.masterLevels()}
                  onSelect={setSelectedId}
                  onPreviewTrack={updateTrack.preview}
                  onCommitTrack={updateTrack.commit}
                  onPreviewMaster={(gain_db) => updateMaster.preview({ gain_db })}
                  onCommitMaster={(gain_db) =>
                    master && updateMaster.commit({ gain_db, effects: master.effects })
                  }
                />
                <AnalysisPanel
                  settings={project.settings}
                  selected={selected}
                  trackAnalysis={trackAnalysis}
                  processed={processed}
                  onProcessedChange={setProcessed}
                  mixRender={mixRender}
                  activeMixRender={activeMixRender}
                  analyzeError={analyzeMix.error}
                  onAnalyzeMix={() => analyzeMix.mutate({ kind: "preview" })}
                />
              </div>
            </>
          )}
        </main>

        {assistant.open ? (
          <AssistantPanel
            width={assistant.width}
            provider={project.settings.ai_provider}
            suggestions={suggestionList}
            busyId={busySuggestion}
            error={suggestionError}
            onResize={(width) => setAssistant((current) => ({ ...current, width }))}
            onCollapse={() => setAssistant((current) => ({ ...current, open: false }))}
            onAction={runSuggestion}
            onOpenSettings={() => setSettingsOpen(true)}
          />
        ) : (
          <button
            type="button"
            className="assistant-rail"
            aria-label="Open assistant"
            onClick={() => setAssistant((current) => ({ ...current, open: true }))}
          >
            Assistant
          </button>
        )}
      </div>

      {dragging && (
        <div className="drop-overlay" aria-hidden="true">
          <p>Drop to import into {project.sessions.find((s) => s.id === sessionId)?.name}</p>
        </div>
      )}

      <SettingsDialog
        project={project}
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
      />
    </div>
  );
}
