import { useState } from "react";

/** Copies text to the clipboard, for example a folder path to paste into Finder or a DAW. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="btn btn-small"
      aria-label={label}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          setCopied(true);
          setTimeout(() => setCopied(false), 1500);
        } catch {
          // Clipboard access can be refused; the path stays visible to copy by hand.
        }
      }}
    >
      {copied ? "Copied" : "Copy path"}
    </button>
  );
}
