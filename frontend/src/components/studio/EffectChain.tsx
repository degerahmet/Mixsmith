/**
 * An editable effect chain (a track's insert effects or the master bus). Each effect is a
 * card with its icon, an on/off switch, knobs for the main settings, advanced settings
 * folded away, reset, remove, and move up/down. Changes are committed through `onChange`
 * when a gesture ends; knobs preview locally while dragging.
 *
 * Effects are processed offline by the backend (renders and analysis); live playback in
 * the browser applies only gain, pan, mute, and solo.
 */
import { AnimatePresence, motion } from "motion/react";
import { Switch as SwitchPrimitive } from "radix-ui";
import { type CSSProperties, type ReactNode, useId, useState } from "react";

import type { EQBand, Effect, EffectInput } from "../../api/types";
import { collapse, spring } from "../../design/motion";
import { SelectField } from "../FormField";
import { EmptyState } from "../Status";
import { Button, IconButton } from "../ui/Button";
import { Switch } from "../ui/Controls";
import { Icon } from "../ui/Icon";
import { Knob } from "../ui/Knob";
import { Menu, MenuItem, MenuLabel } from "../ui/Menu";
import { SegmentedControl } from "../ui/Tabs";
import { Tooltip } from "../ui/Tooltip";
import { EffectCurve } from "./effects/EffectCurve";
import {
  BAND_PARAMS,
  DEFAULT_BAND,
  DEFAULT_MONO_BELOW_HZ,
  DEFAULTS,
  EFFECT_ORDER,
  MAX_CHAIN_LENGTH,
  MAX_EQ_BANDS,
  META,
  MONO_BELOW_PARAM,
  PARAMS,
  type ParamSpec,
  readNumber,
  SLOPES,
  TRACK_ONLY,
} from "./effects/specs";

interface EffectChainProps {
  title: string;
  effects: Effect[];
  onChange: (effects: (Effect | EffectInput)[]) => void;
  disabled?: boolean;
  style?: CSSProperties;
  /** Tracks a sidechain can listen to. Without them, track-only effects are not offered. */
  sources?: SidechainSource[];
}

export interface SidechainSource {
  /** The track's stored file name. */
  value: string;
  label: string;
}

interface Entry {
  key: string;
  effect: Effect;
}

let keyCounter = 0;
const newKey = () => `fx-${++keyCounter}`;

/** Keep stable keys across updates so cards animate when reordered instead of remounting. */
function syncEntries(previous: Entry[], effects: Effect[]): Entry[] {
  if (previous.length === effects.length) {
    return effects.map((effect, index) => ({ key: previous[index]!.key, effect }));
  }
  return effects.map((effect) => ({ key: newKey(), effect }));
}

export function EffectChain({
  title,
  effects,
  onChange,
  disabled = false,
  style,
  sources,
}: EffectChainProps) {
  const [entries, setEntries] = useState<Entry[]>(() => syncEntries([], effects));
  const [seen, setSeen] = useState(effects);
  if (seen !== effects) {
    setSeen(effects);
    setEntries((current) => syncEntries(current, effects));
  }

  function commit(next: Entry[]) {
    setEntries(next);
    onChange(next.map((entry) => entry.effect));
  }

  const replace = (index: number, effect: Effect) =>
    commit(entries.map((entry, i) => (i === index ? { ...entry, effect } : entry)));

  function move(index: number, by: -1 | 1) {
    const target = index + by;
    if (target < 0 || target >= entries.length) return;
    const next = [...entries];
    [next[index], next[target]] = [next[target]!, next[index]!];
    commit(next);
  }

  const full = entries.length >= MAX_CHAIN_LENGTH;
  const addMenu = (
    <Menu
      align="end"
      trigger={
        <Button variant="soft" size="sm" icon="plus" disabled={disabled || full}>
          Add effect
        </Button>
      }
    >
      <MenuLabel>Add to the end of the chain</MenuLabel>
      {EFFECT_ORDER.filter((type) => sources || !TRACK_ONLY.includes(type)).map((type) => (
        <MenuItem
          key={type}
          icon={META[type].icon}
          onSelect={() =>
            commit([...entries, { key: newKey(), effect: structuredClone(DEFAULTS[type]) }])
          }
        >
          <span className="fx-menu-text">
            <span>{META[type].name}</span>
            <span className="fx-menu-hint">{META[type].description}</span>
          </span>
        </MenuItem>
      ))}
    </Menu>
  );

  return (
    <section
      className="fx-chain"
      style={style}
      aria-label={title}
      data-disabled={disabled || undefined}
    >
      <header className="fx-chain-header">
        <h3 className="fx-chain-title">
          {title}
          <span className="fx-chain-count tech">{entries.length}</span>
        </h3>
        {entries.length > 0 && addMenu}
      </header>
      {entries.length === 0 ? (
        <EmptyState title="No effects yet" icon="sliders">
          <p className="muted small">
            Add an EQ, compressor, or reverb. Effects are heard in renders and exports.
          </p>
          {addMenu}
        </EmptyState>
      ) : (
        <ol className="fx-list">
          <AnimatePresence initial={false}>
            {entries.map((entry, index) => (
              <motion.li
                key={entry.key}
                layout
                className="fx-list-item"
                initial={{ opacity: 0, y: 8, scale: 0.98 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                exit={{ opacity: 0, scale: 0.96, transition: { duration: 0.14 } }}
                transition={spring.layout}
              >
                <EffectCard
                  effect={entry.effect}
                  position={index + 1}
                  count={entries.length}
                  disabled={disabled}
                  sources={sources}
                  onCommit={(effect) => replace(index, effect)}
                  onRemove={() => commit(entries.filter((_, i) => i !== index))}
                  onMove={(by) => move(index, by)}
                />
              </motion.li>
            ))}
          </AnimatePresence>
        </ol>
      )}
    </section>
  );
}

interface EffectCardProps {
  effect: Effect;
  position: number;
  count: number;
  disabled: boolean;
  onCommit: (effect: Effect) => void;
  onRemove: () => void;
  onMove: (by: -1 | 1) => void;
  /** Which neighbours the effect may swap with; by default anywhere in the chain. */
  canMoveUp?: boolean;
  canMoveDown?: boolean;
  /** Replaces "reset to defaults", for chains whose starting point is generated. */
  onReset?: () => void;
  /** Extra text under the header, for example why the effect is there. */
  note?: ReactNode;
  sources?: SidechainSource[];
}

export function EffectCard({
  effect,
  position,
  count,
  disabled,
  onCommit,
  onRemove,
  onMove,
  canMoveUp = position > 1,
  canMoveDown = position < count,
  onReset,
  note,
  sources = [],
}: EffectCardProps) {
  const meta = META[effect.type];
  const advancedId = useId();
  const [expanded, setExpanded] = useState(false);
  // Values shown while a knob is dragged; cleared when the saved effect changes.
  const [preview, setPreview] = useState<Effect | null>(null);
  const [seen, setSeen] = useState(effect);
  if (seen !== effect) {
    setSeen(effect);
    setPreview(null);
  }
  const shown = preview ?? effect;
  const params = PARAMS[effect.type];
  const main = params.filter((param) => !param.advanced);
  const advanced = params.filter((param) => param.advanced);
  const hasAdvanced = advanced.length > 0 || effect.type === "limiter";
  const isDefault =
    JSON.stringify({ ...effect, enabled: true }) === JSON.stringify(DEFAULTS[effect.type]);

  const set = (key: string, value: unknown) => ({ ...shown, [key]: value }) as Effect;

  function knob(param: ParamSpec) {
    return (
      <Knob
        key={param.key}
        label={param.label}
        ariaLabel={`${meta.name} ${param.label.toLowerCase()}`}
        value={readNumber(shown, param.key)}
        min={param.min}
        max={param.max}
        step={param.step}
        format={param.format}
        log={param.log}
        origin={param.origin}
        defaultValue={
          param === MONO_BELOW_PARAM
            ? DEFAULT_MONO_BELOW_HZ
            : readNumber(DEFAULTS[effect.type], param.key)
        }
        disabled={disabled}
        onPreview={(value) => setPreview(set(param.key, value))}
        onCommit={(value) => onCommit(set(param.key, value))}
      />
    );
  }

  return (
    <article
      className="fx-card"
      data-type={effect.type}
      data-enabled={effect.enabled}
      aria-label={`${meta.name}, effect ${position} of ${count}${effect.enabled ? "" : ", bypassed"}`}
    >
      <header className="fx-card-header">
        <span className="fx-card-icon">
          <Icon name={meta.icon} size={18} />
        </span>
        <div className="fx-card-heading">
          <h4 className="fx-card-name">{meta.name}</h4>
          <span className="fx-card-state">{effect.enabled ? meta.description : "Bypassed"}</span>
        </div>
        <SwitchPrimitive.Root
          className="switch fx-switch"
          checked={effect.enabled}
          disabled={disabled}
          aria-label={`${meta.name} on`}
          onCheckedChange={(enabled) => onCommit({ ...effect, enabled })}
        >
          <SwitchPrimitive.Thumb className="switch-thumb" />
        </SwitchPrimitive.Root>
      </header>

      {note && <p className="fx-card-note">{note}</p>}

      <EffectCurve effect={shown} />

      {effect.type === "eq" ? (
        <EqBands
          effect={shown as Extract<Effect, { type: "eq" }>}
          disabled={disabled}
          onPreview={setPreview}
          onCommit={onCommit}
        />
      ) : (
        <div className="fx-knobs" role="group" aria-label={`${meta.name} settings`}>
          {main.map(knob)}
        </div>
      )}

      {(effect.type === "highpass" || effect.type === "lowpass") && (
        <div className="fx-field">
          <span className="fx-field-label" id={`${advancedId}-slope`}>
            Slope
          </span>
          <SegmentedControl
            size="sm"
            label={`${meta.name} slope in dB per octave`}
            value={String(effect.slope_db_per_octave)}
            items={SLOPES.map((slope) => ({
              value: String(slope),
              label: String(slope),
              disabled,
            }))}
            onValueChange={(value) => onCommit({ ...effect, slope_db_per_octave: Number(value) })}
          />
          <span className="fx-field-unit">dB/oct</span>
        </div>
      )}

      {effect.type === "sidechain" && (
        <SelectField
          label="Listen to"
          hint="Turns this track down while that one plays. Heard in renders."
          value={effect.source ?? ""}
          disabled={disabled}
          options={[
            { value: "", label: "Choose a track" },
            ...sources,
            ...(effect.source && !sources.some((s) => s.value === effect.source)
              ? [{ value: effect.source, label: "A track that was removed" }]
              : []),
          ]}
          onChange={(event) => onCommit({ ...effect, source: event.target.value || null })}
        />
      )}

      {effect.type === "stereo_width" && (
        <>
          <Switch
            label="Center the low end"
            description="Bass below the corner plays the same on both sides"
            checked={effect.mono_below_hz !== null}
            disabled={disabled}
            onCheckedChange={(on) =>
              onCommit({ ...effect, mono_below_hz: on ? DEFAULT_MONO_BELOW_HZ : null })
            }
          />
          {effect.mono_below_hz !== null && (
            <div className="fx-knobs" role="group" aria-label="Low end settings">
              {knob(MONO_BELOW_PARAM)}
            </div>
          )}
        </>
      )}

      {hasAdvanced && (
        <>
          <AnimatePresence initial={false}>
            {expanded && (
              <motion.div
                id={advancedId}
                className="fx-advanced"
                variants={collapse}
                initial="collapsed"
                animate="expanded"
                exit="collapsed"
              >
                <div className="fx-advanced-inner">
                  {advanced.length > 0 && (
                    <div
                      className="fx-knobs"
                      role="group"
                      aria-label={`More ${meta.name} settings`}
                    >
                      {advanced.map(knob)}
                    </div>
                  )}
                  {effect.type === "compressor" && (
                    <Switch
                      label="Link left and right"
                      description="The same gain on both sides keeps the stereo image still"
                      checked={effect.link_channels}
                      disabled={disabled}
                      onCheckedChange={(link_channels) => onCommit({ ...effect, link_channels })}
                    />
                  )}
                  {effect.type === "saturation" && (
                    <div className="fx-field">
                      <span className="fx-field-label">Oversampling</span>
                      <SegmentedControl
                        size="sm"
                        label="Saturation oversampling"
                        value={String(effect.oversampling)}
                        items={["1", "2", "4"].map((value) => ({
                          value,
                          label: `${value}x`,
                          disabled,
                        }))}
                        onValueChange={(value) =>
                          onCommit({ ...effect, oversampling: Number(value) as 1 | 2 | 4 })
                        }
                      />
                    </div>
                  )}
                  {effect.type === "delay" && (
                    <Switch
                      label="Ping-pong"
                      description="Echoes alternate between left and right"
                      checked={effect.ping_pong}
                      disabled={disabled}
                      onCheckedChange={(ping_pong) => onCommit({ ...effect, ping_pong })}
                    />
                  )}
                  {effect.type === "limiter" && (
                    <Switch
                      label="True peak"
                      description="Limit oversampled peaks, not just sample peaks"
                      checked={effect.true_peak}
                      disabled={disabled}
                      onCheckedChange={(true_peak) => onCommit({ ...effect, true_peak })}
                    />
                  )}
                </div>
              </motion.div>
            )}
          </AnimatePresence>
        </>
      )}

      <footer className="fx-card-footer">
        {hasAdvanced ? (
          <button
            type="button"
            className="fx-more"
            aria-expanded={expanded}
            aria-controls={advancedId}
            onClick={() => setExpanded((open) => !open)}
          >
            <span className="fx-more-chevron" data-open={expanded}>
              <Icon name="chevron-down" size={15} animation="none" />
            </span>
            {expanded ? "Fewer settings" : "More settings"}
          </button>
        ) : (
          <span />
        )}
        <div className="fx-card-actions">
          <Tooltip content="Move up">
            <button
              type="button"
              className="btn btn-ghost btn-sm btn-icon"
              aria-label={`Move ${meta.name} up`}
              disabled={disabled || !canMoveUp}
              onClick={() => onMove(-1)}
            >
              <span className="fx-flip">
                <Icon name="chevron-down" size={15} animation="none" />
              </span>
            </button>
          </Tooltip>
          <Tooltip content="Move down">
            <button
              type="button"
              className="btn btn-ghost btn-sm btn-icon"
              aria-label={`Move ${meta.name} down`}
              disabled={disabled || !canMoveDown}
              onClick={() => onMove(1)}
            >
              <Icon name="chevron-down" size={15} animation="none" />
            </button>
          </Tooltip>
          <IconButton
            icon="reset"
            size="sm"
            label={
              onReset
                ? `Reset ${meta.name} to generated settings`
                : `Reset ${meta.name} to defaults`
            }
            disabled={disabled || (!onReset && isDefault)}
            onClick={
              onReset ??
              (() =>
                onCommit({
                  ...structuredClone(DEFAULTS[effect.type]),
                  enabled: effect.enabled,
                } as Effect))
            }
          />
          <IconButton
            icon="trash"
            size="sm"
            variant="ghost-danger"
            label={`Remove ${meta.name}`}
            disabled={disabled}
            onClick={onRemove}
          />
        </div>
      </footer>
    </article>
  );
}

const BAND_KINDS: { value: EQBand["kind"]; label: string }[] = [
  { value: "low_shelf", label: "Low shelf" },
  { value: "peak", label: "Bell" },
  { value: "high_shelf", label: "High shelf" },
];

type EqEffect = Extract<Effect, { type: "eq" }>;

function EqBands({
  effect,
  disabled,
  onPreview,
  onCommit,
}: {
  effect: EqEffect;
  disabled: boolean;
  onPreview: (effect: Effect) => void;
  onCommit: (effect: Effect) => void;
}) {
  const withBands = (bands: EQBand[]): EqEffect => ({ ...effect, bands });
  const setBand = (index: number, band: EQBand) =>
    withBands(effect.bands.map((current, i) => (i === index ? band : current)));

  function addBand() {
    // Spread new bands across the spectrum so they do not stack on one frequency.
    const spots = [100, 1000, 5000, 300, 3000, 10_000, 60, 600, 8000, 200, 2000, 15_000];
    const frequency_hz = spots[effect.bands.length % spots.length] ?? 1000;
    onCommit(withBands([...effect.bands, { ...DEFAULT_BAND, frequency_hz }]));
  }

  return (
    <div className="fx-bands">
      {effect.bands.length === 0 && (
        <p className="muted small">No bands yet. Add one to boost or cut a range.</p>
      )}
      {effect.bands.map((band, index) => {
        const name = `Band ${index + 1}`;
        return (
          <div
            className="fx-band"
            key={index}
            data-enabled={band.enabled}
            role="group"
            aria-label={`EQ ${name.toLowerCase()}`}
          >
            <div className="fx-band-head">
              <button
                type="button"
                className="fx-band-toggle"
                aria-pressed={band.enabled}
                aria-label={`${name} on`}
                disabled={disabled}
                onClick={() => onCommit(setBand(index, { ...band, enabled: !band.enabled }))}
              >
                <span className="status-dot" data-status={band.enabled ? "ok" : undefined} />
                {name}
              </button>
              <SegmentedControl
                size="sm"
                label={`${name} type`}
                value={band.kind}
                items={BAND_KINDS.map((kind) => ({ ...kind, disabled }))}
                onValueChange={(kind) => onCommit(setBand(index, { ...band, kind }))}
              />
              <IconButton
                icon="x"
                size="sm"
                label={`Remove ${name.toLowerCase()}`}
                disabled={disabled}
                onClick={() => onCommit(withBands(effect.bands.filter((_, i) => i !== index)))}
              />
            </div>
            <div className="fx-knobs">
              {BAND_PARAMS.map((param) => (
                <Knob
                  key={param.key}
                  label={param.label}
                  ariaLabel={`${name} ${param.label.toLowerCase()}`}
                  value={readNumber(band, param.key)}
                  min={param.min}
                  max={param.max}
                  step={param.step}
                  format={param.format}
                  log={param.log}
                  origin={param.origin}
                  size={40}
                  defaultValue={readNumber(DEFAULT_BAND, param.key)}
                  disabled={disabled}
                  onPreview={(value) => onPreview(setBand(index, { ...band, [param.key]: value }))}
                  onCommit={(value) => onCommit(setBand(index, { ...band, [param.key]: value }))}
                />
              ))}
            </div>
          </div>
        );
      })}
      <Button
        variant="ghost"
        size="sm"
        icon="plus"
        disabled={disabled || effect.bands.length >= MAX_EQ_BANDS}
        onClick={addBand}
      >
        Add band
      </Button>
    </div>
  );
}
