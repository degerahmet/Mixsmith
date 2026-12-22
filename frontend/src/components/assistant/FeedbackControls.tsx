import { AnimatePresence, motion } from "motion/react";
import { useEffect, useId, useState } from "react";

import { errorMessage } from "../../api/client";
import type { Feedback, FeedbackInput, FeedbackRating, FeedbackTarget } from "../../api/types";
import { collapse } from "../../design/motion";
import { useFeedback } from "../../hooks/useFeedback";
import { Button, IconButton } from "../ui/Button";
import { Checkbox } from "../ui/Controls";
import { Icon } from "../ui/Icon";
import { DIMENSIONS, forgetLegacyFeedback, legacyFeedback, nextWish } from "./feedback";

const NAMES: Record<FeedbackTarget, { good: string; bad: string }> = {
  message: { good: "Good reply", bad: "Not helpful" },
  render: { good: "I like how this sounds", bad: "I don't like how this sounds" },
  revision: { good: "I like how this sounds", bad: "I don't like how this sounds" },
};

function toInput(
  rating: FeedbackRating,
  conversationId: string | undefined,
  previous?: Feedback,
): FeedbackInput {
  return {
    rating,
    kind: previous?.kind ?? "creative",
    comment: previous?.comment ?? "",
    wishes: previous?.wishes ?? [],
    ...(conversationId ? { conversation_id: conversationId } : {}),
  };
}

/** Details of one rating: a note, wishes about the sound, or a technical problem. */
function DetailsForm({
  initial,
  saving,
  onSave,
}: {
  initial: FeedbackInput;
  saving: boolean;
  onSave: (input: FeedbackInput) => void;
}) {
  const [draft, setDraft] = useState(initial);
  const inputId = useId();
  const technical = draft.kind === "technical";
  return (
    <form
      className="ai-feedback-form"
      onSubmit={(event) => {
        event.preventDefault();
        onSave({ ...draft, comment: draft.comment.trim(), wishes: technical ? [] : draft.wishes });
      }}
    >
      {!technical && (
        <fieldset className="ai-wishes">
          <legend className="type-caption muted">
            What would you like? Press once for more, twice for less.
          </legend>
          {DIMENSIONS.map(({ id, label }) => {
            const wish = draft.wishes.find((w) => w.startsWith(`${id}:`));
            const direction = wish?.endsWith(":more") ? "more" : wish ? "less" : null;
            return (
              <button
                key={id}
                type="button"
                className="ai-wish"
                data-direction={direction ?? undefined}
                aria-pressed={direction !== null}
                aria-label={direction ? `${label}: ${direction}` : label}
                onClick={() => setDraft({ ...draft, wishes: nextWish(draft.wishes, id) })}
              >
                {direction && <Icon name={direction === "more" ? "plus" : "minus"} size={12} />}
                {label}
              </button>
            );
          })}
        </fieldset>
      )}
      <Checkbox
        checked={technical}
        onCheckedChange={(checked) =>
          setDraft({ ...draft, kind: checked ? "technical" : "creative" })
        }
        label="This is a technical problem, not a matter of taste"
      />
      <div className="ai-feedback-note">
        <label htmlFor={inputId} className="visually-hidden">
          Note
        </label>
        <input
          id={inputId}
          className="ai-feedback-input"
          value={draft.comment}
          maxLength={1000}
          placeholder={
            draft.rating === "like" ? "What worked? (optional)" : "What was off? (optional)"
          }
          onChange={(event) => setDraft({ ...draft, comment: event.target.value })}
        />
        <Button type="submit" size="sm" loading={saving}>
          Save
        </Button>
      </div>
    </form>
  );
}

/**
 * Like or dislike a reply, a render, or a version, with an optional note and explicit
 * wishes. Saved in the project on this machine. A rating alone never changes the
 * Personal Sound Profile.
 */
export function FeedbackControls({
  projectId,
  target,
  targetId,
  conversationId,
}: {
  projectId: string;
  target: FeedbackTarget;
  targetId: string;
  /** Required for messages. */
  conversationId?: string;
}) {
  const { feedback, loaded, save, saving, error } = useFeedback(projectId, target, targetId);
  const [editing, setEditing] = useState(false);
  const names = NAMES[target];

  // Move feedback that an earlier version kept in this browser into the project, once.
  useEffect(() => {
    if (!loaded || target !== "message" || !conversationId) return;
    const legacy = legacyFeedback(conversationId, targetId);
    if (!legacy) return;
    if (feedback) forgetLegacyFeedback(conversationId, targetId);
    else save(legacy, { onSuccess: () => forgetLegacyFeedback(conversationId, targetId) });
  }, [loaded, target, targetId, conversationId, feedback, save]);

  function rate(rating: FeedbackRating) {
    if (feedback?.rating === rating) {
      setEditing(false);
      save(null);
      return;
    }
    save(toInput(rating, conversationId, feedback), { onSuccess: () => setEditing(true) });
  }

  return (
    <div className="ai-feedback">
      <div className="ai-feedback-row">
        <IconButton
          icon="thumbs-up"
          label={names.good}
          size="sm"
          aria-pressed={feedback?.rating === "like"}
          className={feedback?.rating === "like" ? "is-on" : undefined}
          disabled={!loaded || saving}
          onClick={() => rate("like")}
        />
        <IconButton
          icon="thumbs-down"
          label={names.bad}
          size="sm"
          aria-pressed={feedback?.rating === "dislike"}
          className={feedback?.rating === "dislike" ? "is-on" : undefined}
          disabled={!loaded || saving}
          onClick={() => rate("dislike")}
        />
        {feedback && !editing && (
          <button type="button" className="ai-link" onClick={() => setEditing(true)}>
            {feedback.comment || feedback.wishes.length > 0 ? "Edit details" : "Add details"}
          </button>
        )}
      </div>
      {error && (
        <p className="ai-error" role="alert">
          <Icon name="error" size={14} />
          Feedback was not saved: {errorMessage(error)}
        </p>
      )}
      <AnimatePresence initial={false}>
        {feedback && editing && (
          <motion.div
            className="ai-feedback-details"
            variants={collapse}
            initial="collapsed"
            animate="expanded"
            exit="collapsed"
          >
            <DetailsForm
              key={feedback.rating}
              initial={toInput(feedback.rating, conversationId, feedback)}
              saving={saving}
              onSave={(input) => save(input, { onSuccess: () => setEditing(false) })}
            />
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
