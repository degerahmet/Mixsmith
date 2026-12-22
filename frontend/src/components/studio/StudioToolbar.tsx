import { useRef } from "react";
import { Link } from "react-router";

import type { PlaybackEngine } from "../../audio/engine";
import { formatTime } from "../../audio/format";
import { useAnimationFrame } from "../../audio/usePlayback";
import { AUDIO_ACCEPT, renderFileUrl } from "../../api/audio";
import { errorMessage } from "../../api/client";
import type { AudioSession, Render } from "../../api/types";

function TimeDisplay({ engine, duration }: { engine: PlaybackEngine; duration: number }) {
  const current = useRef<HTMLSpanElement | null>(null);
  useAnimationFrame(() => {
    if (current.current) current.current.textContent = formatTime(engine.position);
  });
  return (
    <span className="time" aria-label="Playback position">
      <span ref={current}>0:00.000</span>
      <span className="time-total"> / {formatTime(duration)}</span>
    </span>
  );
}

interface StudioToolbarProps {
  projectId: string;
  projectName: string;
  sessions: AudioSession[];
  sessionId: number;
  onSessionChange: (id: number) => void;
  engine: PlaybackEngine;
  playing: boolean;
  duration: number;
  canPlay: boolean;
  importing: boolean;
  onImport: (files: File[]) => void;
  exportRender: Render | undefined;
  exportError: Error | null;
  canExport: boolean;
  onExport: () => void;
  onOpenSettings: () => void;
  assistantOpen: boolean;
  onToggleAssistant: () => void;
}

export function StudioToolbar({
  projectId,
  projectName,
  sessions,
  sessionId,
  onSessionChange,
  engine,
  playing,
  duration,
  canPlay,
  importing,
  onImport,
  exportRender,
  exportError,
  canExport,
  onExport,
  onOpenSettings,
  assistantOpen,
  onToggleAssistant,
}: StudioToolbarProps) {
  const fileInput = useRef<HTMLInputElement | null>(null);
  const exporting = exportRender?.status === "queued" || exportRender?.status === "running";

  return (
    <header className="toolbar">
      <div className="toolbar-group toolbar-left">
        <Link to="/projects" className="brand" aria-label="Mixsmith, back to projects">
          Mixsmith
        </Link>
        <span className="toolbar-divider" aria-hidden="true" />
        <h1 className="toolbar-title" title={projectName}>
          {projectName}
        </h1>
        {sessions.length > 1 ? (
          <select
            className="toolbar-select"
            aria-label="Session"
            value={sessionId}
            onChange={(event) => onSessionChange(Number(event.target.value))}
          >
            {sessions.map((session) => (
              <option key={session.id} value={session.id}>
                {session.name}
              </option>
            ))}
          </select>
        ) : (
          <span className="toolbar-session">{sessions[0]?.name}</span>
        )}
      </div>

      <div className="toolbar-group transport" role="group" aria-label="Transport">
        <button
          type="button"
          className="btn btn-icon"
          aria-label="Stop"
          disabled={!canPlay}
          onClick={() => engine.stop()}
        >
          <span className="icon-stop" aria-hidden="true" />
        </button>
        <button
          type="button"
          className="btn btn-icon btn-play"
          aria-label={playing ? "Pause" : "Play"}
          aria-keyshortcuts="Space"
          disabled={!canPlay}
          onClick={() => (playing ? engine.pause() : void engine.play())}
        >
          <span className={playing ? "icon-pause" : "icon-play"} aria-hidden="true" />
        </button>
        <TimeDisplay engine={engine} duration={duration} />
      </div>

      <div className="toolbar-group toolbar-right">
        <input
          ref={fileInput}
          type="file"
          accept={AUDIO_ACCEPT}
          multiple
          hidden
          onChange={(event) => {
            const files = Array.from(event.target.files ?? []);
            event.target.value = "";
            if (files.length > 0) onImport(files);
          }}
        />
        <button
          type="button"
          className="btn"
          disabled={importing}
          onClick={() => fileInput.current?.click()}
        >
          {importing ? "Importing..." : "Import audio"}
        </button>
        <div className="export">
          <button
            type="button"
            className="btn btn-primary"
            disabled={!canExport || exporting}
            onClick={onExport}
          >
            {exporting ? "Exporting..." : "Export"}
          </button>
          <span className="export-status" role="status">
            {exporting && <span className="spinner spinner-tiny" aria-hidden="true" />}
            {exportRender?.status === "done" && (
              <a href={renderFileUrl(projectId, exportRender.id)} download>
                Download {exportRender.format.toUpperCase()}
              </a>
            )}
            {exportRender?.status === "failed" && (
              <span className="text-danger" title={exportRender.error ?? undefined}>
                Export failed: {exportRender.error}
              </span>
            )}
            {exportError && <span className="text-danger">{errorMessage(exportError)}</span>}
          </span>
        </div>
        <button type="button" className="btn" onClick={onOpenSettings}>
          Settings
        </button>
        <button
          type="button"
          className="btn"
          aria-pressed={assistantOpen}
          onClick={onToggleAssistant}
        >
          Assistant
        </button>
      </div>
    </header>
  );
}
