import { useId } from "react";

import type { ImportInspection, ImportTrack, MissingAsset } from "../../api/types";
import { formatTime } from "../../audio/format";
import { Icon } from "../ui/Icon";
import { ImportReportView } from "./ImportReportView";

const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;

function levels(track: ImportTrack): string {
  const parts = [`${track.gain_db > 0 ? "+" : ""}${track.gain_db.toFixed(1)} dB`];
  if (track.pan !== 0) {
    parts.push(`${track.pan < 0 ? "L" : "R"}${Math.round(Math.abs(track.pan) * 100)}`);
  }
  if (track.mute) parts.push("muted");
  if (track.solo) parts.push("solo");
  return parts.join(" · ");
}

function MissingAudio({
  asset,
  files,
  chosen,
  onChoose,
}: {
  asset: MissingAsset;
  files: string[];
  chosen: string;
  onChoose: (path: string) => void;
}) {
  const id = useId();
  const others = files.filter((path) => !asset.candidates.includes(path));
  return (
    <li className="import-missing-item">
      <label htmlFor={id}>
        <span className="file-name" title={asset.reference}>
          {fileName(asset.reference)}
        </span>
        <span className="muted small">
          {asset.candidates.length > 1 ? "Several files have this name" : "Not found"} ·{" "}
          {asset.tracks.join(", ")}
        </span>
      </label>
      <select id={id} value={chosen} onChange={(event) => onChoose(event.target.value)}>
        <option value="">Leave out</option>
        {asset.candidates.length > 0 && (
          <optgroup label="Same name">
            {asset.candidates.map((path) => (
              <option key={path}>{path}</option>
            ))}
          </optgroup>
        )}
        {others.length > 0 && (
          <optgroup label="Other files">
            {others.map((path) => (
              <option key={path}>{path}</option>
            ))}
          </optgroup>
        )}
      </select>
    </li>
  );
}

/** What an import will create, before anything is created. */
export function ImportReview({
  inspection,
  relink,
  onRelink,
}: {
  inspection: ImportInspection;
  relink: Record<string, string>;
  onRelink: (reference: string, path: string) => void;
}) {
  const { tracks, missing, files } = inspection;
  const audio = files.filter((file) => file.duration_seconds !== null).map((file) => file.path);
  const broken = files.filter((file) => file.error !== null);
  const facts = [
    inspection.kind === "project"
      ? [inspection.application, inspection.version].filter(Boolean).join(" ")
      : null,
    `${tracks.length} ${tracks.length === 1 ? "track" : "tracks"}`,
    formatTime(inspection.duration_seconds, false),
    `${inspection.sample_rate / 1000} kHz`,
    inspection.tempo && `${Math.round(inspection.tempo * 100) / 100} BPM`,
    inspection.time_signature,
  ].filter(Boolean);

  return (
    <>
      <p className="import-facts tech">{facts.join(" · ")}</p>

      {missing.length > 0 && (
        <section className="import-missing" aria-label="Missing audio">
          <p>
            <Icon name="alert" size={15} />
            {missing.length === 1 ? "One audio file is" : `${missing.length} audio files are`} not
            clear. Add the files, choose replacements, or go on without them.
          </p>
          <ul>
            {missing.map((asset) => (
              <MissingAudio
                key={asset.reference}
                asset={asset}
                files={audio}
                chosen={relink[asset.reference] ?? ""}
                onChoose={(path) => onRelink(asset.reference, path)}
              />
            ))}
          </ul>
        </section>
      )}

      {broken.length > 0 && (
        <ul className="import-warnings" aria-label="Files that cannot be read">
          {broken.map((file) => (
            <li key={file.path}>
              <Icon name="alert" size={15} />
              {fileName(file.path)}: {file.error}
            </li>
          ))}
        </ul>
      )}

      <ul className="import-tracks" aria-label="Tracks to import">
        {tracks.map((track, index) => (
          <li key={`${track.name}-${index}`} data-status={track.status}>
            <span className="import-track-name">
              {track.group && <span className="muted">{track.group} / </span>}
              {track.name}
            </span>
            <span className="muted small tech">
              {track.status === "missing" ? "No audio" : levels(track)}
            </span>
            <span className="muted small">
              {track.status === "missing"
                ? "Left out"
                : track.status === "partial"
                  ? "Some audio missing"
                  : track.rendered
                    ? `${track.clips} ${track.clips === 1 ? "clip" : "clips"} to one stem`
                    : "Original file"}
            </span>
          </li>
        ))}
      </ul>

      <ImportReportView findings={inspection.findings} />
    </>
  );
}
