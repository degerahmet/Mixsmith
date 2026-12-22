/** "1:05.250" (minutes, seconds, milliseconds). */
export function formatTime(seconds: number, precise = true): string {
  const safe = Math.max(0, Number.isFinite(seconds) ? seconds : 0);
  const minutes = Math.floor(safe / 60);
  const rest = safe - minutes * 60;
  const secondsText = precise
    ? rest.toFixed(3).padStart(6, "0")
    : String(Math.floor(rest)).padStart(2, "0");
  return `${minutes}:${secondsText}`;
}

/** "-6.0 dB", "+1.5 dB", or "-inf". */
export function formatDb(value: number | null | undefined, unit = "dB", digits = 1): string {
  if (value === null || value === undefined) return "n/a";
  if (!Number.isFinite(value) || value <= -120) return `-inf ${unit}`;
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(digits)} ${unit}`;
}

/** "C", "L25", "R100". */
export function formatPan(pan: number): string {
  const amount = Math.round(Math.abs(pan) * 100);
  if (amount === 0) return "C";
  return `${pan < 0 ? "L" : "R"}${amount}`;
}

/** "80 Hz", "1.2 kHz". */
export function formatHz(hz: number): string {
  if (hz >= 1000) return `${(hz / 1000).toFixed(hz >= 10_000 ? 0 : 1)} kHz`;
  return `${Math.round(hz)} Hz`;
}
