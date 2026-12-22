import { type FormEvent, type KeyboardEvent, type ReactElement, useRef, useState } from "react";

import {
  CATEGORY_COLORS,
  CATEGORY_LABELS,
  COLOR_LABELS,
  isSingleEmoji,
  setTrackColor,
  setTrackEmoji,
  TRACK_COLORS,
  TRACK_EMOJI,
  type TrackColorInfo,
  trackStyle,
} from "../../design/trackColors";
import { Icon } from "../ui/Icon";
import { Popover } from "../ui/Menu";

interface TrackColorPickerProps {
  projectId: string;
  trackId: number;
  trackName: string;
  info: TrackColorInfo;
  /** Replace the default color dot trigger. */
  trigger?: ReactElement;
}

interface EditorProps {
  projectId: string;
  trackId: number;
  trackName: string;
  info: TrackColorInfo;
}

/** Arrow-key navigation inside a grid of buttons (radio group). */
function gridKeys(
  event: KeyboardEvent<HTMLDivElement>,
  nodes: (HTMLButtonElement | null)[],
  columns: number,
) {
  const keys: Record<string, number> = {
    ArrowRight: 1,
    ArrowDown: columns,
    ArrowLeft: -1,
    ArrowUp: -columns,
  };
  const step = keys[event.key];
  if (step === undefined) return;
  event.preventDefault();
  const current = nodes.findIndex((node) => node === document.activeElement);
  const next = (current + step + nodes.length) % nodes.length;
  nodes[next]?.focus();
}

/**
 * Color and emoji for one track, saved on this machine only. Both grids are radio groups:
 * arrow keys move, Enter or Space picks. Any single emoji can be typed as well.
 */
export function TrackAppearanceEditor({ projectId, trackId, trackName, info }: EditorProps) {
  const swatches = useRef<(HTMLButtonElement | null)[]>([]);
  const emojiButtons = useRef<(HTMLButtonElement | null)[]>([]);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const emojiChecked = (emoji: string) => info.emoji === emoji;
  const anyCurated = TRACK_EMOJI.some((emoji) => emojiChecked(emoji));

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isSingleEmoji(text)) {
      setError("Enter one emoji.");
      return;
    }
    setTrackEmoji(projectId, trackId, text);
    setText("");
    setError(null);
  }

  return (
    <div className="stack-sm color-picker appearance-picker">
      <p className="type-label">Track color</p>
      <div
        className="swatches"
        role="radiogroup"
        aria-label={`Color of ${trackName}`}
        onKeyDown={(event) => gridKeys(event, swatches.current, 4)}
      >
        {TRACK_COLORS.map((color, index) => (
          <button
            key={color}
            ref={(node) => void (swatches.current[index] = node)}
            type="button"
            role="radio"
            className="swatch"
            style={trackStyle(color)}
            aria-checked={info.color === color}
            aria-label={COLOR_LABELS[color]}
            title={COLOR_LABELS[color]}
            tabIndex={info.color === color ? 0 : -1}
            onClick={() => setTrackColor(projectId, trackId, color)}
          >
            {info.color === color && <Icon name="check" size={14} animation="none" />}
          </button>
        ))}
      </div>

      <p className="type-label">Emoji</p>
      <div
        className="emoji-grid"
        role="radiogroup"
        aria-label={`Emoji of ${trackName}`}
        onKeyDown={(event) => gridKeys(event, emojiButtons.current, 8)}
      >
        {TRACK_EMOJI.map((emoji, index) => (
          <button
            key={emoji}
            ref={(node) => void (emojiButtons.current[index] = node)}
            type="button"
            role="radio"
            className="emoji-option"
            aria-checked={emojiChecked(emoji)}
            aria-label={emoji}
            tabIndex={emojiChecked(emoji) || (!anyCurated && index === 0) ? 0 : -1}
            onClick={() => setTrackEmoji(projectId, trackId, emoji)}
          >
            {emoji}
          </button>
        ))}
      </div>
      <form className="emoji-custom" onSubmit={submit} noValidate>
        <label className="visually-hidden" htmlFor={`emoji-${trackId}`}>
          Any emoji for {trackName}
        </label>
        <input
          id={`emoji-${trackId}`}
          className="input emoji-input"
          value={text}
          placeholder="Any emoji"
          maxLength={16}
          autoComplete="off"
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? `emoji-${trackId}-error` : undefined}
          onChange={(event) => {
            setText(event.target.value);
            setError(null);
          }}
        />
        <button type="submit" className="btn btn-secondary btn-sm" disabled={!text.trim()}>
          Use
        </button>
      </form>
      {error && (
        <p id={`emoji-${trackId}-error`} className="field-error" role="alert">
          {error}
        </p>
      )}

      <button
        type="button"
        className="btn btn-ghost btn-sm"
        disabled={!info.custom && !info.emoji}
        onClick={() => {
          setTrackColor(projectId, trackId, null);
          setTrackEmoji(projectId, trackId, null);
        }}
      >
        <Icon name="reset" size={14} />
        Reset to default ({COLOR_LABELS[CATEGORY_COLORS[info.category]]},{" "}
        {CATEGORY_LABELS[info.category].toLowerCase()} icon)
      </button>
      <p className="field-hint">Saved on this computer only.</p>
    </div>
  );
}

/**
 * A color dot (showing the track's emoji when one is set) that opens the color and emoji
 * picker. The choice is stored on this machine only.
 */
export function TrackColorPicker({
  projectId,
  trackId,
  trackName,
  info,
  trigger,
}: TrackColorPickerProps) {
  return (
    <Popover
      label={`Color and emoji of ${trackName}`}
      side="right"
      align="start"
      trigger={
        trigger ?? (
          <button
            type="button"
            className="track-color-dot"
            data-emoji={info.emoji ? true : undefined}
            style={trackStyle(info.color)}
            aria-label={`Color of ${trackName}: ${COLOR_LABELS[info.color]}${
              info.emoji ? ", with emoji" : ""
            }. Change color or emoji`}
          >
            {info.emoji && (
              <span className="track-color-dot-emoji" aria-hidden="true">
                {info.emoji}
              </span>
            )}
          </button>
        )
      }
    >
      <TrackAppearanceEditor
        projectId={projectId}
        trackId={trackId}
        trackName={trackName}
        info={info}
      />
    </Popover>
  );
}
