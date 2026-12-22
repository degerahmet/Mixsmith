import { errorMessage } from "../api/client";
import { AssistantSettings } from "../components/AssistantSettings";
import { CopyButton } from "../components/CopyButton";
import { SoundProfileSettings } from "../components/SoundProfileSettings";
import { ErrorMessage, Loading } from "../components/Status";
import { Switch } from "../components/ui/Controls";
import { Icon } from "../components/ui/Icon";
import { Reveal } from "../components/ui/Reveal";
import { SegmentedControl } from "../components/ui/Tabs";
import { type ThemeChoice, usePreferences } from "../design/preferencesContext";
import { useSystemInfo } from "../hooks/useSystemInfo";

function Appearance() {
  const { theme, setTheme, motion, setMotion } = usePreferences();
  return (
    <section className="card settings-card" aria-labelledby="appearance-heading">
      <div className="settings-card-head">
        <span className="settings-icon" aria-hidden="true">
          <Icon name="palette" size={20} />
        </span>
        <div>
          <h2 id="appearance-heading">Appearance</h2>
          <p className="muted small">Saved on this machine.</p>
        </div>
      </div>
      <div className="settings-row">
        <div>
          <p className="settings-label" id="theme-label">
            Theme
          </p>
          <p className="field-hint">Dark is the default. Match system follows your OS.</p>
        </div>
        <SegmentedControl<ThemeChoice>
          label="Theme"
          value={theme}
          onValueChange={setTheme}
          items={[
            { value: "dark", label: "Dark", icon: "moon" },
            { value: "light", label: "Light", icon: "sun" },
            { value: "system", label: "Match system" },
          ]}
        />
      </div>
      <Switch
        checked={motion === "reduced"}
        onCheckedChange={(checked) => setMotion(checked ? "reduced" : "system")}
        label="Reduce motion"
        description="Turns off decorative animation and smooth scrolling. Your system's reduced-motion setting is always respected."
      />
    </section>
  );
}

export function SettingsPage() {
  const info = useSystemInfo();

  return (
    <div className="settings-page">
      <title>Settings | Mixsmith</title>
      <header className="page-header">
        <div>
          <p className="eyebrow">Preferences</p>
          <h1 className="type-display">Settings</h1>
          <p>How Mixsmith looks, where it keeps your work, and which assistant helps you mix.</p>
        </div>
      </header>

      <div className="settings-stack">
        <Reveal>
          <Appearance />
        </Reveal>

        <Reveal>
          <section className="card settings-card" aria-labelledby="app-settings-heading">
            <div className="settings-card-head">
              <span className="settings-icon" aria-hidden="true">
                <Icon name="folder" size={20} />
              </span>
              <div>
                <h2 id="app-settings-heading">Data locations</h2>
                <p className="muted small">Everything Mixsmith stores lives in these places.</p>
              </div>
            </div>
            {info.isPending ? (
              <Loading label="Loading" />
            ) : info.isError ? (
              <ErrorMessage message={errorMessage(info.error)} onRetry={info.refetch} />
            ) : (
              <dl className="details">
                <dt>Version</dt>
                <dd className="tech">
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
                <dt>FFmpeg</dt>
                <dd>
                  {info.data.ffmpeg_available
                    ? "Found. It opens audio files that the built-in decoders cannot read."
                    : "Not found. WAV, FLAC, MP3, and AIFF work without it; install it only for files that do not open."}
                </dd>
              </dl>
            )}
            <p className="muted small">
              Change the data folder with the <code>DATA_DIR</code> environment variable in{" "}
              <code>.env</code>, then restart the backend.
            </p>
          </section>
        </Reveal>

        <Reveal>
          <AssistantSettings />
        </Reveal>

        <Reveal>
          <SoundProfileSettings />
        </Reveal>

        <Reveal>
          <section className="card settings-card settings-local" aria-labelledby="privacy-heading">
            <div className="settings-card-head">
              <span className="settings-icon" aria-hidden="true">
                <Icon name="headphones" size={20} />
              </span>
              <h2 id="privacy-heading">Local first</h2>
            </div>
            <p className="muted">
              Audio, projects, and renders never leave this machine, and there are no accounts.
              Ollama runs its model here too. OpenAI Codex CLI is the one exception you can opt
              into: it sends your messages and the assistant&apos;s tool results (measurements and
              settings, never audio files) to OpenAI, and only after you allow it above.
            </p>
          </section>
        </Reveal>
      </div>
    </div>
  );
}
