/**
 * Design system playground (development builds only, /design). Every component here is
 * the real shared component; audio-specific examples use clearly labelled synthetic data.
 */
import { motion, type Variants } from "motion/react";
import { type CSSProperties, type ReactNode, useState } from "react";

import { formatDb, formatHz, formatPan } from "../audio/format";
import { InputField, SelectField, TextAreaField } from "../components/FormField";
import { SyntheticChannels } from "../components/playground/SyntheticChannels";
import { SyntheticWaveform } from "../components/playground/SyntheticWaveform";
import { EmptyState, ErrorMessage, Loading } from "../components/Status";
import { Button, IconButton } from "../components/ui/Button";
import { Checkbox, Slider, Switch } from "../components/ui/Controls";
import { Dialog } from "../components/ui/Dialog";
import { AudioLines, Progress, Skeleton } from "../components/ui/Feedback";
import { Icon } from "../components/ui/Icon";
import { Knob } from "../components/ui/Knob";
import { Menu, MenuItem, MenuLabel, MenuSeparator, Popover } from "../components/ui/Menu";
import { Reveal } from "../components/ui/Reveal";
import { SearchField } from "../components/ui/SearchField";
import { SegmentedControl, TabPanel, Tabs } from "../components/ui/Tabs";
import { Tooltip } from "../components/ui/Tooltip";
import { useToast } from "../components/ui/useToast";
import { ICON_NAMES } from "../design/icons";
import { fade, fadeUp, scaleIn, spring, stagger } from "../design/motion";
import { type ThemeChoice, usePreferences } from "../design/preferencesContext";
import {
  CATEGORIES,
  CATEGORY_COLORS,
  CATEGORY_ICONS,
  CATEGORY_LABELS,
  COLOR_LABELS,
  colorFromId,
  TRACK_COLORS,
  type TrackColor,
  trackStyle,
} from "../design/trackColors";

const SURFACES = [
  ["--bg", "Background / canvas"],
  ["--surface", "Surface"],
  ["--surface-elevated", "Elevated surface"],
  ["--surface-interactive", "Interactive surface"],
  ["--border", "Subtle border"],
  ["--fg", "Foreground"],
  ["--fg-muted", "Muted foreground"],
] as const;

const ROLES = [
  ["--primary", "Primary (mint)"],
  ["--secondary", "Secondary (lavender)"],
  ["--accent", "Accent (peach)"],
  ["--ring", "Focus ring"],
  ["--success", "Success"],
  ["--warning", "Warning"],
  ["--error", "Error"],
  ["--info", "Info"],
  ["--selection", "Selection"],
  ["--waveform", "Waveform (unassigned)"],
  ["--playhead", "Playhead"],
  ["--meter-low", "Meter low"],
  ["--meter-mid", "Meter mid"],
  ["--meter-high", "Meter high"],
] as const;

const TYPE_SCALE = [
  ["type-display", "Display", "Mix like it's late at night"],
  ["type-title", "Page title", "Projects"],
  ["type-section", "Section title", "Master bus"],
  ["type-body", "Body", "Files are copied into the project; originals are never changed."],
  ["type-label", "Label", "Start offset"],
  ["type-caption", "Caption", "Updated 2 hours ago"],
  ["type-track", "Track name", "Lead vocal"],
] as const;

const SPACES = [1, 2, 3, 4, 6, 8, 12, 16] as const;
const RADII = [
  ["--radius-xs", "8 · small controls"],
  ["--radius-sm", "12 · inputs"],
  ["--radius-md", "14 · buttons"],
  ["--radius-lg", "22 · cards, panels"],
  ["--radius-xl", "26 · dialogs"],
  ["--radius-2xl", "30 · assistant"],
  ["--radius-full", "pill · tags"],
] as const;

const MOTION_PRESETS: [string, Variants][] = [
  ["fade", fade],
  ["fadeUp", fadeUp],
  ["scaleIn", scaleIn],
];

function Section({
  id,
  title,
  children,
  note,
}: {
  id: string;
  title: string;
  children: ReactNode;
  note?: string;
}) {
  return (
    <Reveal as="section" className="ds-section">
      <div className="ds-section-head" id={id}>
        <h2>{title}</h2>
        {note && <p className="muted small">{note}</p>}
      </div>
      {children}
    </Reveal>
  );
}

function Swatch({ token, label }: { token: string; label: string }) {
  return (
    <div className="ds-swatch">
      <span className="ds-swatch-chip" style={{ background: `var(${token})` }} />
      <span className="ds-swatch-text">
        <strong>{label}</strong>
        <code>{token}</code>
      </span>
    </div>
  );
}

/** A static meter drawn from a fixed, made-up level. Real meters read Web Audio analysers. */
function SyntheticMeter({ levelDb }: { levelDb: number }) {
  const height = Math.max(0, Math.min(1, (levelDb + 60) / 60));
  return (
    <div
      className="ds-meter"
      role="img"
      aria-label={`Synthetic meter at ${formatDb(levelDb, "dBFS")}`}
    >
      <span className="ds-meter-fill" style={{ clipPath: `inset(${(1 - height) * 100}% 0 0 0)` }} />
    </div>
  );
}

export function DesignSystemPage() {
  const toast = useToast();
  const { theme, setTheme } = usePreferences();
  const [tab, setTab] = useState<"mixer" | "effects" | "analysis">("mixer");
  const [view, setView] = useState<"grid" | "list">("grid");
  const [search, setSearch] = useState("");
  const [gain, setGain] = useState(-3);
  const [pan, setPan] = useState(0);
  const [freq, setFreq] = useState(1200);
  const [threshold, setThreshold] = useState(-18);
  const [on, setOn] = useState(true);
  const [checked, setChecked] = useState(false);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [replay, setReplay] = useState(0);
  const [liked, setLiked] = useState<"up" | "down" | null>(null);

  return (
    <div className="ds">
      <title>Design system | Mixsmith</title>
      <header className="page-header">
        <div>
          <span className="eyebrow">Development only</span>
          <h1 className="type-display">Design system</h1>
          <p>
            Tokens, components, and motion presets used across Mixsmith. Audio examples on this page
            use synthetic data and say so.
          </p>
        </div>
        <SegmentedControl<ThemeChoice>
          label="Theme"
          value={theme}
          onValueChange={setTheme}
          items={[
            { value: "dark", label: "Dark", icon: "moon" },
            { value: "light", label: "Light", icon: "sun" },
            { value: "system", label: "System" },
          ]}
        />
      </header>

      <Section
        id="colors"
        title="Color"
        note="Semantic tokens; the light theme swaps their values."
      >
        <div className="ds-grid">
          {SURFACES.map(([token, label]) => (
            <Swatch key={token} token={token} label={label} />
          ))}
        </div>
        <div className="ds-grid">
          {ROLES.map(([token, label]) => (
            <Swatch key={token} token={token} label={label} />
          ))}
        </div>
      </Section>

      <Section id="track-colors" title="Track colors" note="Each category has a color and an icon.">
        <div className="ds-grid">
          {CATEGORIES.map((category) => {
            const color = CATEGORY_COLORS[category];
            return (
              <div key={category} className="ds-track" style={trackStyle(color)}>
                <span className="ds-track-icon">
                  <Icon name={CATEGORY_ICONS[category]} size={18} />
                </span>
                <span className="ds-swatch-text">
                  <strong>{CATEGORY_LABELS[category]}</strong>
                  <code>--track-{color}</code>
                </span>
              </div>
            );
          })}
        </div>
        <div className="row">
          {TRACK_COLORS.map((color) => (
            <span key={color} className="tag" style={trackStyle(color)}>
              {COLOR_LABELS[color]}
            </span>
          ))}
        </div>
      </Section>

      <Section
        id="type"
        title="Typography"
        note="Plus Jakarta Sans for UI, JetBrains Mono for values."
      >
        <div className="stack">
          {TYPE_SCALE.map(([className, label, sample]) => (
            <div key={className} className="ds-type-row">
              <code className="ds-type-name">.{className}</code>
              <span className={className}>{sample}</span>
              <span className="visually-hidden">{label}</span>
            </div>
          ))}
          <div className="ds-type-row">
            <code className="ds-type-name">.tech</code>
            <span className="tech">-14.2 LUFS · -1.0 dBTP · 2.5 kHz · 120 BPM · 1:05.250</span>
          </div>
        </div>
      </Section>

      <Section id="space" title="Spacing and radius">
        <div className="ds-split">
          <div className="stack-sm">
            {SPACES.map((step) => (
              <div key={step} className="ds-space">
                <code>--space-{step}</code>
                <span style={{ width: `var(--space-${step})` }} />
              </div>
            ))}
          </div>
          <div className="ds-radii">
            {RADII.map(([token, label]) => (
              <div key={token} className="ds-radius" style={{ borderRadius: `var(${token})` }}>
                <code>{token}</code>
                <span className="muted small">{label}</span>
              </div>
            ))}
          </div>
        </div>
      </Section>

      <Section id="buttons" title="Buttons">
        <div className="row">
          <Button variant="primary" icon="plus">
            New project
          </Button>
          <Button icon="upload">Import</Button>
          <Button variant="ghost" icon="settings">
            Settings
          </Button>
          <Button variant="soft" icon="sparkles" style={trackStyle("lavender")}>
            Soft (track color)
          </Button>
          <Button variant="danger" icon="trash">
            Delete
          </Button>
          <Button variant="ghost-danger">Remove</Button>
          <Button loading>Saving...</Button>
          <Button disabled>Disabled</Button>
        </div>
        <div className="row">
          <Button size="sm" variant="primary">
            Small
          </Button>
          <Button size="md">Medium</Button>
          <Button size="lg" variant="primary" icon="play">
            Large
          </Button>
          <IconButton icon="play" label="Play" variant="primary" />
          <IconButton icon="repeat" label="Loop" aria-pressed />
          <IconButton icon="download" label="Download" variant="secondary" />
          <IconButton icon="audio-lines" label="Processing" active />
        </div>
      </Section>

      <Section
        id="icons"
        title="Animated icons"
        note="Hover or focus a tile to play its animation. Icons loop only while an operation runs."
      >
        <div className="ds-icons">
          {ICON_NAMES.map((name) => (
            <button key={name} type="button" className="ds-icon-tile">
              <Icon name={name} size={22} />
              <code>{name}</code>
            </button>
          ))}
        </div>
      </Section>

      <Section id="inputs" title="Inputs">
        <div className="grid-2">
          <InputField
            label="Project name"
            placeholder="Late night demo"
            hint="Shown in the library."
          />
          <InputField label="With an error" defaultValue="" error="Name is required." />
          <SelectField
            label="Export format"
            options={[
              { value: "wav", label: "WAV" },
              { value: "flac", label: "FLAC" },
            ]}
          />
          <div className="field">
            <span className="type-label">Search</span>
            <SearchField
              label="Search projects"
              placeholder="Search projects"
              value={search}
              onValueChange={setSearch}
            />
          </div>
        </div>
        <TextAreaField label="Notes" placeholder="What should this mix feel like?" />
        <div className="row">
          <Switch
            checked={on}
            onCheckedChange={setOn}
            label="Normalize preview"
            description="A switch with a description."
          />
          <Checkbox
            checked={checked}
            onCheckedChange={setChecked}
            label="After effects and fader"
          />
        </div>
      </Section>

      <Section id="tabs" title="Tabs and segmented controls">
        <Tabs
          label="Studio panels"
          value={tab}
          onValueChange={setTab}
          items={[
            { value: "mixer", label: "Mixer", icon: "sliders" },
            { value: "effects", label: "Effects", icon: "waves" },
            { value: "analysis", label: "Analysis", icon: "gauge" },
          ]}
        >
          <TabPanel value="mixer" className="ds-tabpanel">
            Mixer panel content.
          </TabPanel>
          <TabPanel value="effects" className="ds-tabpanel">
            Effects panel content.
          </TabPanel>
          <TabPanel value="analysis" className="ds-tabpanel">
            Analysis panel content.
          </TabPanel>
        </Tabs>
        <SegmentedControl
          label="View"
          iconOnly
          size="sm"
          value={view}
          onValueChange={setView}
          items={[
            { value: "grid", label: "Grid view", icon: "grid" },
            { value: "list", label: "List view", icon: "list" },
          ]}
        />
      </Section>

      <Section
        id="controls"
        title="Sliders, knobs, and meters"
        note="Values are local to this page."
      >
        <div className="ds-controls" style={trackStyle("mint")}>
          <div className="ds-control-box">
            <Slider
              label="Gain"
              showLabel
              value={gain}
              min={-60}
              max={12}
              step={0.1}
              defaultValue={0}
              format={(v) => formatDb(v, "dB")}
              onPreview={setGain}
              onCommit={setGain}
            />
            <Slider
              label="Pan"
              showLabel
              value={pan}
              min={-1}
              max={1}
              step={0.01}
              origin={0}
              defaultValue={0}
              format={formatPan}
              onPreview={setPan}
              onCommit={setPan}
            />
          </div>
          <div className="ds-control-box ds-control-row" style={trackStyle("peach")}>
            <Knob
              label="Frequency"
              log
              value={freq}
              min={20}
              max={20000}
              step={1}
              defaultValue={1000}
              format={formatHz}
              onPreview={setFreq}
              onCommit={setFreq}
            />
            <Knob
              label="Threshold"
              value={threshold}
              min={-60}
              max={0}
              step={0.5}
              defaultValue={-18}
              format={(v) => formatDb(v, "dB")}
              onPreview={setThreshold}
              onCommit={setThreshold}
            />
            <Knob
              label="Pan"
              origin={0}
              value={pan}
              min={-1}
              max={1}
              step={0.01}
              defaultValue={0}
              format={formatPan}
              onPreview={setPan}
              onCommit={setPan}
            />
          </div>
          <div className="ds-control-box ds-control-row ds-vertical" style={trackStyle("lavender")}>
            <Slider
              label="Fader"
              orientation="vertical"
              value={gain}
              min={-60}
              max={12}
              step={0.1}
              defaultValue={0}
              format={(v) => formatDb(v, "dB")}
              onPreview={setGain}
              onCommit={setGain}
            />
            <div className="stack-sm">
              <div className="row">
                <SyntheticMeter levelDb={-24} />
                <SyntheticMeter levelDb={-9} />
                <SyntheticMeter levelDb={-2} />
              </div>
              <span className="tag tag-neutral">Synthetic levels</span>
            </div>
          </div>
        </div>
      </Section>

      <Section
        id="waveforms"
        title="Waveforms"
        note="Synthetic signals drawn on canvas, colored by track."
      >
        <div className="stack-sm">
          {(["lavender", "peach", "mint", "sky"] as TrackColor[]).map((color, index) => (
            <div key={color} className="ds-wave" style={trackStyle(color)}>
              <span className="ds-wave-label">
                <Icon name={CATEGORY_ICONS[CATEGORIES[index]!]} size={16} />
                {CATEGORY_LABELS[CATEGORIES[index]!]} (synthetic)
              </span>
              <SyntheticWaveform seed={index + 1} />
            </div>
          ))}
        </div>
      </Section>

      <Section id="cards" title="Cards" note="Example content.">
        <div className="ds-cards">
          <article
            className="ds-project-card"
            style={
              {
                "--art-a": `var(--track-${colorFromId("demo-a")})`,
                "--art-b": "var(--track-lavender)",
              } as CSSProperties
            }
          >
            <div className="ds-project-art" aria-hidden="true">
              <Icon name="disc" size={40} />
            </div>
            <div className="stack-sm">
              <h3>Example project</h3>
              <p className="muted small">Updated today · 1 session · 48 kHz / 24-bit</p>
            </div>
          </article>

          <article className="ds-agent card" style={trackStyle("lavender")}>
            <p className="ds-agent-text">
              The <span className="tag">Lead vocal</span> sits under the guitars around 2-4 kHz. Try
              a gentle cut on the guitar bus instead of boosting the vocal.
            </p>
            <div className="ds-tool">
              <Icon name="sliders" size={16} />
              <span>
                <strong>Set EQ</strong> · Guitar bus · peak −2 dB at 3 kHz
              </span>
              <span className="tag tag-neutral">Example</span>
            </div>
            <div className="row">
              <IconButton
                icon="thumbs-up"
                size="sm"
                label="Helpful"
                aria-pressed={liked === "up"}
                onClick={() => setLiked(liked === "up" ? null : "up")}
              />
              <IconButton
                icon="thumbs-down"
                size="sm"
                label="Not helpful"
                aria-pressed={liked === "down"}
                onClick={() => setLiked(liked === "down" ? null : "down")}
              />
              <IconButton icon="copy" size="sm" label="Copy" />
            </div>
          </article>

          <div className="ds-import">
            {(
              [
                ["Stereo mix", "One finished file to master", "music", "mint"],
                ["Multitrack stems", "Several files to mix", "layers", "lavender"],
                ["DAW project", "Not supported yet", "folder", "peach"],
              ] as const
            ).map(([title, text, icon, color]) => (
              <button
                key={title}
                type="button"
                className="ds-import-card"
                style={trackStyle(color)}
                disabled={title === "DAW project"}
              >
                <span className="ds-track-icon">
                  <Icon name={icon} size={22} />
                </span>
                <strong>{title}</strong>
                <span className="muted small">{text}</span>
              </button>
            ))}
          </div>
        </div>
      </Section>

      <Section id="overlays" title="Dialogs, menus, tooltips, toasts">
        <div className="row">
          <Button onClick={() => setDialogOpen(true)}>Open dialog</Button>
          <Menu trigger={<Button iconEnd="chevron-down">Menu</Button>} align="start">
            <MenuLabel>Project</MenuLabel>
            <MenuItem icon="folder-open" onSelect={() => undefined}>
              Open
            </MenuItem>
            <MenuItem icon="star" onSelect={() => undefined}>
              Favorite
            </MenuItem>
            <MenuSeparator />
            <MenuItem icon="trash" danger onSelect={() => undefined}>
              Delete
            </MenuItem>
          </Menu>
          <Popover label="Example popover" trigger={<Button>Popover</Button>}>
            <p className="small">Popovers hold small forms, like the track color picker.</p>
          </Popover>
          <Tooltip content="Play or pause" shortcut="Space">
            <Button icon="play">Tooltip</Button>
          </Tooltip>
          <Button
            icon="check"
            onClick={() =>
              toast({ title: "Export ready", description: "Example toast.", tone: "success" })
            }
          >
            Success toast
          </Button>
          <Button
            icon="alert"
            onClick={() =>
              toast({ title: "Render failed", description: "Example toast.", tone: "error" })
            }
          >
            Error toast
          </Button>
        </div>
        <Dialog
          open={dialogOpen}
          onOpenChange={setDialogOpen}
          title="Example dialog"
          description="Radix handles focus and Escape; Motion animates it."
          footer={
            <>
              <Button variant="ghost" onClick={() => setDialogOpen(false)}>
                Cancel
              </Button>
              <Button variant="primary" onClick={() => setDialogOpen(false)}>
                Done
              </Button>
            </>
          }
        >
          <InputField label="Name" placeholder="Radio edit" />
        </Dialog>
      </Section>

      <Section id="feedback" title="Loading and processing">
        <div className="grid-2">
          <div className="stack">
            <Progress label="Determinate example" value={0.62} showValue />
            <Progress label="Indeterminate example" />
            <div className="row">
              <AudioLines label="Processing" />
              <span className="small muted">Indeterminate activity</span>
            </div>
          </div>
          <div className="stack-sm">
            <Skeleton height="7rem" radius="var(--radius-lg)" />
            <Skeleton width="60%" />
            <Skeleton width="35%" />
          </div>
        </div>
        <div className="grid-2">
          <Loading label="Loading tracks" />
          <EmptyState icon="upload" title="Drop audio files here">
            <p className="muted small">Empty state with an icon.</p>
          </EmptyState>
        </div>
        <ErrorMessage message="Could not reach the server." onRetry={() => undefined} />
      </Section>

      <Section
        id="motion"
        title="Motion presets"
        note="Spring and tween presets from src/design/motion.ts."
      >
        <div className="row">
          <Button icon="refresh" onClick={() => setReplay((n) => n + 1)}>
            Replay
          </Button>
        </div>
        <div className="ds-motion" key={replay}>
          {MOTION_PRESETS.map(([name, variants]) => (
            <motion.div
              key={name}
              className="ds-motion-box"
              variants={variants}
              initial="hidden"
              animate="visible"
            >
              <code>{name}</code>
            </motion.div>
          ))}
          <motion.div
            className="ds-motion-box"
            variants={stagger(0.08)}
            initial="hidden"
            animate="visible"
          >
            <code>stagger</code>
            <div className="row">
              {[0, 1, 2, 3].map((i) => (
                <motion.span key={i} className="ds-dot" variants={fadeUp} />
              ))}
            </div>
          </motion.div>
          <motion.div
            className="ds-motion-box"
            whileHover={{ y: -4 }}
            whileTap={{ scale: 0.97 }}
            transition={spring.snappy}
          >
            <code>spring.snappy (hover)</code>
          </motion.div>
        </div>
      </Section>

      <Section
        id="reactive-channels"
        title="Reactive channels"
        note="Synthetic signal — demo only. In the app, outlines follow the real per-track levels of the live mix."
      >
        <SyntheticChannels />
      </Section>
    </div>
  );
}
