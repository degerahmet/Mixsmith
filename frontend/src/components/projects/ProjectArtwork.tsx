import type { CSSProperties } from "react";

import { TRACK_COLORS, type TrackColor } from "../../design/trackColors";
import { useCustomArtwork } from "./artwork";

function hash(text: string, seed: number): number {
  let value = seed;
  for (let i = 0; i < text.length; i++) value = (value * 33 + text.charCodeAt(i)) >>> 0;
  return value;
}

/** Two accent colors and a bar pattern, derived only from the project id (stable, local). */
function artworkFor(id: string): { a: TrackColor; b: TrackColor; bars: number[] } {
  const a = TRACK_COLORS[hash(id, 7) % TRACK_COLORS.length]!;
  let b = TRACK_COLORS[hash(id, 131) % TRACK_COLORS.length]!;
  if (b === a) b = TRACK_COLORS[(TRACK_COLORS.indexOf(a) + 3) % TRACK_COLORS.length]!;
  const bars = Array.from(
    { length: 24 },
    (_, i) => 0.18 + ((hash(id, 1000 + i) % 100) / 100) * 0.82,
  );
  return { a, b, bars };
}

/**
 * Generated cover art for a project: a soft two-color gradient with a decorative bar
 * pattern. Purely decorative; it does not show the project's real audio. A cover image
 * chosen on this device (see artwork.ts) replaces it.
 */
export function ProjectArtwork({ id, size = "card" }: { id: string; size?: "card" | "thumb" }) {
  const { a, b, bars } = artworkFor(id);
  const custom = useCustomArtwork(id);
  const style = {
    "--art-a": `var(--track-${a})`,
    "--art-b": `var(--track-${b})`,
  } as CSSProperties;
  return (
    <div className={`artwork artwork-${size}`} style={style} aria-hidden="true">
      <span className="artwork-blob artwork-blob-a" />
      <span className="artwork-blob artwork-blob-b" />
      <svg className="artwork-bars" viewBox="0 0 96 40" preserveAspectRatio="none">
        {bars.map((height, index) => (
          <rect
            key={index}
            x={index * 4 + 1}
            y={20 - height * 18}
            width={2.2}
            height={height * 36}
            rx={1.1}
          />
        ))}
      </svg>
      {custom && <img className="artwork-image" src={custom} alt="" draggable={false} />}
    </div>
  );
}
