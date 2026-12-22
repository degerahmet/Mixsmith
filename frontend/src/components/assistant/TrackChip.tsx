import type { Track } from "../../api/types";
import { CATEGORY_ICONS, CATEGORY_LABELS, trackStyle } from "../../design/trackColors";
import { Icon } from "../ui/Icon";
import { useAssistantContext } from "./context";

/**
 * A track named in the conversation: its color, its emoji (or category icon), and its name
 * as text, so identity never rests on color alone.
 */
export function TrackChip({
  track,
  label,
  onRemove,
}: {
  track: Track;
  /** Text to show instead of the track name (the words used in a reply). */
  label?: string;
  onRemove?: () => void;
}) {
  const { colorOf } = useAssistantContext();
  const info = colorOf(track);
  return (
    <span className="ai-track-chip" style={trackStyle(info.color)}>
      {info.emoji ? (
        <span className="ai-track-emoji" aria-hidden="true">
          {info.emoji}
        </span>
      ) : (
        <Icon name={CATEGORY_ICONS[info.category]} size={13} />
      )}
      <span className="ai-track-name">{label ?? track.name}</span>
      <span className="visually-hidden"> ({CATEGORY_LABELS[info.category]})</span>
      {onRemove && (
        <button
          type="button"
          className="ai-chip-remove"
          aria-label={`Remove ${track.name} from the message`}
          onClick={onRemove}
        >
          <Icon name="x" size={12} />
        </button>
      )}
    </span>
  );
}
