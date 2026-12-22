import type { ProjectInput } from "../api/types";
import { type Errors, useForm } from "../hooks/useForm";
import { InputField, TextAreaField } from "./FormField";
import { Button } from "./ui/Button";

const NAME_MAX = 200;
const DESCRIPTION_MAX = 2000;

type ProjectValues = { name: string; description: string };

function validate(values: ProjectValues): Errors<ProjectValues> {
  const errors: Errors<ProjectValues> = {};
  if (!values.name.trim()) errors.name = "Name is required.";
  else if (values.name.length > NAME_MAX) errors.name = `Keep it under ${NAME_MAX} characters.`;
  if (values.description.length > DESCRIPTION_MAX) {
    errors.description = `Keep it under ${DESCRIPTION_MAX} characters.`;
  }
  return errors;
}

interface ProjectFormProps {
  initial?: ProjectValues;
  submitLabel: string;
  isSubmitting: boolean;
  serverError?: string;
  /** Resolve to clear the form (used after creating), or return nothing to keep it. */
  onSubmit: (input: ProjectInput) => Promise<"reset" | void>;
  onCancel?: () => void;
}

export function ProjectForm({
  initial = { name: "", description: "" },
  submitLabel,
  isSubmitting,
  serverError,
  onSubmit,
  onCancel,
}: ProjectFormProps) {
  const form = useForm(initial, validate);

  const submit = form.handleSubmit(async (values) => {
    const description = values.description.trim();
    const result = await onSubmit({ name: values.name.trim(), description: description || null });
    if (result === "reset") form.reset();
  });

  return (
    <form className="stack" onSubmit={submit} noValidate>
      <InputField
        label="Project name"
        placeholder="Song or record title"
        maxLength={NAME_MAX}
        required
        {...form.field("name")}
      />
      <TextAreaField
        label="Notes"
        hint="Optional. Genre, references, what the mix should feel like."
        rows={2}
        maxLength={DESCRIPTION_MAX}
        {...form.field("description")}
      />
      {serverError && (
        <p className="form-error" role="alert">
          {serverError}
        </p>
      )}
      <div className="row form-actions">
        {onCancel && (
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" variant="primary" loading={isSubmitting}>
          {isSubmitting ? "Saving..." : submitLabel}
        </Button>
      </div>
    </form>
  );
}
