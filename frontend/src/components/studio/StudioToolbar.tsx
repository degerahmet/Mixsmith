import { type ReactNode, useRef } from "react";
import { Link } from "react-router";

import { AUDIO_ACCEPT, renderFileUrl } from "../../api/audio";
import { errorMessage } from "../../api/client";
import type { AudioSession, Render } from "../../api/types";
import { Button, ButtonLink, IconButton } from "../ui/Button";
import { AudioLines } from "../ui/Feedback";
import { Icon } from "../ui/Icon";
import { Tooltip } from "../ui/Tooltip";

interface StudioToolbarProps {
  projectId: string;
  projectName: string;
  sessions: AudioSession[];
  sessionId: number;
  onSessionChange: (id: number) => void;
  importing: boolean;
  onImport: (files: File[]) => void;
  exportRender: Render | undefined;
  exportError: Error | null;
  canExport: boolean;
  onExport: () => void;
  onOpenSettings: () => void;
  /** Agent Only: full-size conversation with a channel rail. */
  agentMode: boolean;
  onToggleAgent: () => void;
  /** The workspace View menu (left out on narrow screens). */
  viewMenu?: ReactNode;
}

/**
 * Project header: where you are, the session, the project-wide actions, the layout (View
 * menu and Agent Only), and the link to mastering.
 */
export function StudioToolbar({
  projectId,
  projectName,
  sessions,
  sessionId,
  onSessionChange,
  importing,
  onImport,
  exportRender,
  exportError,
  canExport,
  onExport,
  onOpenSettings,
  agentMode,
  onToggleAgent,
  viewMenu,
}: StudioToolbarProps) {
  const fileInput = useRef<HTMLInputElement | null>(null);
  const exporting = exportRender?.status === "queued" || exportRender?.status === "running";

  return (
    <header className="toolbar">
      <div className="toolbar-group toolbar-left">
        <Tooltip content="All projects" side="bottom">
          <Link to="/projects" className="toolbar-home" aria-label="Back to projects">
            <Icon name="chevron-left" size={18} />
          </Link>
        </Tooltip>
        <div className="toolbar-heading">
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
        <Button
          variant="ghost"
          icon="upload"
          loading={importing}
          onClick={() => fileInput.current?.click()}
        >
          {importing ? "Importing..." : "Import audio"}
        </Button>
        <div className="export">
          <span className="export-status" role="status">
            {exporting && (
              <>
                <AudioLines size={14} /> Rendering
              </>
            )}
            {exportRender?.status === "done" && (
              <a
                className="btn btn-soft btn-sm"
                href={renderFileUrl(projectId, exportRender.id)}
                download
              >
                <Icon name="download" size={15} />
                Download {exportRender.format.toUpperCase()}
              </a>
            )}
            {exportRender?.status === "failed" && (
              <span className="text-danger" title={exportRender.error ?? undefined}>
                <Icon name="error" size={14} /> Export failed
              </span>
            )}
            {exportError && (
              <span className="text-danger">
                <Icon name="error" size={14} /> {errorMessage(exportError)}
              </span>
            )}
          </span>
          <Button
            variant="primary"
            icon="disc"
            disabled={!canExport}
            loading={exporting}
            onClick={onExport}
          >
            {exporting ? "Exporting..." : "Export"}
          </Button>
        </div>
        <span className="toolbar-divider" aria-hidden="true" />
        <Button
          variant={agentMode ? "soft" : "ghost"}
          icon={agentMode ? "layers" : "sparkles"}
          aria-pressed={agentMode}
          className="toolbar-agent"
          onClick={onToggleAgent}
        >
          {agentMode ? "Back to Studio" : "Agent Only"}
        </Button>
        {viewMenu}
        <ButtonLink to={`/studio/${projectId}/master`} variant="ghost" icon="gauge">
          Master
        </ButtonLink>
        <IconButton icon="settings" label="Project settings" onClick={onOpenSettings} />
      </div>
    </header>
  );
}
