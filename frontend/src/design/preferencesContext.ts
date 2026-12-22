import { createContext, useContext } from "react";

export type ThemeChoice = "dark" | "light" | "system";
export type MotionChoice = "system" | "reduced";

export interface PreferencesValue {
  theme: ThemeChoice;
  /** The theme actually shown, after resolving "system". */
  resolvedTheme: "dark" | "light";
  setTheme: (theme: ThemeChoice) => void;
  motion: MotionChoice;
  setMotion: (motion: MotionChoice) => void;
  /** True when decorative motion should be skipped (system setting or the user's choice). */
  reducedMotion: boolean;
}

export const PreferencesContext = createContext<PreferencesValue | null>(null);

export function usePreferences(): PreferencesValue {
  const value = useContext(PreferencesContext);
  if (!value) throw new Error("usePreferences needs <PreferencesProvider>");
  return value;
}
