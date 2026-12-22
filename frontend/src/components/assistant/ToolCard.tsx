import { AnimatePresence, motion } from "motion/react";
import { useId, useState } from "react";

import type { ToolCallRecord } from "../../api/types";
import { collapse } from "../../design/motion";
import { AudioLines } from "../ui/Feedback";
import { Icon } from "../ui/Icon";
import { useAssistantContext } from "./context";
import { describeTool } from "./format";
import { TrackChip } from "./TrackChip";

const STATE_LABEL = { running: "Working", ok: "Done", failed: "Failed" } as const;

/**
 * One tool call: a readable one-line summary, collapsed by default. Expanding shows the
 * arguments as labelled rows and the result summary the provider returned.
 */
export function ToolCard({ call }: { call: ToolCallRecord }) {
  const { tracks } = useAssistantContext();
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  const view = describeTool(call, tracks);
  const state = call.ok === null ? "running" : call.ok ? "ok" : "failed";
  const targets = view.trackIds
    .map((id) => tracks.find((t) => t.id === id))
    .filter((t) => t !== undefined);

  return (
    <li className="ai-tool" data-state={state}>
      <button
        type="button"
        className="ai-tool-head"
        aria-expanded={open}
        aria-controls={detailsId}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="ai-tool-icon">
          <Icon name={view.icon} size={15} active={state === "running"} />
        </span>
        <span className="ai-tool-title">
          {targets.map((track) => (
            <TrackChip key={track.id} track={track} />
          ))}
          {view.master && <span className="tag tag-neutral">Master bus</span>}
          <span>{view.title}</span>
        </span>
        <span className="ai-tool-state">
          {state === "running" ? (
            <AudioLines size={14} />
          ) : (
            <Icon name={state === "ok" ? "check" : "error"} size={14} />
          )}
          <span className={state === "running" ? "visually-hidden" : "ai-tool-state-label"}>
            {STATE_LABEL[state]}
          </span>
        </span>
        <Icon name="chevron-down" size={14} className="ai-tool-chevron" />
      </button>
      {state === "failed" && call.summary && <p className="ai-tool-error">{call.summary}</p>}
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            id={detailsId}
            className="ai-tool-details"
            variants={collapse}
            initial="collapsed"
            animate="expanded"
            exit="collapsed"
          >
            <dl>
              <div>
                <dt>Tool</dt>
                <dd className="tech">{call.name}</dd>
              </div>
              {view.details.map((row) => (
                <div key={row.label}>
                  <dt>{row.label}</dt>
                  <dd>{row.value}</dd>
                </div>
              ))}
              {call.summary && state !== "failed" && (
                <div>
                  <dt>Result</dt>
                  <dd className="ai-tool-summary">{call.summary}</dd>
                </div>
              )}
            </dl>
          </motion.div>
        )}
      </AnimatePresence>
    </li>
  );
}
