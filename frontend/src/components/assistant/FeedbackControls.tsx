import { AnimatePresence, motion } from "motion/react";
import { useId, useState } from "react";

import { collapse } from "../../design/motion";
import { Button, IconButton } from "../ui/Button";
import { useMessageFeedback } from "./feedback";

/** Like or dislike a reply, with an optional comment. Saved on this device only. */
export function FeedbackControls({
  conversationId,
  messageId,
}: {
  conversationId: string;
  messageId: string;
}) {
  const [feedback, save] = useMessageFeedback(conversationId, messageId);
  const [editing, setEditing] = useState(false);
  const [comment, setComment] = useState(feedback?.comment ?? "");
  const inputId = useId();

  function rate(rating: "up" | "down") {
    if (feedback?.rating === rating) {
      save(null);
      setEditing(false);
      return;
    }
    save({ rating, comment: feedback?.comment ?? "" });
    setComment(feedback?.comment ?? "");
    setEditing(true);
  }

  return (
    <div className="ai-feedback">
      <div className="ai-feedback-row">
        <IconButton
          icon="thumbs-up"
          label="Good reply"
          size="sm"
          aria-pressed={feedback?.rating === "up"}
          className={feedback?.rating === "up" ? "is-on" : undefined}
          onClick={() => rate("up")}
        />
        <IconButton
          icon="thumbs-down"
          label="Not helpful"
          size="sm"
          aria-pressed={feedback?.rating === "down"}
          className={feedback?.rating === "down" ? "is-on" : undefined}
          onClick={() => rate("down")}
        />
        {feedback && !editing && (
          <button type="button" className="ai-link" onClick={() => setEditing(true)}>
            {feedback.comment ? "Edit note" : "Add a note"}
          </button>
        )}
        {feedback && <span className="type-caption muted">Saved on this device</span>}
      </div>
      <AnimatePresence initial={false}>
        {feedback && editing && (
          <motion.form
            className="ai-feedback-form"
            variants={collapse}
            initial="collapsed"
            animate="expanded"
            exit="collapsed"
            onSubmit={(event) => {
              event.preventDefault();
              save({ rating: feedback.rating, comment: comment.trim() });
              setEditing(false);
            }}
          >
            <label htmlFor={inputId} className="visually-hidden">
              Note about this reply (saved on this device)
            </label>
            <input
              id={inputId}
              className="ai-feedback-input"
              value={comment}
              maxLength={500}
              placeholder={
                feedback.rating === "up" ? "What worked? (optional)" : "What was off? (optional)"
              }
              onChange={(event) => setComment(event.target.value)}
            />
            <Button type="submit" size="sm" variant="secondary">
              Save
            </Button>
          </motion.form>
        )}
      </AnimatePresence>
    </div>
  );
}
