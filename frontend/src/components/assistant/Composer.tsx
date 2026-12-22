import { AnimatePresence, motion } from "motion/react";
import { type KeyboardEvent, useId, useLayoutEffect, useRef } from "react";

import type { Render, Track } from "../../api/types";
import { spring } from "../../design/motion";
import type { AssistantAttachment } from "../../hooks/useAssistant";
import { IconButton } from "../ui/Button";
import { Icon } from "../ui/Icon";
import { Menu, MenuItem, MenuLabel, MenuSeparator } from "../ui/Menu";
import { renderLabel } from "./format";
import { TrackChip } from "./TrackChip";

const MAX_CHARS = 8000;

export interface ComposerReference {
  attachment: AssistantAttachment;
  track?: Track;
  onRemove: () => void;
}

interface ComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onStop: () => void;
  streaming: boolean;
  /** Why sending is not possible right now, or null. */
  blocked: string | null;
  busy: boolean;
  placeholder: string;
  references: ComposerReference[];
  attachableTracks: Track[];
  attachableRenders: Render[];
  onAttach: (attachment: AssistantAttachment) => void;
}

/**
 * The message box: grows with its text, Enter sends, Shift+Enter adds a line, Escape stops
 * a running reply. References are project tracks or renders, sent as names and ids only.
 */
export function Composer({
  value,
  onChange,
  onSubmit,
  onStop,
  streaming,
  blocked,
  busy,
  placeholder,
  references,
  attachableTracks,
  attachableRenders,
  onAttach,
}: ComposerProps) {
  const inputId = useId();
  const hintId = useId();
  const textarea = useRef<HTMLTextAreaElement>(null);

  useLayoutEffect(() => {
    const element = textarea.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = `${Math.min(element.scrollHeight, 220)}px`;
  }, [value]);

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (!streaming) onSubmit();
    } else if (event.key === "Escape" && streaming) {
      event.preventDefault();
      onStop();
    }
  }

  const canSend = value.trim().length > 0 && !blocked && !busy && !streaming;
  const attachedTracks = new Set(
    references.filter((r) => r.attachment.kind === "track").map((r) => r.attachment.id),
  );
  const attachedRenders = new Set(
    references.filter((r) => r.attachment.kind === "render").map((r) => r.attachment.id),
  );
  const freeTracks = attachableTracks.filter((t) => !attachedTracks.has(t.id));
  const freeRenders = attachableRenders.filter((r) => !attachedRenders.has(r.id));

  return (
    <form
      className="ai-composer"
      onSubmit={(event) => {
        event.preventDefault();
        if (canSend) onSubmit();
      }}
    >
      {references.length > 0 && (
        <ul className="ai-composer-refs" aria-label="References sent with the message">
          {references.map((ref) => (
            <li key={`${ref.attachment.kind}-${ref.attachment.id}`}>
              {ref.track ? (
                <TrackChip track={ref.track} onRemove={ref.onRemove} />
              ) : (
                <span className="ai-ref-chip">
                  <Icon name={ref.attachment.kind === "render" ? "disc" : "music"} size={13} />
                  <span>{ref.attachment.name}</span>
                  <button
                    type="button"
                    className="ai-chip-remove"
                    aria-label={`Remove ${ref.attachment.name} from the message`}
                    onClick={ref.onRemove}
                  >
                    <Icon name="x" size={12} />
                  </button>
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      <label htmlFor={inputId} className="visually-hidden">
        Message the assistant
      </label>
      <textarea
        id={inputId}
        ref={textarea}
        rows={1}
        maxLength={MAX_CHARS}
        value={value}
        placeholder={placeholder}
        aria-describedby={hintId}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={onKeyDown}
      />
      <span id={hintId} className="visually-hidden">
        Enter sends, Shift+Enter adds a new line, Escape stops a running reply.
      </span>
      <div className="ai-composer-bar">
        <Menu
          align="start"
          trigger={
            <IconButton
              icon="plus"
              label="Reference a track or render (names only, never audio)"
              size="sm"
              disabled={freeTracks.length === 0 && freeRenders.length === 0}
            />
          }
        >
          <MenuLabel>Reference by name. Audio is never sent.</MenuLabel>
          {freeTracks.length > 0 && <MenuLabel>Tracks</MenuLabel>}
          {freeTracks.map((track) => (
            <MenuItem
              key={`t${track.id}`}
              icon="music"
              onSelect={() => onAttach({ kind: "track", id: track.id, name: track.name })}
            >
              {track.name}
            </MenuItem>
          ))}
          {freeTracks.length > 0 && freeRenders.length > 0 && <MenuSeparator />}
          {freeRenders.length > 0 && <MenuLabel>Renders</MenuLabel>}
          {freeRenders.map((render) => (
            <MenuItem
              key={`r${render.id}`}
              icon={render.kind === "export" ? "download" : "disc"}
              onSelect={() =>
                onAttach({ kind: "render", id: render.id, name: renderLabel(render) })
              }
            >
              {renderLabel(render)}
            </MenuItem>
          ))}
        </Menu>
        {blocked && <span className="ai-composer-note">{blocked}</span>}
        <span className="ai-composer-spacer" />
        <AnimatePresence mode="popLayout" initial={false}>
          {streaming ? (
            <motion.span
              key="stop"
              initial={{ scale: 0.6, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              exit={{ scale: 0.6, opacity: 0 }}
              transition={spring.snappy}
            >
              <button
                type="button"
                className="ai-send ai-stop"
                onClick={onStop}
                aria-label="Stop the reply"
              >
                <Icon name="stop" size={15} />
              </button>
            </motion.span>
          ) : (
            <motion.span
              key="send"
              initial={{ scale: 0.6, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              exit={{ scale: 0.6, opacity: 0 }}
              transition={spring.snappy}
            >
              <button
                type="submit"
                className="ai-send"
                disabled={!canSend}
                aria-label="Send message"
              >
                <Icon name="send" size={16} />
              </button>
            </motion.span>
          )}
        </AnimatePresence>
      </div>
    </form>
  );
}
