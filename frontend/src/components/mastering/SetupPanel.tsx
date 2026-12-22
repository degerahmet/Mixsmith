import { useRef, useState } from "react";

import { errorMessage } from "../../api/client";
import type {
  BasicControls,
  Mastering,
  MasteringEdit,
  MasteringTargets,
  ReferenceOptions,
} from "../../api/masteringTypes";
import { AUDIO_ACCEPT } from "../../api/audio";
import { formatDb } from "../../audio/format";
import {
  useDeleteProfile,
  useImportReference,
  useProfiles,
  useReferences,
  useSaveProfile,
} from "../../hooks/useMastering";
import { InputField, SelectField } from "../FormField";
import { Button, IconButton } from "../ui/Button";
import { Slider, Switch } from "../ui/Controls";
import { Dialog } from "../ui/Dialog";

const CONTROLS: { key: Exclude<keyof BasicControls, "intensity">; label: string; hint: string }[] =
  [
    { key: "loudness", label: "Loudness", hint: "How loud the master aims to be" },
    { key: "warmth", label: "Warmth", hint: "Fuller low mids and light saturation" },
    { key: "brightness", label: "Brightness", hint: "More or less presence and air" },
    { key: "bass", label: "Bass", hint: "Weight of the low end" },
    { key: "punch", label: "Punch", hint: "Keeps the front of drums and hits" },
    { key: "stereo_width", label: "Stereo width", hint: "Narrower or wider sides" },
    { key: "dynamics", label: "Dynamics", hint: "Right keeps more, left evens out more" },
  ];

const signed = (value: number) => {
  const percent = Math.round(value * 100);
  return percent > 0 ? `+${percent}` : String(percent);
};
const percent = (value: number) => `${Math.round(value * 100)}%`;
const title = (name: string) => name.charAt(0).toUpperCase() + name.slice(1).replaceAll("_", " ");

/** A slider that follows the drag locally and saves once, when it is let go. */
function DraftSlider({
  value,
  onSave,
  ...props
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  format: (value: number) => string;
  origin?: number;
  defaultValue?: number;
  disabled?: boolean;
  onSave: (value: number) => void;
}) {
  const [draft, setDraft] = useState<number | null>(null);
  const [seen, setSeen] = useState(value);
  if (seen !== value) {
    setSeen(value);
    setDraft(null);
  }
  return (
    <Slider
      {...props}
      showLabel
      value={draft ?? value}
      onPreview={setDraft}
      onCommit={(next) => {
        setDraft(next);
        if (next !== value) onSave(next);
      }}
    />
  );
}

interface SetupPanelProps {
  projectId: string;
  item: Mastering;
  targets: MasteringTargets;
  onEdit: (edit: MasteringEdit) => void;
}

/** What the master should be: profile, simple controls, targets, and a reference. */
export function SetupPanel({ projectId, item, targets, onEdit }: SetupPanelProps) {
  const profiles = useProfiles();
  const removeProfile = useDeleteProfile();
  const [saving, setSaving] = useState(false);
  const list = profiles.data ?? [];
  const current = list.find((p) => p.name === item.profile);
  const { controls } = item;
  const setTarget = (changes: Partial<MasteringTargets>) =>
    onEdit({ kind: "targets", ...targets, ...changes });

  return (
    <div className="mw-setup">
      <section className="mw-section">
        <SelectField
          label="Profile"
          value={item.profile}
          hint={current?.description}
          options={[
            ...(current ? [] : [{ value: item.profile, label: title(item.profile) }]),
            ...list
              // Matching needs something to match.
              .filter((p) => p.name !== "reference_match" || item.reference_file !== null)
              .map((p) => ({
                value: p.name,
                label: p.built_in ? title(p.name) : `${p.name} (yours)`,
              })),
          ]}
          onChange={(event) => onEdit({ kind: "generate", profile: event.target.value })}
        />
        <div className="mw-row">
          <Button size="sm" variant="ghost" icon="plus" onClick={() => setSaving(true)}>
            Save as my profile
          </Button>
          {current && !current.built_in && (
            <IconButton
              icon="trash"
              size="sm"
              variant="ghost-danger"
              label={`Delete the profile ${current.name}`}
              disabled={removeProfile.isPending}
              onClick={() => removeProfile.mutate(current.name)}
            />
          )}
        </div>
        {(profiles.error ?? removeProfile.error) && (
          <p className="ms-error small" role="alert">
            {errorMessage(profiles.error ?? removeProfile.error)}
          </p>
        )}
      </section>

      <section className="mw-section" aria-labelledby="mw-controls">
        <h3 className="section-label" id="mw-controls">
          Sound
        </h3>
        <p className="panel-hint">
          These rebuild the effect chain from the measurements. Undo brings back edits made by hand.
        </p>
        {CONTROLS.map(({ key, label, hint }) => (
          <div key={key} title={hint}>
            <DraftSlider
              label={label}
              value={controls[key]}
              min={-1}
              max={1}
              step={0.05}
              origin={0}
              defaultValue={0}
              format={signed}
              onSave={(value) =>
                onEdit({ kind: "generate", controls: { ...controls, [key]: value } })
              }
            />
          </div>
        ))}
        <DraftSlider
          label="Intensity"
          value={controls.intensity ?? current?.intensity ?? 0.6}
          min={0}
          max={1}
          step={0.05}
          defaultValue={current?.intensity}
          format={percent}
          onSave={(intensity) => onEdit({ kind: "generate", controls: { ...controls, intensity } })}
        />
      </section>

      <section className="mw-section" aria-labelledby="mw-targets">
        <h3 className="section-label" id="mw-targets">
          Targets
        </h3>
        <Switch
          label="Aim for a loudness"
          description="Off keeps the level and only holds the peak ceiling"
          checked={targets.integrated_lufs !== null}
          onCheckedChange={(on) =>
            setTarget({ integrated_lufs: on ? (current?.target_lufs ?? -14) : null })
          }
        />
        {targets.integrated_lufs !== null && (
          <DraftSlider
            label="Integrated loudness"
            value={targets.integrated_lufs}
            min={-24}
            max={-6}
            step={0.5}
            format={(value) => `${value.toFixed(1)} LUFS`}
            onSave={(integrated_lufs) => setTarget({ integrated_lufs })}
          />
        )}
        <DraftSlider
          label="True peak ceiling"
          value={targets.true_peak_dbtp}
          min={-6}
          max={0}
          step={0.1}
          format={(value) => formatDb(value, "dBTP")}
          onSave={(true_peak_dbtp) => setTarget({ true_peak_dbtp })}
        />
        <DraftSlider
          label="Most limiting allowed"
          value={targets.max_limiter_reduction_db}
          min={0}
          max={12}
          step={0.5}
          format={(value) => `${value.toFixed(1)} dB`}
          onSave={(max_limiter_reduction_db) => setTarget({ max_limiter_reduction_db })}
        />
        <p className="panel-hint">
          If a loudness needs more limiting than you allow, the master stays quieter and says why.
        </p>
      </section>

      <ReferenceSection projectId={projectId} item={item} onEdit={onEdit} />

      <SaveProfileDialog
        key={String(saving)}
        projectId={projectId}
        item={item}
        open={saving}
        onClose={() => setSaving(false)}
      />
    </div>
  );
}

function ReferenceSection({
  projectId,
  item,
  onEdit,
}: {
  projectId: string;
  item: Mastering;
  onEdit: (edit: MasteringEdit) => void;
}) {
  const references = useReferences(projectId);
  const importer = useImportReference(projectId);
  const input = useRef<HTMLInputElement>(null);
  const options = item.reference_options;
  const setOptions = (changes: Partial<ReferenceOptions>) =>
    onEdit({ kind: "generate", reference_options: { ...options, ...changes } });
  const error = references.error ?? importer.error;

  function choose(name: string) {
    if (name) onEdit({ kind: "generate", profile: "reference_match", reference_file: name });
    else {
      onEdit({
        kind: "generate",
        clear_reference: true,
        ...(item.profile === "reference_match" ? { profile: "balanced" } : {}),
      });
    }
  }

  return (
    <section className="mw-section" aria-labelledby="mw-reference">
      <h3 className="section-label" id="mw-reference">
        Reference
      </h3>
      <SelectField
        label="Reference track"
        value={item.reference_file ?? ""}
        hint="A finished song you like. It stays on this computer and is only measured."
        options={[
          { value: "", label: "None" },
          ...(references.data ?? []).map((r) => ({ value: r.file_name, label: r.file_name })),
        ]}
        onChange={(event) => choose(event.target.value)}
      />
      <input
        ref={input}
        type="file"
        accept={AUDIO_ACCEPT}
        hidden
        aria-label="Reference file"
        onChange={(event) => {
          const file = event.target.files?.[0];
          event.target.value = "";
          if (file) importer.mutate(file, { onSuccess: (added) => choose(added.file_name) });
        }}
      />
      <Button
        size="sm"
        icon="upload"
        loading={importer.isPending}
        onClick={() => input.current?.click()}
      >
        {importer.isPending ? "Importing..." : "Import a reference"}
      </Button>
      {error && (
        <p className="ms-error small" role="alert">
          {errorMessage(error)}
        </p>
      )}
      {item.reference_file && (
        <>
          <DraftSlider
            label="Tone match"
            value={options.tonal_intensity}
            min={0}
            max={1}
            step={0.05}
            defaultValue={0.5}
            format={percent}
            onSave={(tonal_intensity) => setOptions({ tonal_intensity })}
          />
          <DraftSlider
            label="Largest correction"
            value={options.max_correction_db}
            min={0}
            max={6}
            step={0.5}
            defaultValue={3}
            format={(value) => `${value.toFixed(1)} dB`}
            onSave={(max_correction_db) => setOptions({ max_correction_db })}
          />
          <Switch
            label="Match loudness"
            checked={options.match_loudness}
            onCheckedChange={(match_loudness) => setOptions({ match_loudness })}
          />
          <Switch
            label="Match dynamics"
            checked={options.match_dynamics}
            onCheckedChange={(match_dynamics) => setOptions({ match_dynamics })}
          />
          <Switch
            label="Match stereo width"
            checked={options.match_stereo}
            onCheckedChange={(match_stereo) => setOptions({ match_stereo })}
          />
        </>
      )}
    </section>
  );
}

function SaveProfileDialog({
  projectId,
  item,
  open,
  onClose,
}: {
  projectId: string;
  item: Mastering;
  open: boolean;
  onClose: () => void;
}) {
  const save = useSaveProfile(projectId, item.id);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => !next && onClose()}
      title="Save as my profile"
      description="Keeps this profile with your sound controls and targets, on this computer. Effects edited by hand are not part of a profile."
      size="sm"
    >
      <form
        className="stack"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate({ name: name.trim(), description }, { onSuccess: onClose });
        }}
      >
        <InputField
          label="Name"
          value={name}
          maxLength={60}
          required
          error={save.error ? errorMessage(save.error) : undefined}
          onChange={(event) => setName(event.target.value)}
        />
        <InputField
          label="Description (optional)"
          value={description}
          maxLength={400}
          onChange={(event) => setDescription(event.target.value)}
        />
        <Button type="submit" variant="primary" loading={save.isPending} disabled={!name.trim()}>
          Save profile
        </Button>
      </form>
    </Dialog>
  );
}
