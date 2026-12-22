/**
 * Appearance preferences: theme (dark first) and motion. Stored in localStorage on this
 * machine and applied to <html> as data-theme and data-motion, which the CSS tokens read.
 * index.html applies the stored theme before React loads, so there is no flash.
 */
import { MotionConfig } from "motion/react";
import { type ReactNode, useEffect, useMemo, useState, useSyncExternalStore } from "react";

import {
  type MotionChoice,
  PreferencesContext,
  type PreferencesValue,
  type ThemeChoice,
} from "./preferencesContext";

const STORAGE_KEY = "mixsmith.appearance";

interface Stored {
  theme: ThemeChoice;
  motion: MotionChoice;
}

function readStored(): Stored {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}") as Partial<Stored>;
    return {
      theme: value.theme === "light" || value.theme === "system" ? value.theme : "dark",
      motion: value.motion === "reduced" ? "reduced" : "system",
    };
  } catch {
    return { theme: "dark", motion: "system" };
  }
}

function subscribeMedia(query: string) {
  return (listener: () => void) => {
    const media = window.matchMedia(query);
    media.addEventListener("change", listener);
    return () => media.removeEventListener("change", listener);
  };
}

const LIGHT_QUERY = "(prefers-color-scheme: light)";
const REDUCED_QUERY = "(prefers-reduced-motion: reduce)";
const subscribeLight = subscribeMedia(LIGHT_QUERY);
const subscribeReduced = subscribeMedia(REDUCED_QUERY);

export function PreferencesProvider({ children }: { children: ReactNode }) {
  const [stored, setStored] = useState(readStored);
  const systemLight = useSyncExternalStore(
    subscribeLight,
    () => window.matchMedia(LIGHT_QUERY).matches,
  );
  const systemReduced = useSyncExternalStore(
    subscribeReduced,
    () => window.matchMedia(REDUCED_QUERY).matches,
  );

  const resolvedTheme = stored.theme === "system" ? (systemLight ? "light" : "dark") : stored.theme;
  const reducedMotion = systemReduced || stored.motion === "reduced";

  useEffect(() => {
    const root = document.documentElement;
    root.dataset.theme = resolvedTheme;
    root.dataset.motion = stored.motion === "reduced" ? "reduced" : "system";
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
    } catch {
      // Blocked storage only means the choice is not remembered.
    }
  }, [resolvedTheme, stored]);

  const value = useMemo<PreferencesValue>(
    () => ({
      theme: stored.theme,
      resolvedTheme,
      setTheme: (theme) => setStored((current) => ({ ...current, theme })),
      motion: stored.motion,
      setMotion: (motion) => setStored((current) => ({ ...current, motion })),
      reducedMotion,
    }),
    [stored, resolvedTheme, reducedMotion],
  );

  return (
    <PreferencesContext.Provider value={value}>
      <MotionConfig reducedMotion={stored.motion === "reduced" ? "always" : "user"}>
        {children}
      </MotionConfig>
    </PreferencesContext.Provider>
  );
}
