import { type KeyboardEvent, type PointerEvent, useRef } from "react";

import type { Suggestion } from "../../audio/suggestions";
import type { AIProvider } from "../../api/types";

export const ASSISTANT_MIN = 260;
export const ASSISTANT_MAX = 560;

const PROVIDER_NAMES: Record<AIProvider, string> = {
  none: "None",
  codex: "OpenAI Codex CLI",
  ollama: "Ollama",
};

interface AssistantPanelProps {
  width: number;
  provider: AIProvider;
  suggestions: Suggestion[];
  busyId: string | null;
  error: string | null;
  onResize: (width: number) => void;
  onCollapse: () => void;
  onAction: (suggestion: Suggestion) => void;
  onOpenSettings: () => void;
}

export function AssistantPanel({
  width,
  provider,
  suggestions,
  busyId,
  error,
  onResize,
  onCollapse,
  onAction,
  onOpenSettings,
}: AssistantPanelProps) {
  const drag = useRef<{ x: number; width: number } | null>(null);

  function startDrag(event: PointerEvent<HTMLDivElement>) {
    drag.current = { x: event.clientX, width };
    event.currentTarget.setPointerCapture(event.pointerId);
  }

  function moveDrag(event: PointerEvent<HTMLDivElement>) {
    if (!drag.current) return;
    // The panel sits on the right, so dragging left makes it wider.
    const next = drag.current.width + (drag.current.x - event.clientX);
    onResize(Math.min(ASSISTANT_MAX, Math.max(ASSISTANT_MIN, next)));
  }

  function keyResize(event: KeyboardEvent<HTMLDivElement>) {
    const step = event.shiftKey ? 48 : 16;
    if (event.key === "ArrowLeft") onResize(Math.min(ASSISTANT_MAX, width + step));
    else if (event.key === "ArrowRight") onResize(Math.max(ASSISTANT_MIN, width - step));
    else return;
    event.preventDefault();
  }

  return (
    <aside className="assistant" style={{ width }} aria-labelledby="assistant-heading">
      <div
        className="resizer"
        role="separator"
        aria-orientation="vertical"
        aria-label="Resize assistant panel"
        aria-valuemin={ASSISTANT_MIN}
        aria-valuemax={ASSISTANT_MAX}
        aria-valuenow={width}
        tabIndex={0}
        onPointerDown={startDrag}
        onPointerMove={moveDrag}
        onPointerUp={() => (drag.current = null)}
        onKeyDown={keyResize}
      />
      <header className="panel-header">
        <h2 id="assistant-heading" className="panel-title">
          Assistant
        </h2>
        <button
          type="button"
          className="btn btn-small btn-icon"
          aria-label="Collapse assistant"
          onClick={onCollapse}
        >
          ›
        </button>
      </header>

      <div className="assistant-body">
        <section aria-labelledby="chat-heading" className="assistant-section">
          <h3 id="chat-heading" className="section-label">
            Conversation
          </h3>
          <div className="chat-placeholder">
            <p className="status-title">No conversation yet</p>
            <p className="muted">
              Chat with Codex CLI or a local Ollama model is not connected yet. Provider for this
              project: <strong>{PROVIDER_NAMES[provider]}</strong>.
            </p>
            <button type="button" className="btn btn-small" onClick={onOpenSettings}>
              Choose provider
            </button>
          </div>
        </section>

        <section aria-labelledby="actions-heading" className="assistant-section">
          <h3 id="actions-heading" className="section-label">
            Suggested actions
          </h3>
          <p className="panel-hint">Rule-based checks of the measurements, not AI.</p>
          {error && (
            <p className="form-error" role="alert">
              {error}
            </p>
          )}
          {suggestions.length === 0 ? (
            <p className="muted small">Import audio to get suggestions.</p>
          ) : (
            <ul className="suggestions">
              {suggestions.map((suggestion) => (
                <li key={suggestion.id} className="suggestion" data-severity={suggestion.severity}>
                  <p className="suggestion-title">{suggestion.title}</p>
                  <p className="suggestion-detail">{suggestion.detail}</p>
                  {suggestion.action && (
                    <button
                      type="button"
                      className="btn btn-small"
                      disabled={busyId !== null}
                      onClick={() => onAction(suggestion)}
                    >
                      {busyId === suggestion.id ? "Working..." : suggestion.action.label}
                    </button>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <form className="composer" onSubmit={(event) => event.preventDefault()}>
        <label htmlFor="assistant-input" className="visually-hidden">
          Message the assistant
        </label>
        <textarea
          id="assistant-input"
          rows={2}
          disabled
          placeholder="Ask about your mix (available once an assistant is connected)"
        />
        <button type="submit" className="btn btn-small btn-primary" disabled>
          Send
        </button>
      </form>
    </aside>
  );
}
