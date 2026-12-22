import { usePreferences } from "../../design/preferencesContext";
import { IconButton } from "./Button";

/** Switches between the dark and light themes. Settings also offers "Match system". */
export function ThemeToggle() {
  const { resolvedTheme, setTheme } = usePreferences();
  const next = resolvedTheme === "dark" ? "light" : "dark";
  return (
    <IconButton
      icon={resolvedTheme === "dark" ? "moon" : "sun"}
      label={`Switch to ${next} theme`}
      onClick={() => setTheme(next)}
    />
  );
}
