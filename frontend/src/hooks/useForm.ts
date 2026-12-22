import { type ChangeEvent, type FormEvent, useState } from "react";

type Values = Record<string, string>;
export type Errors<T extends Values> = Partial<Record<keyof T, string>>;

/**
 * Minimal form state. Errors appear after the first submit attempt and then
 * update as the user types, so people are not scolded before they finish.
 */
export function useForm<T extends Values>(initial: T, validate: (values: T) => Errors<T>) {
  const [values, setValues] = useState<T>(initial);
  const [submitted, setSubmitted] = useState(false);
  const errors: Errors<T> = submitted ? validate(values) : {};

  function field(name: keyof T & string) {
    return {
      name,
      value: values[name],
      error: errors[name],
      onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
        setValues((current) => ({ ...current, [name]: event.target.value })),
    };
  }

  function handleSubmit(onValid: (values: T) => unknown) {
    return (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      setSubmitted(true);
      if (Object.keys(validate(values)).length > 0) {
        const form = event.currentTarget;
        // Move focus to the first invalid field once the error state has rendered.
        requestAnimationFrame(() =>
          form.querySelector<HTMLElement>("[aria-invalid=true]")?.focus(),
        );
        return;
      }
      onValid(values);
    };
  }

  function reset(next: T = initial) {
    setValues(next);
    setSubmitted(false);
  }

  return { values, errors, field, handleSubmit, reset };
}
