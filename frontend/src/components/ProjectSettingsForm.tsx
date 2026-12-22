import { useState } from "react";

import { errorMessage } from "../api/client";
import type { AIProvider, BitDepth, ExportFormat, ProjectSettings, SampleRate } from "../api/types";
import { type Errors, useForm } from "../hooks/useForm";
import { useUpdateProjectSettings } from "../hooks/useProjects";
import { InputField, SelectField } from "./FormField";
import { Button } from "./ui/Button";
import { Icon } from "./ui/Icon";

type SettingsValues = {
  sample_rate: string;
  bit_depth: string;
  target_lufs: string;
  true_peak_ceiling_db: string;
  export_format: string;
  ai_provider: string;
  ollama_model: string;
  genre: string;
};

const SAMPLE_RATES = [44100, 48000, 88200, 96000].map((rate) => ({
  value: String(rate),
  label: `${rate / 1000} kHz`,
}));
const BIT_DEPTHS = [16, 24, 32].map((depth) => ({
  value: String(depth),
  label: depth === 32 ? "32-bit float" : `${depth}-bit`,
}));
const EXPORT_FORMATS = [
  { value: "wav", label: "WAV" },
  { value: "flac", label: "FLAC" },
];
const AI_PROVIDERS = [
  { value: "none", label: "None (manual only)" },
  { value: "codex", label: "OpenAI Codex CLI" },
  { value: "ollama", label: "Ollama (local Llama models)" },
];

function toValues(settings: ProjectSettings): SettingsValues {
  return {
    sample_rate: String(settings.sample_rate),
    bit_depth: String(settings.bit_depth),
    target_lufs: String(settings.target_lufs),
    true_peak_ceiling_db: String(settings.true_peak_ceiling_db),
    export_format: settings.export_format,
    ai_provider: settings.ai_provider,
    ollama_model: settings.ollama_model ?? "",
    genre: settings.genre ?? "",
  };
}

function inRange(value: string, min: number, max: number): boolean {
  const number = Number(value);
  return value.trim() !== "" && Number.isFinite(number) && number >= min && number <= max;
}

function validate(values: SettingsValues): Errors<SettingsValues> {
  const errors: Errors<SettingsValues> = {};
  if (!inRange(values.target_lufs, -30, -5)) {
    errors.target_lufs = "Use a value from -30 to -5 LUFS.";
  }
  if (!inRange(values.true_peak_ceiling_db, -6, 0)) {
    errors.true_peak_ceiling_db = "Use a value from -6 to 0 dBTP.";
  }
  if (values.ollama_model.length > 200) errors.ollama_model = "Keep it under 200 characters.";
  if (values.genre.length > 50) errors.genre = "Keep it under 50 characters.";
  return errors;
}

export function ProjectSettingsForm({
  projectId,
  settings,
}: {
  projectId: string;
  settings: ProjectSettings;
}) {
  const form = useForm(toValues(settings), validate);
  const update = useUpdateProjectSettings(projectId);
  const [saved, setSaved] = useState(false);

  const submit = form.handleSubmit(async (values) => {
    setSaved(false);
    try {
      await update.mutateAsync({
        sample_rate: Number(values.sample_rate) as SampleRate,
        bit_depth: Number(values.bit_depth) as BitDepth,
        target_lufs: Number(values.target_lufs),
        true_peak_ceiling_db: Number(values.true_peak_ceiling_db),
        export_format: values.export_format as ExportFormat,
        ai_provider: values.ai_provider as AIProvider,
        ollama_model: values.ollama_model.trim() || null,
        genre: values.genre.trim() || null,
      });
      setSaved(true);
    } catch {
      // The error is shown from update.error.
    }
  });

  return (
    <form className="stack" onSubmit={submit} noValidate onChange={() => setSaved(false)}>
      <div className="grid-2">
        <SelectField label="Sample rate" options={SAMPLE_RATES} {...form.field("sample_rate")} />
        <SelectField label="Bit depth" options={BIT_DEPTHS} {...form.field("bit_depth")} />
        <InputField
          label="Loudness target (LUFS)"
          type="number"
          step="0.5"
          hint="-14 suits most streaming services."
          {...form.field("target_lufs")}
        />
        <InputField
          label="True peak ceiling (dBTP)"
          type="number"
          step="0.1"
          {...form.field("true_peak_ceiling_db")}
        />
        <SelectField
          label="Export format"
          options={EXPORT_FORMATS}
          {...form.field("export_format")}
        />
        <InputField
          label="Genre"
          placeholder="Not set"
          hint="Uses the preferences you saved for this genre."
          {...form.field("genre")}
        />
        <SelectField label="AI assistant" options={AI_PROVIDERS} {...form.field("ai_provider")} />
        {form.values.ai_provider === "ollama" && (
          <InputField
            label="Ollama model"
            placeholder="llama3.1:8b"
            hint="Any model you have pulled with `ollama pull`."
            {...form.field("ollama_model")}
          />
        )}
      </div>
      {update.error && (
        <p className="form-error" role="alert">
          {errorMessage(update.error)}
        </p>
      )}
      <div className="row">
        <Button type="submit" variant="primary" loading={update.isPending}>
          {update.isPending ? "Saving..." : "Save settings"}
        </Button>
        {saved && (
          <span className="saved-note" role="status">
            <Icon name="check" size={15} />
            Saved
          </span>
        )}
      </div>
    </form>
  );
}
