import { Link } from "react-router";

import type { ProviderStatus as Provider } from "../../api/types";
import { useAssistantOverview } from "../../hooks/useAssistant";
import { Icon } from "../ui/Icon";
import { Tooltip } from "../ui/Tooltip";

function stateOf(provider: Provider): { status: "ok" | "warn" | "error"; text: string } {
  const { availability, info } = provider;
  if (availability.available) {
    if (info.id === "codex" && availability.authenticated === false) {
      return { status: "warn", text: "Sign-in needed" };
    }
    return { status: "ok", text: "Ready" };
  }
  if (!availability.installed) return { status: "error", text: "Not installed" };
  return { status: "warn", text: "Offline" };
}

/**
 * Which assistant providers this machine can reach. A dot plus a word, so the state never
 * relies on color alone. Links to Settings, where providers are configured.
 */
export function ProviderStatus({ compact }: { compact: boolean }) {
  const overview = useAssistantOverview();
  const providers = overview.data?.providers ?? [];

  if (overview.isPending) {
    return compact ? null : <p className="provider-status-note">Checking assistants...</p>;
  }
  if (overview.isError) {
    return compact ? null : <p className="provider-status-note">Assistant status unavailable</p>;
  }

  const summary = providers
    .map((provider) => `${provider.info.name}: ${stateOf(provider).text}`)
    .join(", ");

  if (compact) {
    const anyReady = providers.some((provider) => stateOf(provider).status === "ok");
    return (
      <Tooltip content={summary} side="right">
        <Link
          to="/settings"
          className="provider-status-compact"
          aria-label={`Assistants. ${summary}. Open settings`}
        >
          <Icon name="bot" size={17} />
          <span className="status-dot" data-status={anyReady ? "ok" : "warn"} />
        </Link>
      </Tooltip>
    );
  }

  return (
    <Link to="/settings" className="provider-status" aria-label={`Assistants. ${summary}`}>
      <span className="provider-status-title">
        <Icon name="bot" size={15} />
        Assistants
      </span>
      <ul className="provider-status-list" aria-hidden="true">
        {providers.map((provider) => {
          const state = stateOf(provider);
          return (
            <li key={provider.info.id}>
              <span className="status-dot" data-status={state.status} />
              <span className="provider-status-name">{provider.info.name}</span>
              <span className="provider-status-state">
                {state.text}
                <span className="provider-status-where">
                  {" · "}
                  {provider.info.inference === "local" ? "local" : "cloud"}
                </span>
              </span>
            </li>
          );
        })}
      </ul>
    </Link>
  );
}
