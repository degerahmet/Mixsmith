import { useState } from "react";

import { errorMessage } from "../api/client";
import type { SoundPreference, PreferenceScope, SoundDimension } from "../api/types";
import { useSoundProfile, useSoundProfileActions } from "../hooks/useFeedback";
import { DIMENSIONS, dimensionLabel } from "./assistant/feedback";
import { ErrorMessage, Loading } from "./Status";
import { Button, IconButton } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { Icon } from "./ui/Icon";

const AMOUNTS = [
  { value: -2, label: "Much less" },
  { value: -1, label: "Less" },
  { value: 0, label: "Leave as is" },
  { value: 1, label: "More" },
  { value: 2, label: "Much more" },
];

function amountLabel(amount: number): string {
  return AMOUNTS.find((item) => item.value === amount)?.label ?? String(amount);
}

function scopeLabel(item: {
  scope: PreferenceScope;
  project_name: string | null;
  genre?: string | null;
}): string {
  if (item.scope === "project") return `Project: ${item.project_name ?? "deleted project"}`;
  if (item.scope === "genre") return `Genre: ${item.genre}`;
  return "All projects";
}

function AddPreference({ existing }: { existing: SoundPreference[] }) {
  const { save } = useSoundProfileActions();
  const [dimension, setDimension] = useState<SoundDimension>("vocal_presence");
  const [amount, setAmount] = useState(1);
  const [genre, setGenre] = useState("");
  const scope: PreferenceScope = genre.trim() ? "genre" : "global";
  const replaces = existing.some(
    (item) =>
      item.scope === scope &&
      item.dimension === dimension &&
      (item.genre ?? "") === genre.trim().toLowerCase(),
  );

  return (
    <form
      className="profile-add"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate({
          dimension,
          amount,
          scope,
          ...(scope === "genre" ? { genre: genre.trim() } : {}),
        });
      }}
    >
      <label className="field">
        <span>Sound</span>
        <select
          value={dimension}
          onChange={(event) => setDimension(event.target.value as SoundDimension)}
        >
          {DIMENSIONS.map(({ id, label }) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>Amount</span>
        <select value={amount} onChange={(event) => setAmount(Number(event.target.value))}>
          {AMOUNTS.map(({ value, label }) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>Genre (optional)</span>
        <input
          value={genre}
          maxLength={50}
          placeholder="All projects"
          onChange={(event) => setGenre(event.target.value)}
        />
      </label>
      <Button type="submit" icon="plus" loading={save.isPending}>
        {replaces ? "Update" : "Add"}
      </Button>
      {save.error && (
        <p className="form-error" role="alert">
          {errorMessage(save.error)}
        </p>
      )}
    </form>
  );
}

/** The Personal Sound Profile: what the assistant should know about the user's taste. */
export function SoundProfileSettings() {
  const profile = useSoundProfile();
  const { remove, reset, decide } = useSoundProfileActions();
  const [confirming, setConfirming] = useState(false);
  const error = remove.error ?? reset.error ?? decide.error;

  return (
    <section className="card settings-card" aria-labelledby="profile-heading">
      <div className="settings-card-head">
        <span className="settings-icon" aria-hidden="true">
          <Icon name="heart" size={20} />
        </span>
        <div>
          <h2 id="profile-heading">Personal sound profile</h2>
          <p className="muted small">
            Your taste, for the assistant to start from. It is stored on this machine. A cloud
            assistant receives it with your messages, if you allowed one. What you ask for always
            comes first.
          </p>
        </div>
      </div>

      {profile.isPending ? (
        <Loading label="Loading your profile" />
      ) : profile.isError ? (
        <ErrorMessage message={errorMessage(profile.error)} onRetry={profile.refetch} />
      ) : (
        <>
          {profile.data.suggestions.map((suggestion) => (
            <div
              key={`${suggestion.scope}:${suggestion.project_id}:${suggestion.dimension}`}
              className="profile-suggestion"
            >
              <div>
                <p className="settings-label">
                  Add “{amountLabel(suggestion.amount)}: {dimensionLabel(suggestion.dimension)}”?
                </p>
                <p className="field-hint">
                  {scopeLabel(suggestion)}. {suggestion.reason}
                </p>
              </div>
              <div className="row">
                <Button
                  size="sm"
                  variant="primary"
                  disabled={decide.isPending}
                  onClick={() => decide.mutate({ suggestion, confirm: true })}
                >
                  Add
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={decide.isPending}
                  onClick={() => decide.mutate({ suggestion, confirm: false })}
                >
                  No
                </Button>
              </div>
            </div>
          ))}

          {profile.data.preferences.length === 0 ? (
            <p className="muted">
              Nothing here yet. Add a preference, or rate what you hear: when your wishes repeat,
              Mixsmith asks before it adds one.
            </p>
          ) : (
            <ul className="profile-list">
              {profile.data.preferences.map((item) => (
                <li key={item.id}>
                  <span className="profile-name">{dimensionLabel(item.dimension)}</span>
                  <span className="tag">{amountLabel(item.amount)}</span>
                  <span className="muted small profile-scope">{scopeLabel(item)}</span>
                  <IconButton
                    icon="trash"
                    size="sm"
                    variant="ghost-danger"
                    label={`Remove ${dimensionLabel(item.dimension)}, ${scopeLabel(item)}`}
                    onClick={() => remove.mutate(item.id)}
                  />
                </li>
              ))}
            </ul>
          )}
          <AddPreference existing={profile.data.preferences} />
          {profile.data.preferences.length > 0 && (
            <div className="row">
              <Button
                size="sm"
                variant="ghost-danger"
                icon="reset"
                onClick={() => setConfirming(true)}
              >
                Reset profile
              </Button>
            </div>
          )}
        </>
      )}
      {error && (
        <p className="form-error" role="alert">
          {errorMessage(error)}
        </p>
      )}
      <Dialog
        open={confirming}
        onOpenChange={setConfirming}
        title="Reset your sound profile?"
        size="sm"
        footer={
          <>
            <Button onClick={() => setConfirming(false)}>Cancel</Button>
            <Button
              variant="danger"
              loading={reset.isPending}
              onClick={() => reset.mutate(undefined, { onSuccess: () => setConfirming(false) })}
            >
              Reset
            </Button>
          </>
        }
      >
        <p>This removes every preference. Your feedback, projects, and audio stay.</p>
      </Dialog>
    </section>
  );
}
