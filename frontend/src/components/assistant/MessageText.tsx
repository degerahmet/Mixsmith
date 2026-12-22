import { Fragment } from "react";

import { splitMentions } from "./format";
import { TrackChip } from "./TrackChip";
import { useAssistantContext } from "./context";

/** Reply or message text with track names shown as colored chips. */
export function MessageText({ text }: { text: string }) {
  const { tracks } = useAssistantContext();
  const paragraphs = text.split(/\n{2,}/).filter((p) => p.trim().length > 0);
  return (
    <div className="ai-text">
      {paragraphs.map((paragraph, index) => (
        <p key={index}>
          {splitMentions(paragraph, tracks).map((part, i) =>
            part.kind === "track" ? (
              <TrackChip key={i} track={part.track} label={part.text} />
            ) : (
              <Fragment key={i}>{part.text}</Fragment>
            ),
          )}
        </p>
      ))}
    </div>
  );
}
