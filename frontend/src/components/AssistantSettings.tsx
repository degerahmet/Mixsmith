import { useState } from "react";

import { errorMessage } from "../api/client";
import type { CodexConfig, ModelInfo, OllamaConfig, ProviderStatus } from "../api/types";
import {
  useAssistantOverview,
  useProviderModels,
  useRefreshAssistant,
  useUpdateAssistantConfig,
} from "../hooks/useAssistant";
import { type Errors, useForm } from "../hooks/useForm";
import { InputField, SelectField } from "./FormField";
import { ErrorMessage, Loading } from "./Status";
import "../styles/assistant.css";

const CAPABILITY_LABELS: Record<string, string> = {
  json_events: "Structured event stream",
  read_only_sandbox: "Read-only sandbox",
  resume: "Conversation continuation",
  isolated_config: "Runs without your Codex config",
  disable_features: "Can switch off Codex tools",
  shell_disabled: "Shell tool switched off",
  model_discovery: "Model list",
  mcp_tools: "Mixsmith MCP tools",
  streaming: "Streaming",
  cancellation: "Cancellation",
  tested_version: "Tested version",
  minimum_version: "Minimum version",
  local_inference: "Local inference",
  tool_calling: "Tool calling",
  streamed_tool_calls: "Streamed tool calls",
  context_limit: "Context limit",
};

function InferenceBadge({ status }: { status: ProviderStatus }) {
  return status.info.inference === "local" ? (
    <span className="badge badge-local">Runs on this machine</span>
  ) : (
    <span className="badge badge-cloud">Cloud: OpenAI</span>
  );
}

function AvailabilityLine({ status }: { status: ProviderStatus }) {
  const { availability } = status;
  return (
    <p className={availability.available ? "provider-status ok" : "provider-status"} role="status">
      <span className="provider-dot" aria-hidden="true" />
      {availability.available ? "Ready" : "Not ready"}
      {availability.message && <span className="muted"> {availability.message}</span>}
    </p>
  );
}

function Details({ status }: { status: ProviderStatus }) {
  const { availability } = status;
  const capabilities = Object.entries(availability.capabilities);
  return (
    <>
      <dl className="details">
        {availability.version && (
          <>
            <dt>Version</dt>
            <dd>{availability.version}</dd>
          </>
        )}
        {availability.location && (
          <>
            <dt>{status.info.id === "codex" ? "Executable" : "Service"}</dt>
            <dd>
              <code className="path">{availability.location}</code>
            </dd>
          </>
        )}
        {availability.authenticated !== null && (
          <>
            <dt>Login</dt>
            <dd>
              {availability.authenticated
                ? `Logged in${availability.auth_method === "chatgpt" ? " with ChatGPT" : availability.auth_method === "api_key" ? " with an API key" : ""} (Codex's own login; Mixsmith never sees it)`
                : "Not logged in. Run codex login in a terminal."}
            </dd>
          </>
        )}
      </dl>
      {capabilities.length > 0 && (
        <ul className="capabilities" aria-label={`Detected ${status.info.name} capabilities`}>
          {capabilities.map(([name, supported]) => (
            <li key={name} data-supported={supported}>
              <span aria-hidden="true">{supported ? "✓" : "✕"}</span>{" "}
              {CAPABILITY_LABELS[name] ?? name}
              <span className="visually-hidden">{supported ? ": yes" : ": no"}</span>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function modelLabel(model: ModelInfo): string {
  const parts = [model.display_name ?? model.name];
  if (model.parameter_size) parts.push(model.parameter_size);
  if (model.supports_tools === false) parts.push("no tool calling");
  return parts.join(" · ");
}

function CodexSection({ status, config }: { status: ProviderStatus; config: CodexConfig }) {
  const update = useUpdateAssistantConfig();
  const models = useProviderModels("codex", status.availability.installed);
  const [saved, setSaved] = useState(false);
  const form = useForm(
    {
      executable: config.executable ?? "",
      model: config.model ?? "",
      turn_timeout_seconds: String(config.turn_timeout_seconds),
    },
    (values) => {
      const errors: Errors<typeof values> = {};
      if (
        values.executable &&
        !values.executable.startsWith("/") &&
        !/^[A-Za-z]:\\/.test(values.executable)
      ) {
        errors.executable = "Give the absolute path, or leave empty to find it automatically.";
      }
      const timeout = Number(values.turn_timeout_seconds);
      if (!Number.isInteger(timeout) || timeout < 30 || timeout > 3600) {
        errors.turn_timeout_seconds = "Use 30 to 3600 seconds.";
      }
      return errors;
    },
  );

  const submit = form.handleSubmit(async (values) => {
    setSaved(false);
    try {
      await update.mutateAsync({
        codex: {
          executable: values.executable.trim(),
          model: values.model,
          turn_timeout_seconds: Number(values.turn_timeout_seconds),
        },
      });
      setSaved(true);
    } catch {
      // Shown from update.error.
    }
  });

  const modelOptions = [
    { value: "", label: "Codex default for your account" },
    ...(models.data?.models ?? []).map((m) => ({ value: m.name, label: modelLabel(m) })),
  ];
  if (config.model && !modelOptions.some((o) => o.value === config.model)) {
    modelOptions.push({ value: config.model, label: config.model });
  }

  return (
    <div className="stack">
      <div className="consent" data-consented={config.cloud_consent}>
        <h4 className="section-label">Cloud inference</h4>
        <p className="small">{status.info.data_notice}</p>
        {config.cloud_consent ? (
          <div className="row">
            <span className="small">
              Allowed
              {config.consented_at && ` on ${new Date(config.consented_at).toLocaleString()}`}.
            </span>
            <button
              type="button"
              className="btn btn-small"
              disabled={update.isPending}
              onClick={() => update.mutate({ codex: { cloud_consent: false } })}
            >
              Withdraw
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="btn btn-small btn-primary"
            disabled={update.isPending}
            onClick={() => update.mutate({ codex: { cloud_consent: true } })}
          >
            Allow Codex to send this data to OpenAI
          </button>
        )}
      </div>

      <form className="stack" onSubmit={submit} noValidate onChange={() => setSaved(false)}>
        <div className="grid-2">
          <InputField
            label="Codex executable"
            placeholder="Found automatically"
            hint="Leave empty to search PATH, ~/.local/bin, and Homebrew."
            {...form.field("executable")}
          />
          <SelectField
            label="Model"
            options={modelOptions}
            hint={models.data?.message ?? (models.isError ? "Could not list models." : undefined)}
            {...form.field("model")}
          />
          <InputField
            label="Turn timeout (seconds)"
            type="number"
            min={30}
            max={3600}
            {...form.field("turn_timeout_seconds")}
          />
        </div>
        {update.error && (
          <p className="form-error" role="alert">
            {errorMessage(update.error)}
          </p>
        )}
        <div className="row">
          <button type="submit" className="btn btn-primary" disabled={update.isPending}>
            {update.isPending ? "Saving..." : "Save Codex settings"}
          </button>
          {saved && (
            <span className="muted" role="status">
              Saved
            </span>
          )}
        </div>
      </form>
    </div>
  );
}

function OllamaSection({ status, config }: { status: ProviderStatus; config: OllamaConfig }) {
  const update = useUpdateAssistantConfig();
  const models = useProviderModels("ollama", status.availability.available);
  const [saved, setSaved] = useState(false);
  const form = useForm(
    {
      base_url: config.base_url,
      model: config.model ?? "",
      context_tokens: String(config.context_tokens),
      max_tool_rounds: String(config.max_tool_rounds),
      max_tool_calls: String(config.max_tool_calls),
      tool_calling: config.tool_calling,
      temperature: String(config.temperature),
    },
    (values) => {
      const errors: Errors<typeof values> = {};
      const int = (value: string, min: number, max: number) => {
        const n = Number(value);
        return Number.isInteger(n) && n >= min && n <= max;
      };
      if (!/^https?:\/\/[^/]+\/?$/.test(values.base_url.trim())) {
        errors.base_url = "Use a URL like http://127.0.0.1:11434.";
      }
      if (!int(values.context_tokens, 2048, 131072)) {
        errors.context_tokens = "Use 2048 to 131072 tokens.";
      }
      if (!int(values.max_tool_rounds, 1, 20)) errors.max_tool_rounds = "Use 1 to 20.";
      if (!int(values.max_tool_calls, 1, 50)) errors.max_tool_calls = "Use 1 to 50.";
      const t = Number(values.temperature);
      if (!(values.temperature.trim() !== "" && t >= 0 && t <= 2)) {
        errors.temperature = "Use 0 to 2.";
      }
      return errors;
    },
  );

  const submit = form.handleSubmit(async (values) => {
    setSaved(false);
    try {
      await update.mutateAsync({
        ollama: {
          base_url: values.base_url.trim(),
          model: values.model,
          context_tokens: Number(values.context_tokens),
          max_tool_rounds: Number(values.max_tool_rounds),
          max_tool_calls: Number(values.max_tool_calls),
          tool_calling: values.tool_calling as "auto" | "off",
          temperature: Number(values.temperature),
        },
      });
      setSaved(true);
    } catch {
      // Shown from update.error.
    }
  });

  const installed = models.data?.models ?? [];
  const modelOptions = [
    { value: "", label: installed.length ? "Choose a model" : "No models found" },
    ...installed.map((m) => ({ value: m.name, label: modelLabel(m) })),
  ];
  if (config.model && !installed.some((m) => m.name === config.model)) {
    modelOptions.push({ value: config.model, label: `${config.model} (not installed)` });
  }
  const chosen = installed.find((m) => m.name === form.values.model);

  return (
    <form className="stack" onSubmit={submit} noValidate onChange={() => setSaved(false)}>
      <p className="small">{status.info.data_notice}</p>
      <div className="grid-2">
        <InputField
          label="Ollama URL"
          hint="Must be this machine. In Docker, use http://host.docker.internal:11434."
          {...form.field("base_url")}
        />
        <SelectField
          label="Default model"
          options={modelOptions}
          hint={
            chosen?.supports_tools === false
              ? "This model cannot call tools: it can suggest moves but not make them."
              : (models.data?.message ??
                "Llama models are listed first. Projects can pick their own model.")
          }
          {...form.field("model")}
        />
        <InputField
          label="Context limit (tokens)"
          type="number"
          min={2048}
          max={131072}
          step={1024}
          hint={
            chosen?.context_length
              ? `${chosen.name} supports up to ${chosen.context_length.toLocaleString()}. Larger uses more memory.`
              : "Larger keeps more history but uses more memory."
          }
          {...form.field("context_tokens")}
        />
        <SelectField
          label="Tool calling"
          options={[
            { value: "auto", label: "Automatic (when the model supports it)" },
            { value: "off", label: "Off (suggestions only)" },
          ]}
          {...form.field("tool_calling")}
        />
        <InputField
          label="Tool rounds per message"
          type="number"
          min={1}
          max={20}
          {...form.field("max_tool_rounds")}
        />
        <InputField
          label="Tool calls per message"
          type="number"
          min={1}
          max={50}
          {...form.field("max_tool_calls")}
        />
        <InputField
          label="Temperature"
          type="number"
          min={0}
          max={2}
          step={0.1}
          {...form.field("temperature")}
        />
      </div>
      {update.error && (
        <p className="form-error" role="alert">
          {errorMessage(update.error)}
        </p>
      )}
      <div className="row">
        <button type="submit" className="btn btn-primary" disabled={update.isPending}>
          {update.isPending ? "Saving..." : "Save Ollama settings"}
        </button>
        {saved && (
          <span className="muted" role="status">
            Saved
          </span>
        )}
      </div>
    </form>
  );
}

export function AssistantSettings() {
  const overview = useAssistantOverview();
  const refresh = useRefreshAssistant();

  return (
    <section className="card stack" aria-labelledby="assistant-settings-heading">
      <div className="row-between">
        <h2 id="assistant-settings-heading">AI assistants</h2>
        <button
          type="button"
          className="btn btn-small"
          disabled={refresh.isPending}
          onClick={() => refresh.mutate()}
        >
          {refresh.isPending ? "Checking..." : "Check again"}
        </button>
      </div>
      <p className="muted">
        Each project picks its assistant under Project settings in the studio. Audio is always
        processed on this machine; the assistants only see measurements and settings.
      </p>
      {overview.isPending ? (
        <Loading label="Looking for assistants" />
      ) : overview.isError ? (
        <ErrorMessage message={errorMessage(overview.error)} onRetry={overview.refetch} />
      ) : (
        overview.data.providers.map((status) => (
          <article
            key={status.info.id}
            className="provider"
            data-inference={status.info.inference}
            aria-labelledby={`provider-${status.info.id}`}
          >
            <header className="row-between">
              <h3 id={`provider-${status.info.id}`}>{status.info.name}</h3>
              <InferenceBadge status={status} />
            </header>
            <p className="muted small">{status.info.summary}</p>
            <AvailabilityLine status={status} />
            <Details status={status} />
            {status.info.id === "codex" ? (
              <CodexSection
                key={JSON.stringify(overview.data.config.codex)}
                status={status}
                config={overview.data.config.codex}
              />
            ) : (
              <OllamaSection
                key={JSON.stringify(overview.data.config.ollama)}
                status={status}
                config={overview.data.config.ollama}
              />
            )}
          </article>
        ))
      )}
    </section>
  );
}
