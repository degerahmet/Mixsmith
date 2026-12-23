import { useEffect, useState } from "react";

import { Icon } from "./ui/Icon";

/** Copies text to the clipboard, for example a folder path to paste into Finder or a DAW. */
export function CopyButton({
  text,
  label,
  caption = "Copy path",
}: {
  text: string;
  label: string;
  caption?: string;
}) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1500);
    return () => window.clearTimeout(timer);
  }, [copied]);

  return (
    <button
      type="button"
      className="btn btn-secondary btn-sm"
      aria-label={label}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
        } catch {
          // Clipboard access can be refused; the path stays visible to copy by hand.
        }
      }}
    >
      <Icon
        name={copied ? "check" : "copy"}
        size={15}
        className={copied ? "copy-done" : undefined}
      />
      <span aria-live="polite">{copied ? "Copied" : caption}</span>
    </button>
  );
}
