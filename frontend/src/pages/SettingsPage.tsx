import { errorMessage } from "../api/client";
import { CopyButton } from "../components/CopyButton";
import { ErrorMessage, Loading } from "../components/Status";
import { useSystemInfo } from "../hooks/useSystemInfo";

export function SettingsPage() {
  const info = useSystemInfo();

  return (
    <div className="stack-lg">
      <title>Settings | Mixsmith</title>
      <section className="card" aria-labelledby="app-settings-heading">
        <h1 id="app-settings-heading">Settings</h1>
        {info.isPending ? (
          <Loading label="Loading" />
        ) : info.isError ? (
          <ErrorMessage message={errorMessage(info.error)} onRetry={info.refetch} />
        ) : (
          <dl className="details">
            <dt>Version</dt>
            <dd>
              {info.data.app} {info.data.version}
            </dd>
            <dt>Data folder</dt>
            <dd className="row">
              <code className="path">{info.data.data_dir}</code>
              <CopyButton text={info.data.data_dir} label="Copy path of the data folder" />
            </dd>
            <dt>Project workspaces</dt>
            <dd>
              <code className="path">{info.data.projects_dir}</code>
            </dd>
            <dt>Database</dt>
            <dd>
              <code className="path">{info.data.database}</code>
            </dd>
          </dl>
        )}
        <p className="muted">
          Change the data folder with the <code>DATA_DIR</code> environment variable in{" "}
          <code>.env</code>, then restart the backend.
        </p>
      </section>

      <section className="card" aria-labelledby="privacy-heading">
        <h2 id="privacy-heading">Local first</h2>
        <p className="muted">
          Audio, projects, and renders never leave this machine. There are no accounts and no cloud
          services. AI assistants (OpenAI Codex CLI or a local Ollama model) are chosen per project
          under Project settings in the studio.
        </p>
      </section>
    </div>
  );
}
