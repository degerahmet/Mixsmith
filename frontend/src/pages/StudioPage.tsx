import { AnimatePresence, motion } from "motion/react";
import {
  type DragEvent,
  type ReactNode,
  type UIEvent,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { Panel } from "react-resizable-panels";
import { useParams } from "react-router";

import { suggestions as buildSuggestions, type Suggestion } from "../audio/suggestions";
import { useSessionPlayback } from "../audio/playback";
import { AUDIO_ACCEPT, isAudioFileName } from "../api/audio";
import { ApiError, errorMessage } from "../api/client";
import type { Bus, NamedSection, ProjectDetail, Render, Track } from "../api/types";
import { ErrorMessage, Loading } from "../components/Status";
import { markOpened } from "../components/projects/recent";
import { AnalysisPanel } from "../components/studio/AnalysisPanel";
import { AssistantPanel } from "../components/studio/AssistantPanel";
import { ChannelList } from "../components/studio/ChannelList";
import { EffectChain } from "../components/studio/EffectChain";
import { type EffectsTarget, Mixer } from "../components/studio/Mixer";
import { BusSettings, TrackRouting } from "../components/studio/Routing";
import { SectionLevels } from "../components/studio/SectionLevels";
import { SeparationDialog, SeparationNotices } from "../components/studio/Separation";
import { SettingsDialog } from "../components/studio/SettingsDialog";
import { SongPanel } from "../components/studio/SongPanel";
import { StudioToolbar } from "../components/studio/StudioToolbar";
import { Timeline, TimelineZoom } from "../components/studio/Timeline";
import { useMediaQuery } from "../components/studio/workspace/useMediaQuery";
import { useWorkspace, type Workspace } from "../components/studio/workspace/useWorkspace";
import {
  PanelFrame,
  ViewMenu,
  WorkspaceGroup,
  WorkspaceSeparator,
} from "../components/studio/workspace/WorkspaceGroup";
import { HistoryPanel } from "../components/versions/HistoryPanel";
import { Button, ButtonLink } from "../components/ui/Button";
import { Icon } from "../components/ui/Icon";
import { SegmentedControl, TabPanel, Tabs } from "../components/ui/Tabs";
import { useToast } from "../components/ui/useToast";
import { spring, transition } from "../design/motion";
import {
  type GroupKey,
  type LayoutItemId,
  RULER_HEIGHT,
  RULER_HEIGHT_SECTIONS,
  TRACK_ROW_HEIGHT,
} from "../design/workspaceLayout";
import { trackStyle, useTrackColors } from "../design/trackColors";
import { useProject } from "../hooks/useProjects";
import {
  useAnalyzeStructure,
  useBuses,
  useCreateBus,
  useCreateRender,
  useDeleteBus,
  useDeleteTrack,
  useImportTracks,
  useMasking,
  useMaster,
  useRenders,
  useStructure,
  useTrackAnalysis,
  useTracks,
  useUpdateBus,
  useUpdateMaster,
  useUpdateTrack,
} from "../hooks/useStudio";

/** Collapsed panels keep their header (vertical) or a rail (horizontal), in px. */
const COLLAPSED_PX = 40;
const DEFAULT_ZOOM = 40;
// Stable while loading, so effects that depend on the track list do not loop.
const NO_TRACKS: Track[] = [];
const NO_BUSES: Bus[] = [];
const NO_SECTIONS: NamedSection[] = [];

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
            <ButtonLink to="/projects" variant="primary" icon="chevron-left">
              Back to projects
            </ButtonLink>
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
  // Remember the project for "Recently opened" on the projects page (this machine only).
  useEffect(() => markOpened(project.id), [project.id]);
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

/** A render of the whole session (not a window), which can stand for the mix. */
function isFullMix(render: Render): boolean {
  return render.start_seconds === 0 && render.duration_seconds === null;
}

function isActive(render: Render): boolean {
  return render.status === "queued" || render.status === "running";
}

function sameIds(a: ReadonlySet<number>, b: ReadonlySet<number>): boolean {
  if (a.size !== b.size) return false;
  for (const id of a) if (!b.has(id)) return false;
  return true;
}

const NO_IDS: ReadonlySet<number> = new Set();

/** Render the visible items of a group with a separator between neighbours. */
function interleave(
  ws: Workspace,
  group: GroupKey,
  items: { id: LayoutItemId; node: ReactNode }[],
  separatorLabel: (before: LayoutItemId, after: LayoutItemId) => string,
): ReactNode[] {
  const out: ReactNode[] = [];
  items.forEach((item, index) => {
    const previous = items[index - 1];
    if (previous) {
      out.push(
        <WorkspaceSeparator
          key={`sep-${previous.id}-${item.id}`}
          ws={ws}
          group={group}
          label={separatorLabel(previous.id, item.id)}
        />,
      );
    }
    out.push(item.node);
  });
  return out;
}

const ITEM_NAMES: Record<LayoutItemId, string> = {
  channels: "channels",
  center: "editor",
  assistant: "assistant",
  timeline: "timeline",
  lower: "mixer area",
  mixer: "mixer",
  inspector: "effects and analysis",
};

function resizeLabel(before: LayoutItemId, after: LayoutItemId) {
  return `Resize ${ITEM_NAMES[before]} and ${ITEM_NAMES[after]}`;
}

type FxTarget = "track" | "master" | `bus:${string}`;

type NarrowTab = "timeline" | "mixer" | "assistant";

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
  const buses = useBuses(project.id, sessionId).data ?? NO_BUSES;
  const master = masterQuery.data;
  const renders = rendersQuery.data ?? [];

  const sessionName = project.sessions.find((s) => s.id === sessionId)?.name ?? "Session";
  // The shared playback controller lives above the router: switching layouts or modes
  // never remounts or restarts audio.
  const { engine, snapshot } = useSessionPlayback(
    { projectId: project.id, projectName: project.name, sessionId, sessionName },
    tracks,
    master?.gain_db ?? 0,
    buses,
  );
  const updateTrack = useUpdateTrack(project.id, sessionId);
  const sections = useStructure(project.id, sessionId).data?.sections ?? NO_SECTIONS;
  const findSections = useAnalyzeStructure(project.id, sessionId);
  const rulerHeight = sections.length > 0 ? RULER_HEIGHT_SECTIONS : RULER_HEIGHT;
  const updateBus = useUpdateBus(project.id, sessionId);
  const createBus = useCreateBus(project.id, sessionId);
  const deleteBus = useDeleteBus(project.id, sessionId);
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

  const ws = useWorkspace();
  const narrow = useMediaQuery("(max-width: 900px)");
  const [narrowTab, setNarrowTab] = useState<NarrowTab>(() =>
    ws.mode === "agent" ? "assistant" : "timeline",
  );

  const [zoom, setZoom] = useState(DEFAULT_ZOOM);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [separateId, setSeparateId] = useState<number | null>(null);
  const [importNotes, setImportNotes] = useState<string[]>([]);
  const [rejected, setRejected] = useState<string[]>([]);
  const [dragging, setDragging] = useState(false);
  const dragDepth = useRef(0);
  const [busySuggestion, setBusySuggestion] = useState<string | null>(null);
  const [inspector, setInspector] = useState<"effects" | "analysis" | "history">("analysis");
  const [fxTarget, setFxTarget] = useState<FxTarget>("track");
  // A bus can disappear under the panel (undo, the assistant); fall back to the track.
  const fxBus = buses.find((bus) => `bus:${bus.id}` === fxTarget);
  const fxShown: FxTarget = fxBus || fxTarget === "master" ? fxTarget : "track";
  const [referencedIds, setReferencedIds] = useState<number[]>([]);
  const [processingIds, setProcessingIds] = useState<ReadonlySet<number>>(NO_IDS);
  const colorOf = useTrackColors(project.id);
  const toast = useToast();
  const session = project.sessions.find((s) => s.id === sessionId);
  const [suggestionError, setSuggestionError] = useState<string | null>(null);

  // Channel list and timeline lanes scroll together vertically.
  const channelScroll = useRef<HTMLDivElement | null>(null);
  const laneScroll = useRef<HTMLDivElement | null>(null);
  const syncScroll = useCallback((source: HTMLDivElement, target: HTMLDivElement | null) => {
    if (target && Math.abs(target.scrollTop - source.scrollTop) > 0.5) {
      target.scrollTop = source.scrollTop;
    }
  }, []);
  const onChannelScroll = (event: UIEvent<HTMLDivElement>) =>
    syncScroll(event.currentTarget, laneScroll.current);
  const onLaneScroll = (event: UIEvent<HTMLDivElement>) =>
    syncScroll(event.currentTarget, channelScroll.current);

  const onProcessingChange = useCallback((ids: ReadonlySet<number>) => {
    setProcessingIds((current) => (sameIds(current, ids) ? current : new Set(ids)));
  }, []);

  const referencedTracks = referencedIds
    .map((id) => tracks.find((track) => track.id === id))
    .filter((track): track is Track => track !== undefined);

  function addReference(track: Track) {
    setReferencedIds((current) => (current.includes(track.id) ? current : [...current, track.id]));
  }

  const exportRender = renders.find((render) => render.kind === "export");
  const mixRender = renders.find(
    (render) => render.status === "done" && render.analysis !== null && isFullMix(render),
  );
  const activeMixRender = renders.find((render) => isActive(render) && isFullMix(render));

  // Tell the user once when an export finishes: one this page started, or one it saw running.
  // A short export can be done before the first refresh, so waiting for a change is not enough.
  const startedExportId = exportMix.data?.id;
  const runningExportId = useRef<string | null>(null);
  const announcedExportId = useRef<string | null>(null);
  useEffect(() => {
    if (!exportRender) return;
    if (isActive(exportRender)) {
      runningExportId.current = exportRender.id;
      return;
    }
    const { id } = exportRender;
    if (id !== startedExportId && id !== runningExportId.current) return;
    if (id === announcedExportId.current) return;
    announcedExportId.current = id;
    if (exportRender.status === "done") {
      toast({
        title: "Export ready",
        description: exportRender.file_name ?? "Download it from the toolbar.",
        tone: "success",
      });
    } else if (exportRender.status === "failed") {
      toast({
        title: "Export failed",
        description: exportRender.error ?? undefined,
        tone: "error",
      });
    }
  }, [exportRender, startedExportId, toast]);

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
        const count = result.tracks.length;
        toast({
          title: `Imported ${count} ${count === 1 ? "file" : "files"}`,
          description: "Copied into the project. Your originals are untouched.",
          tone: "success",
        });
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

  const trackError =
    updateTrack.error ??
    deleteTrack.error ??
    updateMaster.error ??
    updateBus.error ??
    findSections.error ??
    createBus.error ??
    deleteBus.error;
  const selectedColor = selected ? colorOf(selected).color : undefined;

  function addBus() {
    createBus.mutate(`Bus ${buses.length + 1}`, {
      onSuccess: (bus) => toast({ title: `Added ${bus.name}`, tone: "success" }),
    });
  }

  function openEffects(target: EffectsTarget) {
    if (typeof target !== "number") setFxTarget(target);
    else {
      setSelectedId(target);
      setFxTarget("track");
    }
    setInspector("effects");
    if (narrow) {
      setNarrowTab("mixer");
      return;
    }
    if (ws.mode === "agent") ws.setMode("studio");
    if (!ws.isVisible("inspector")) ws.toggleVisible("inspector");
    else ws.expand("inspector");
  }

  function toggleAgent() {
    const next = ws.mode === "agent" ? "studio" : "agent";
    ws.setMode(next);
    if (narrow) setNarrowTab(next === "agent" ? "assistant" : "timeline");
  }

  const chooseFiles = (
    <label className="btn btn-primary btn-lg">
      <Icon name="upload" size={19} />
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
  );

  const agent = ws.mode === "agent";
  const tracksReady = !tracksQuery.isPending && !tracksQuery.isError && tracks.length > 0;

  // Timeline area: loading, error, the empty drop zone, or the lanes.
  const timelineBody = tracksQuery.isPending ? (
    <div className="ws-fill">
      <Loading label="Loading tracks" />
    </div>
  ) : tracksQuery.isError ? (
    <div className="ws-fill">
      <ErrorMessage message={errorMessage(tracksQuery.error)} onRetry={tracksQuery.refetch} />
    </div>
  ) : tracks.length === 0 ? (
    <div className="ws-fill">
      <div className="dropzone-empty">
        <span className="dropzone-icon" aria-hidden="true">
          <Icon name="upload" size={30} />
        </span>
        <h2 className="type-section">Drop your audio here</h2>
        <p className="muted">
          Stems or a stereo mix in WAV, FLAC, MP3, or AIFF. Files are copied into this project; your
          originals are never changed.
        </p>
        {chooseFiles}
      </div>
    </div>
  ) : (
    <Timeline
      projectId={project.id}
      tracks={tracks}
      sections={sections}
      colorOf={colorOf}
      engine={engine}
      snapshot={snapshot}
      zoom={zoom}
      selectedId={selected?.id}
      rowHeight={TRACK_ROW_HEIGHT}
      rulerHeight={rulerHeight}
      scrollRef={laneScroll}
      onScroll={onLaneScroll}
      onSelect={setSelectedId}
      onCommitTrack={updateTrack.commit}
      onRemoveTrack={(id) => deleteTrack.mutate(id)}
      onSeparateTrack={setSeparateId}
    />
  );

  const zoomControls = tracksReady ? (
    <TimelineZoom
      zoom={zoom}
      duration={snapshot.duration}
      onZoom={setZoom}
      getViewportWidth={() => laneScroll.current?.clientWidth ?? 800}
    />
  ) : undefined;

  function channelList(variant: "studio" | "compact") {
    return (
      <ChannelList
        projectId={project.id}
        tracks={tracks}
        colorOf={colorOf}
        selectedId={selected?.id}
        onSelect={(id) => {
          setSelectedId(id);
          // In Agent Only, picking a channel references it in the conversation.
          if (variant === "compact") {
            const track = tracks.find((t) => t.id === id);
            if (track) addReference(track);
          }
        }}
        onCommitTrack={updateTrack.commit}
        onPreviewTrack={updateTrack.preview}
        variant={variant}
        rowHeight={TRACK_ROW_HEIGHT}
        headerHeight={rulerHeight}
        scrollRef={variant === "studio" ? channelScroll : undefined}
        onScroll={variant === "studio" ? onChannelScroll : undefined}
        processingIds={processingIds}
        onReference={addReference}
        onInspect={openEffects}
      />
    );
  }

  const mixerVisible = narrow
    ? narrowTab === "mixer"
    : !agent && ws.isVisible("mixer") && !ws.collapsed.has("mixer");

  const mixer = (
    <Mixer
      tracks={tracks}
      buses={buses}
      onPreviewBus={updateBus.preview}
      onCommitBus={updateBus.commit}
      onAddBus={addBus}
      colorOf={colorOf}
      master={master}
      selectedId={selected?.id}
      playing={snapshot.playing && mixerVisible}
      trackLevels={(id) => engine.trackLevels(id)}
      masterLevels={() => engine.masterLevels()}
      onSelect={setSelectedId}
      onPreviewTrack={updateTrack.preview}
      onCommitTrack={updateTrack.commit}
      onPreviewMaster={(gain_db) => updateMaster.preview({ gain_db })}
      onCommitMaster={(gain_db) =>
        master && updateMaster.commit({ gain_db, effects: master.effects })
      }
      onOpenEffects={openEffects}
      processingIds={processingIds}
    />
  );

  const inspectorBody = (
    <Tabs
      value={inspector}
      onValueChange={setInspector}
      label="Inspector"
      size="sm"
      className="inspector-tabs"
      items={[
        { value: "effects", label: "Effects", icon: "sliders" },
        { value: "analysis", label: "Analysis", icon: "activity" },
        { value: "history", label: "History", icon: "history" },
      ]}
    >
      <TabPanel value="effects" className="inspector-body">
        <div className="inspector-target">
          <SegmentedControl
            value={fxShown}
            onValueChange={setFxTarget}
            label="Effect chain to edit"
            size="sm"
            items={[
              {
                value: "track",
                label: selected?.name ?? "Track",
                icon: "audio-lines",
                disabled: !selected,
              },
              ...buses.map((bus) => ({
                value: `bus:${bus.id}` as const,
                label: bus.name,
                icon: "layers" as const,
              })),
              { value: "master", label: "Master bus", icon: "headphones" },
            ]}
          />
        </div>
        {fxShown === "track" && selected && (
          <TrackRouting
            track={selected}
            buses={buses}
            onPreview={(changes) => updateTrack.preview(selected.id, changes)}
            onCommit={(changes) => updateTrack.commit(selected.id, changes)}
            onAddBus={addBus}
          />
        )}
        {fxShown === "track" && selected && (
          <SectionLevels
            key={selected.id}
            track={selected}
            sections={sections}
            finding={findSections.isPending}
            onFindSections={() => findSections.mutate()}
            onPreview={(changes) => updateTrack.preview(selected.id, changes)}
            onCommit={(changes) => updateTrack.commit(selected.id, changes)}
          />
        )}
        {fxBus && (
          <BusSettings
            key={`${fxBus.id}:${fxBus.name}`}
            bus={fxBus}
            onCommit={(changes) => updateBus.commit(fxBus.id, changes)}
            onRemove={() => deleteBus.mutate(fxBus.id)}
          />
        )}
        {fxShown === "track" && selected ? (
          <EffectChain
            key={selected.id}
            title={selected.name}
            effects={selected.effects}
            style={selectedColor ? trackStyle(selectedColor) : undefined}
            sources={tracks
              .filter((track) => track.id !== selected.id)
              .map((track) => ({ value: track.stored_filename, label: track.name }))}
            onChange={(effects) => updateTrack.commit(selected.id, { effects })}
          />
        ) : fxBus ? (
          <EffectChain
            key={fxBus.id}
            title={fxBus.name}
            effects={fxBus.effects}
            onChange={(effects) => updateBus.commit(fxBus.id, { effects })}
          />
        ) : fxShown === "master" && master ? (
          <EffectChain
            key="master"
            title="Master bus"
            effects={master.effects}
            onChange={(effects) => updateMaster.commit({ gain_db: master.gain_db, effects })}
          />
        ) : fxShown === "track" ? (
          <p className="muted">Import audio to edit a track&apos;s effect chain.</p>
        ) : (
          <Loading label="Loading the master bus" />
        )}
      </TabPanel>
      <TabPanel value="analysis" className="inspector-body">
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
          song={
            <SongPanel projectId={project.id} sessionId={sessionId} hasTracks={tracks.length > 0} />
          }
        />
      </TabPanel>
      <TabPanel value="history" className="inspector-body">
        <HistoryPanel projectId={project.id} sessionId={sessionId} />
      </TabPanel>
    </Tabs>
  );

  function assistant(variant: "panel" | "full") {
    return (
      <AssistantPanel
        projectId={project.id}
        provider={project.settings.ai_provider}
        suggestions={suggestionList}
        busyId={busySuggestion}
        error={suggestionError}
        onAction={runSuggestion}
        onOpenSettings={() => setSettingsOpen(true)}
        variant={variant}
        tracks={tracks}
        colorOf={colorOf}
        referencedTracks={referencedTracks}
        onRemoveReference={(id) => setReferencedIds((current) => current.filter((x) => x !== id))}
        onProcessingChange={onProcessingChange}
      />
    );
  }

  // Wide screens: nested resizable groups.
  function renderWorkspace() {
    if (ws.ids.root.length === 0) {
      return (
        <div className="ws-fill ws-empty">
          <p className="muted">Every panel is hidden.</p>
          <Button variant="primary" icon="reset" onClick={ws.resetLayout}>
            Reset layout
          </Button>
        </div>
      );
    }

    const rootItems: { id: LayoutItemId; node: ReactNode }[] = [];
    for (const id of ws.ids.root) {
      if (id === "channels") {
        rootItems.push({
          id,
          node: (
            <Panel
              key="channels"
              {...ws.panel("channels")}
              className="ws-slot"
              collapsible
              {...(agent
                ? {
                    // Agent Only: a narrow icon rail beside the full-size conversation.
                    minSize: 56,
                    maxSize: 96,
                    collapsedSize: 0,
                    groupResizeBehavior: "preserve-pixel-size" as const,
                  }
                : {
                    minSize: 180,
                    maxSize: "45%",
                    collapsedSize: COLLAPSED_PX,
                    groupResizeBehavior: "preserve-pixel-size" as const,
                  })}
            >
              <PanelFrame
                ws={ws}
                id="channels"
                icon="list"
                axis="horizontal"
                bare={agent}
                count={tracks.length}
                className={agent ? "ws-channel-rail" : "ws-channels"}
              >
                {tracksQuery.isPending ? (
                  <Loading label="Loading tracks" />
                ) : (
                  channelList(agent ? "compact" : "studio")
                )}
              </PanelFrame>
            </Panel>
          ),
        });
      } else if (id === "assistant") {
        rootItems.push({
          id,
          node: (
            <Panel
              key="assistant"
              {...ws.panel("assistant")}
              className="ws-slot"
              collapsible={!agent}
              minSize={agent ? 320 : 280}
              collapsedSize={agent ? undefined : COLLAPSED_PX}
            >
              <PanelFrame
                ws={ws}
                id="assistant"
                icon="sparkles"
                axis="horizontal"
                bare={agent}
                className={agent ? "ws-conversation" : "ws-assistant"}
              >
                {assistant(agent ? "full" : "panel")}
              </PanelFrame>
            </Panel>
          ),
        });
      } else if (id === "center") {
        rootItems.push({
          id,
          node: (
            <Panel key="center" {...ws.panel("center")} className="ws-slot" minSize={320}>
              <WorkspaceGroup ws={ws} group="center" orientation="vertical">
                {interleave(ws, "center", centerItems(), resizeLabel)}
              </WorkspaceGroup>
            </Panel>
          ),
        });
      }
    }

    return (
      <WorkspaceGroup ws={ws} group="root" orientation="horizontal">
        {interleave(ws, "root", rootItems, resizeLabel)}
      </WorkspaceGroup>
    );
  }

  function centerItems() {
    const items: { id: LayoutItemId; node: ReactNode }[] = [];
    for (const id of ws.ids.center) {
      if (id === "timeline") {
        items.push({
          id,
          node: (
            <Panel
              key="timeline"
              {...ws.panel("timeline")}
              className="ws-slot"
              minSize={120}
              collapsible
              collapsedSize={COLLAPSED_PX}
            >
              <PanelFrame
                ws={ws}
                id="timeline"
                icon="layers"
                axis="vertical"
                actions={zoomControls}
                className="ws-timeline"
              >
                {timelineBody}
              </PanelFrame>
            </Panel>
          ),
        });
      } else if (id === "lower") {
        items.push({
          id,
          node: (
            <Panel
              key="lower"
              {...ws.panel("lower")}
              className="ws-slot"
              minSize={140}
              collapsible
              collapsedSize={COLLAPSED_PX}
            >
              <WorkspaceGroup ws={ws} group="lower" orientation="horizontal">
                {interleave(ws, "lower", lowerItems(), resizeLabel)}
              </WorkspaceGroup>
            </Panel>
          ),
        });
      }
    }
    return items;
  }

  function lowerItems() {
    const items: { id: LayoutItemId; node: ReactNode }[] = [];
    for (const id of ws.ids.lower) {
      if (id === "mixer") {
        items.push({
          id,
          node: (
            <Panel
              key="mixer"
              {...ws.panel("mixer")}
              className="ws-slot"
              minSize={240}
              collapsible
              collapsedSize={COLLAPSED_PX}
            >
              <PanelFrame
                ws={ws}
                id="mixer"
                icon="sliders"
                axis="horizontal"
                className="ws-mixer"
                actions={
                  <span className="panel-hint">
                    Live playback applies gain, automation, pan, mute, and solo; effects are heard
                    in renders
                  </span>
                }
              >
                {mixer}
              </PanelFrame>
            </Panel>
          ),
        });
      } else if (id === "inspector") {
        items.push({
          id,
          node: (
            <Panel
              key="inspector"
              {...ws.panel("inspector")}
              className="ws-slot"
              minSize={260}
              collapsible
              collapsedSize={COLLAPSED_PX}
            >
              <PanelFrame
                ws={ws}
                id="inspector"
                icon="activity"
                axis="horizontal"
                className="ws-inspector"
                style={selectedColor ? trackStyle(selectedColor) : undefined}
              >
                {inspectorBody}
              </PanelFrame>
            </Panel>
          ),
        });
      }
    }
    return items;
  }

  // Narrow screens: one view at a time, chosen with tabs.
  function renderNarrow() {
    return (
      <Tabs
        value={narrowTab}
        onValueChange={setNarrowTab}
        label="Studio view"
        size="sm"
        className="ws-narrow"
        items={[
          { value: "timeline", label: "Timeline", icon: "layers" },
          { value: "mixer", label: "Mixer", icon: "sliders" },
          { value: "assistant", label: "Assistant", icon: "sparkles" },
        ]}
      >
        <TabPanel value="timeline" className="ws-narrow-view ws-narrow-tracks">
          {tracksReady && <div className="ws-narrow-zoom">{zoomControls}</div>}
          <div className="ws-narrow-split">
            {tracksReady && <div className="ws-narrow-channels">{channelList("studio")}</div>}
            <div className="ws-narrow-lanes">{timelineBody}</div>
          </div>
        </TabPanel>
        <TabPanel value="mixer" className="ws-narrow-view ws-narrow-mixer">
          <section className="panel mixer" aria-label="Mixer">
            {mixer}
          </section>
          <section
            className="panel inspector"
            aria-label="Effects and analysis"
            style={selectedColor ? trackStyle(selectedColor) : undefined}
          >
            {inspectorBody}
          </section>
        </TabPanel>
        <TabPanel value="assistant" className="ws-narrow-view ws-narrow-assistant">
          {assistant("full")}
        </TabPanel>
      </Tabs>
    );
  }

  return (
    <div className="studio" data-mode={ws.mode} {...dropHandlers}>
      <title>{`${project.name} | Mixsmith`}</title>
      <StudioToolbar
        projectId={project.id}
        projectName={project.name}
        sessions={project.sessions}
        sessionId={sessionId}
        onSessionChange={onSessionChange}
        importing={importTracks.isPending}
        onImport={runImport}
        exportRender={exportRender}
        exportError={exportMix.error}
        canExport={tracks.length > 0}
        onExport={() => exportMix.mutate({ kind: "export" })}
        onOpenSettings={() => setSettingsOpen(true)}
        agentMode={agent}
        onToggleAgent={toggleAgent}
        viewMenu={narrow ? undefined : <ViewMenu ws={ws} />}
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
            <Icon name="error" size={16} />
            <span>Import failed: {errorMessage(importTracks.error)}</span>
            <button type="button" className="notice-close" onClick={() => importTracks.reset()}>
              Dismiss
            </button>
          </p>
        )}
        {rejected.length > 0 && (
          <p className="notice notice-error" role="alert">
            <Icon name="error" size={16} />
            <span>Skipped {rejected.join(", ")}: use WAV, FLAC, MP3, or AIFF.</span>
            <button type="button" className="notice-close" onClick={() => setRejected([])}>
              Dismiss
            </button>
          </p>
        )}
        {importNotes.length > 0 && (
          <div className="notice notice-warning">
            <Icon name="alert" size={16} />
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
        <SeparationNotices projectId={project.id} sessionId={sessionId} onDone={setSelectedId} />
        {trackError && (
          <p className="notice notice-error" role="alert">
            <Icon name="error" size={16} />
            <span>Could not save the change: {errorMessage(trackError)}</span>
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

      <div className="studio-main ws-workspace">{narrow ? renderNarrow() : renderWorkspace()}</div>

      <AnimatePresence>
        {dragging && (
          <motion.div
            className="drop-overlay"
            aria-hidden="true"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={transition.micro}
          >
            <motion.div
              className="drop-card"
              initial={{ scale: 0.94, y: 8 }}
              animate={{ scale: 1, y: 0 }}
              transition={spring.snappy}
            >
              <span className="dropzone-icon">
                <Icon name="upload" size={30} active />
              </span>
              <p className="type-section">Drop to import into {session?.name}</p>
              <p className="muted">WAV, FLAC, MP3, or AIFF</p>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>

      <SeparationDialog
        projectId={project.id}
        sessionId={sessionId}
        track={tracks.find((track) => track.id === separateId)}
        onClose={() => setSeparateId(null)}
      />
      <SettingsDialog
        project={project}
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
      />
    </div>
  );
}
