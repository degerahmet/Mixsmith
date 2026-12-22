const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

export function formatDate(iso: string): string {
  return dateFormat.format(new Date(iso));
}

/** "48 kHz / 24-bit" */
export function formatFormat({
  sample_rate,
  bit_depth,
}: {
  sample_rate: number;
  bit_depth: number;
}): string {
  return `${sample_rate / 1000} kHz / ${bit_depth}-bit`;
}
