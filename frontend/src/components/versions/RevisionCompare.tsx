import { useEffect, useState } from "react";

import { errorMessage } from "../../api/client";
import type { Revision } from "../../api/types";
import { usePlaybackController, usePlaybackState, versionKey } from "../../audio/playback";
import { useRevisionComparison } from "../../hooks/useVersions";
import { useLoudnessMatch } from "../mastering/useLoudnessMatch";
import { ErrorMessage, Loading } from "../Status";
import { Button, IconButton } from "../ui/Button";
import { Switch } from "../ui/Controls";
import { formatMetric, metricLabel, revisionName, revisionPlayback } from "./revision";

interface RevisionCompareProps {
  projectId: string;
  sessionId: number;
  a: string;
  b: string;
  onRender: (id: string) => void;
  onClose: () => void;
}

/** Two versions side by side: synchronized listening, settings, and measurements. */
export function RevisionCompare({
  projectId,
  sessionId,
  a,
  b,
  onRender,
  onClose,
}: RevisionCompareProps) {
  const comparison = useRevisionComparison(projectId, sessionId, a, b);
  const controller = usePlaybackController();
  const { version, pending } = usePlaybackState();
  const [matched, setMatched] = useState(true);
  const data = comparison.data;

  // Load both previews ahead, so that switching is instant.
  useEffect(() => {
    for (const revision of data ? [data.a, data.b] : []) {
      const playback = revisionPlayback(revision);
      if (playback) controller.prepareVersion(playback);
    }
  }, [controller, data]);

  const match = data?.loudness_match;
  const louder = match?.available && match.attenuate ? data?.[match.attenuate] : undefined;
  useLoudnessMatch(
    controller,
    matched ? (louder?.preview.render_id ?? null) : null,
    match?.db ?? 0,
  );

  if (comparison.isError) {
    return <ErrorMessage message={errorMessage(comparison.error)} onRetry={comparison.refetch} />;
  }
  if (!data || !match) return <Loading label="Comparing versions" />;

  const playing = versionKey(version);

  function side(letter: "A" | "B", revision: Revision) {
    const playback = revisionPlayback(revision);
    const active = playback !== null && playing === versionKey(playback);
    if (!playback) {
      const rendering = revision.preview.state === "rendering";
      return (
        <Button size="sm" loading={rendering} onClick={() => onRender(revision.id)}>
          {rendering ? `Rendering ${letter}` : `Render ${letter} to listen`}
        </Button>
      );
    }
    return (
      <Button
        size="sm"
        variant={active ? "soft" : "ghost"}
        aria-pressed={active}
        loading={pending !== null && versionKey(pending) === versionKey(playback)}
        onClick={() => controller.setVersion(playback)}
      >
        {letter} · {revisionName(revision)}
      </Button>
    );
  }

  return (
    <section className="vh-compare" aria-label="Compare versions">
      <header className="vh-compare-head">
        <h3 className="section-label">Compare</h3>
        <IconButton icon="x" size="sm" label="Close comparison" onClick={onClose} />
      </header>
      <div className="vh-compare-sides" role="group" aria-label="Listen to">
        {side("A", data.a)}
        {side("B", data.b)}
      </div>
      {data.playable && (
        <Switch
          checked={matched && match.available}
          onCheckedChange={setMatched}
          disabled={!match.available}
          label={
            match.available && match.attenuate && match.db >= 0.05
              ? `Match loudness (−${match.db.toFixed(1)} dB on ${match.attenuate.toUpperCase()})`
              : "Match loudness"
          }
          description={
            match.available
              ? "For this comparison only. Files and exports do not change."
              : (match.reason ?? undefined)
          }
        />
      )}
      {!data.playable && data.reason && <p className="type-caption muted">{data.reason}</p>}
      {data.changes.length > 0 ? (
        <ul className="vh-changes">
          {data.changes.map((change) => (
            <li key={change}>{change}</li>
          ))}
        </ul>
      ) : (
        <p className="type-caption muted">Both versions have the same settings.</p>
      )}
      {data.metrics.some((metric) => metric.a !== null && metric.b !== null) && (
        <table className="vh-metrics">
          <thead>
            <tr>
              <th scope="col">Measured</th>
              <th scope="col">A</th>
              <th scope="col">B</th>
              <th scope="col">Change</th>
            </tr>
          </thead>
          <tbody>
            {data.metrics.map((metric) => (
              <tr key={metric.name}>
                <th scope="row">{metricLabel(metric.name)}</th>
                <td className="tech">{formatMetric(metric.name, metric.a)}</td>
                <td className="tech">{formatMetric(metric.name, metric.b)}</td>
                <td className="tech">{formatMetric(metric.name, metric.delta, true)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
