/**
 * The mastering workspace: settings on the left, the comparison and its measurements in the
 * middle, and the chain, masters, report, export, and assistant on the right. Playback goes
 * through the app's shared controller, so the transport and the page never disagree.
 */
import { type ReactNode, useEffect, useMemo, useState } from "react";
import { Group, Panel, Separator, useDefaultLayout } from "react-resizable-panels";
import { useNavigate } from "react-router";

import { errorMessage } from "../../api/client";
import type { Mastering, MasteringEdit } from "../../api/masteringTypes";
import type { ProjectDetail, Track } from "../../api/types";
import { usePlaybackController, usePlaybackState } from "../../audio/playback";
import {
  type MasteringJob,
  isBusy,
  useDeleteMastering,
  useEditMastering,
  useMastering,
  useMasteringJob,
  useReferenceAnalysis,
  useReferenceComparison,
} from "../../hooks/useMastering";
import { ErrorMessage, Loading } from "../Status";
import { AssistantPanel } from "../studio/AssistantPanel";
import { useMediaQuery } from "../studio/workspace/useMediaQuery";
import { Button } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { TabPanel, Tabs } from "../ui/Tabs";
import { ChainPanel } from "./ChainPanel";
import {
  comparisonSides,
  loudnessTrims,
  type MasterSide,
  shownCandidate,
  sideLoudness,
} from "./compare";
import { ExportPanel } from "./ExportPanel";
import { MasterCharts } from "./MasterCharts";
import { MastersPanel } from "./MastersPanel";
import { MasterWaveforms } from "./MasterWaveforms";
import { ReportPanel } from "./ReportPanel";
import { SetupPanel } from "./SetupPanel";

const REGION_SECONDS = 15;

type RightTab = "chain" | "masters" | "report" | "export" | "assistant";

interface MasterWorkspaceProps {
  project: ProjectDetail;
  tracks: Track[];
  masteringId: string;
  /** Start a master of the mix as it is now, after the source went stale. */
  onRestart: (item: Mastering) => void;
  onDeleted: () => void;
}

export function MasterWorkspace(props: MasterWorkspaceProps) {
  const { project, masteringId, onDeleted } = props;
  const mastering = useMastering(project.id, masteringId);
  const remove = useDeleteMastering(project.id);

  if (mastering.error && !mastering.data) {
    return (
      <div className="mastering-centered mastering-fill">
        <ErrorMessage message={errorMessage(mastering.error)} onRetry={mastering.refetch} />
      </div>
    );
  }
  if (!mastering.data || mastering.data.status === "preparing") {
    return (
      <div className="mastering-centered mastering-fill">
        <Loading label={mastering.data ? "Measuring the source" : "Opening the master"} />
      </div>
    );
  }
  const item = mastering.data;
  if (item.status === "failed" || !item.config) {
    return (
      <div className="mastering-centered mastering-fill">
        <ErrorMessage message={item.error ?? "This master could not be prepared."} />
        <Button
          icon="trash"
          loading={remove.isPending}
          onClick={() => remove.mutate(item.id, { onSuccess: onDeleted })}
        >
          Delete this master
        </Button>
      </div>
    );
  }
  return <Ready {...props} item={item} config={item.config} />;
}

function Ready({
  project,
  tracks,
  item,
  config,
  onRestart,
}: MasterWorkspaceProps & { item: Mastering; config: NonNullable<Mastering["config"]> }) {
  const navigate = useNavigate();
  const controller = usePlaybackController();
  const { session, version } = usePlaybackState();
  const edit = useEditMastering(project.id, item.id);
  const job = useMasteringJob(project.id, item.id);
  const [picked, setPicked] = useState<string | null>(null);
  const [matched, setMatched] = useState(true);
  const [tab, setTab] = useState<RightTab>("chain");
  const wide = useMediaQuery("(min-width: 1080px)");

  const candidate = shownCandidate(item.candidates, picked);
  const reference = useReferenceAnalysis(project.id, item.reference_file);
  const comparison = useReferenceComparison(project.id, item);

  const referenceReport = item.reference_file ? (reference.data ?? null) : null;
  const sides = useMemo(
    () => comparisonSides(project.id, item, candidate, referenceReport),
    [project.id, item, candidate, referenceReport],
  );
  const trims = useMemo(() => loudnessTrims(sideLoudness(sides, candidate)), [sides, candidate]);
  const duration = Math.max(
    0.1,
    ...sides.map(({ playback }) => (playback.offset ?? 0) + playback.duration),
  );

  // What the shared player holds decides what is active; there is no second copy of it.
  const playingKey =
    session?.projectId === project.id && version.kind === "render" ? version.renderId : null;
  const active = sides.find((s) => s.playback.key === playingKey)?.side ?? null;
  const playable = useMemo(
    () =>
      sides.map(({ side, playback }) => ({
        ...playback,
        trimDb: matched ? (trims?.[side] ?? 0) : 0,
      })),
    [sides, matched, trims],
  );

  function listen(side: MasterSide) {
    const chosen = sides.find((s) => s.side === side);
    if (!chosen) return;
    controller.setComparison(playable, chosen.playback.key);
    // A preview of one part is silent outside it, so move the playhead into it.
    const start = chosen.playback.offset ?? 0;
    const { position } = controller.engine;
    if (start > 0 && (position < start || position >= start + chosen.playback.duration)) {
      controller.engine.seek(start);
    }
  }

  // Keep the loaded comparison in step with new files and matched levels. When the master
  // being heard is replaced by another, the new one takes its place at the same position.
  const [lastActive, setLastActive] = useState<MasterSide | null>(active);
  if (active !== null && active !== lastActive) setLastActive(active);
  const wasMaster =
    lastActive === "master" && active === null && item.candidates.some((c) => c.id === playingKey);
  const followKey =
    active !== null
      ? playingKey
      : wasMaster
        ? (sides.find((s) => s.side === "master")?.playback.key ?? null)
        : null;
  useEffect(() => {
    if (followKey) controller.setComparison(playable, followKey);
  }, [controller, playable, followKey]);

  const runEdit = (change: MasteringEdit) => edit.mutate(change);
  const runJob = (next: MasteringJob) => {
    if (next.kind === "render" || next.kind === "region" || next.kind === "alternatives") {
      setPicked(null);
      setTab("masters");
    }
    job.mutate(next);
  };
  const busy = isBusy(item);
  const outdated = candidate?.outdated ?? true;
  const error = edit.error ?? job.error;

  const setup = (
    <Frame title="Settings" icon="sliders">
      <SetupPanel projectId={project.id} item={item} targets={config.targets} onEdit={runEdit} />
    </Frame>
  );
  const middle = (
    <Frame title="Compare" icon="audio-lines">
      <MasterWaveforms
        projectId={project.id}
        item={item}
        candidate={candidate}
        sides={sides}
        duration={duration}
        controller={controller}
        active={active}
        onListen={listen}
        matched={matched}
        onMatchedChange={setMatched}
        trims={trims}
      />
      {reference.error && (
        <p className="ms-error small" role="alert">
          The reference could not be measured: {errorMessage(reference.error)}
        </p>
      )}
      <MasterCharts
        item={item}
        candidate={candidate}
        sides={sides}
        duration={duration}
        comparison={comparison.data ?? null}
      />
    </Frame>
  );
  const right = (
    <section className="ws-panel mw-right" aria-label="Chain, masters, and export">
      <Tabs
        size="sm"
        label="Mastering panels"
        value={tab}
        onValueChange={setTab}
        className="mw-tabs"
        items={[
          { value: "chain", label: "Chain" },
          { value: "masters", label: "Masters" },
          { value: "report", label: "Report" },
          { value: "export", label: "Export" },
          { value: "assistant", label: "Assistant" },
        ]}
      >
        <TabPanel value="chain" className="mw-tab">
          <ChainPanel
            config={config}
            canUndo={item.can_undo}
            busy={edit.isPending}
            onEdit={runEdit}
          />
        </TabPanel>
        <TabPanel value="masters" className="mw-tab">
          <MastersPanel
            candidates={item.candidates}
            shownId={candidate?.id ?? null}
            stale={item.stale !== null}
            working={busy || job.isPending}
            onShow={setPicked}
            onJob={runJob}
            onEdit={runEdit}
          />
        </TabPanel>
        <TabPanel value="report" className="mw-tab">
          <ReportPanel projectId={project.id} item={item} candidate={candidate} />
        </TabPanel>
        <TabPanel value="export" className="mw-tab">
          <ExportPanel
            projectId={project.id}
            item={item}
            candidate={candidate}
            pending={job.isPending && job.variables.kind === "export"}
            onJob={runJob}
          />
        </TabPanel>
        <TabPanel value="assistant" className="mw-tab mw-tab-assistant">
          <AssistantPanel
            projectId={project.id}
            provider={project.settings.ai_provider}
            suggestions={[]}
            busyId={null}
            error={null}
            onAction={() => undefined}
            onOpenSettings={() => void navigate("/settings")}
            tracks={tracks}
          />
        </TabPanel>
      </Tabs>
    </section>
  );

  return (
    <>
      <div className="mw-actions">
        <div className="mw-status" role="status">
          {busy ? (
            <span>Rendering in the background. You can keep working.</span>
          ) : candidate === null ? (
            <span>Listen to the original, then render a first master.</span>
          ) : outdated ? (
            <span className="ms-warn">
              <Icon name="alert" size={14} /> The settings changed. Render again to hear them.
            </span>
          ) : (
            <span>The master matches the current settings.</span>
          )}
        </div>
        <Button
          icon="play"
          disabled={job.isPending}
          title={`Renders ${REGION_SECONDS} seconds from the playhead`}
          onClick={() => {
            const total = item.source_info?.duration_seconds ?? 0;
            const at = active === null ? 0 : controller.engine.position;
            const start = Math.max(0, Math.min(at, total - REGION_SECONDS));
            runJob({ kind: "region", start, duration: Math.min(REGION_SECONDS, total - start) });
          }}
        >
          Preview {REGION_SECONDS} s here
        </Button>
        <Button
          variant="primary"
          icon="sparkles"
          disabled={job.isPending}
          onClick={() => runJob({ kind: "render" })}
        >
          Render master
        </Button>
      </div>
      {item.stale && (
        <p className="ms-banner mw-stale" role="status">
          <Icon name="alert" size={15} />
          <span>{item.stale}</span>
          <Button size="sm" icon="refresh" onClick={() => onRestart(item)}>
            Master the current mix
          </Button>
        </p>
      )}
      {error && (
        <p className="ms-banner ms-error" role="alert">
          <Icon name="error" size={15} /> {errorMessage(error)}
        </p>
      )}
      {wide ? (
        <Columns left={setup} middle={middle} right={right} />
      ) : (
        <div className="mw-stack">
          {middle}
          {setup}
          {right}
        </div>
      )}
    </>
  );
}

function Frame({
  title,
  icon,
  children,
}: {
  title: string;
  icon: "sliders" | "audio-lines";
  children: ReactNode;
}) {
  return (
    <section className="ws-panel" aria-label={title}>
      <header className="ws-panel-header">
        <h2 className="ws-panel-title">
          <Icon name={icon} size={14} />
          <span className="ws-panel-title-text">{title}</span>
        </h2>
      </header>
      <div className="mw-scroll" data-lenis-prevent>
        {children}
      </div>
    </section>
  );
}

function Columns({
  left,
  middle,
  right,
}: {
  left: ReactNode;
  middle: ReactNode;
  right: ReactNode;
}) {
  const layout = useDefaultLayout({
    id: "mixsmith.mastering.layout",
    storage: localStorage,
    onlySaveAfterUserInteractions: true,
  });
  return (
    <Group
      orientation="horizontal"
      className="ws-group"
      resizeTargetMinimumSize={{ coarse: 24, fine: 8 }}
      {...layout}
    >
      <Panel id="setup" className="ws-slot" defaultSize="23%" minSize={230}>
        {left}
      </Panel>
      <Separator className="ws-separator" aria-label="Resize sound settings" />
      <Panel id="compare" className="ws-slot" minSize={380}>
        {middle}
      </Panel>
      <Separator className="ws-separator" aria-label="Resize the chain panel" />
      <Panel id="tools" className="ws-slot" defaultSize="29%" minSize={320}>
        {right}
      </Panel>
    </Group>
  );
}
