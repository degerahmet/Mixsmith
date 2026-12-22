import { useNavigate } from "react-router";

import type { ProviderId } from "../../api/types";
import { useAssistantOverview, useProviderModels } from "../../hooks/useAssistant";
import { Icon } from "../ui/Icon";
import { Menu, MenuItem, MenuLabel, MenuSeparator } from "../ui/Menu";
import { PROVIDER_NAMES } from "./format";

export function InferenceBadge({ provider }: { provider: ProviderId }) {
  return provider === "ollama" ? (
    <span className="badge badge-local">Local</span>
  ) : (
    <span className="badge badge-cloud">Cloud</span>
  );
}

/**
 * Provider and model for the conversation. The choice starts a new conversation (an open
 * one keeps the provider it began with). Codex runs only after cloud use is allowed in
 * Settings; this picker links there and never turns it on itself.
 */
export function ProviderPicker({
  provider,
  model,
  onChange,
}: {
  provider: ProviderId | null;
  model: string | null;
  onChange: (provider: ProviderId, model: string | null) => void;
}) {
  const navigate = useNavigate();
  const overview = useAssistantOverview();
  const models = useProviderModels(provider ?? "ollama", provider !== null);
  const status = (id: ProviderId) => overview.data?.providers.find((p) => p.info.id === id);
  const consent = overview.data?.config.codex.cloud_consent ?? false;

  const label = provider ? PROVIDER_NAMES[provider] : "Choose assistant";
  return (
    <div className="ai-picker">
      <Menu
        align="start"
        trigger={
          <button
            type="button"
            className="ai-picker-trigger"
            aria-label={`Assistant: ${label}. Change`}
          >
            <Icon name="bot" size={15} />
            <span>{label}</span>
            {provider && <InferenceBadge provider={provider} />}
            <Icon name="chevron-down" size={13} />
          </button>
        }
      >
        <MenuLabel>Assistant for new conversations</MenuLabel>
        {(["ollama", "codex"] as const).map((id) => {
          const available = status(id)?.availability.available ?? false;
          const blocked = id === "codex" && !consent;
          return (
            <MenuItem
              key={id}
              icon={provider === id ? "check" : "bot"}
              disabled={blocked}
              onSelect={() => onChange(id, null)}
            >
              {PROVIDER_NAMES[id]} {id === "ollama" ? "(local)" : "(cloud)"}
              {!available && !blocked && overview.data ? " · not ready" : ""}
              {blocked ? " · needs your OK in Settings" : ""}
            </MenuItem>
          );
        })}
        {!consent && (
          <>
            <MenuSeparator />
            <MenuItem icon="settings" onSelect={() => void navigate("/settings")}>
              Allow Codex in Settings
            </MenuItem>
          </>
        )}
      </Menu>
      {provider && (
        <Menu
          align="start"
          trigger={
            <button
              type="button"
              className="ai-picker-trigger ai-picker-model"
              aria-label={`Model: ${model ?? "default"}. Change`}
            >
              <span className="tech">{model ?? "Default model"}</span>
              <Icon name="chevron-down" size={13} />
            </button>
          }
        >
          <MenuLabel>Model</MenuLabel>
          <MenuItem
            icon={model === null ? "check" : undefined}
            onSelect={() => onChange(provider, null)}
          >
            Default model
          </MenuItem>
          {models.isPending && <MenuLabel>Loading models...</MenuLabel>}
          {models.data?.message && <MenuLabel>{models.data.message}</MenuLabel>}
          {models.data?.models.map((m) => (
            <MenuItem
              key={m.name}
              icon={model === m.name ? "check" : undefined}
              onSelect={() => onChange(provider, m.name)}
            >
              {m.display_name ?? m.name}
              {m.supports_tools === false ? " · no tools" : ""}
            </MenuItem>
          ))}
        </Menu>
      )}
    </div>
  );
}
