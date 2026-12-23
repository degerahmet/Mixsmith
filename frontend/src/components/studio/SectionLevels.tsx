/**
 * How loud a track is in each section of the song, on top of its fader. Heard in live
 * playback and in renders.
 */
import { useState } from "react";

import type { NamedSection, Track, TrackUpdate } from "../../api/types";
import { formatDb, formatTime } from "../../audio/format";
import { Button } from "../ui/Button";
import { Slider } from "../ui/Controls";
import { DEFAULT_FADE_SECONDS, matches, sectionLevel, withSectionLevel } from "./sectionLevels";

const formatLevel = (db: number) => (db === 0 ? "Same" : formatDb(db));

export function SectionLevels({
  track,
  sections,
  finding,
  onFindSections,
  onPreview,
  onCommit,
}: {
  track: Track;
  sections: NamedSection[];
  finding: boolean;
  onFindSections: () => void;
  onPreview: (changes: TrackUpdate) => void;
  onCommit: (changes: TrackUpdate) => void;
}) {
  const [open, setOpen] = useState(track.automation.length > 0);
  // Changes that no section covers exactly: set by time, or left over from moved sections.
  const others = track.automation.filter(
    (change) => !sections.some((section) => matches(change, section)),
  );
  const withLevel = (section: NamedSection, gain_db: number) => ({
    automation: withSectionLevel(track.automation, {
      start_seconds: section.start_seconds,
      end_seconds: section.end_seconds,
      gain_db,
      fade_seconds: DEFAULT_FADE_SECONDS,
    }),
  });
  return (
    <section className="routing" aria-label={`${track.name} level by section`}>
      {sections.length === 0 ? (
        <div className="routing-empty">
          <p className="muted small">Find the song&apos;s sections to set a level for each.</p>
          <Button
            variant="soft"
            size="sm"
            icon="activity"
            loading={finding}
            onClick={onFindSections}
          >
            Find sections
          </Button>
        </div>
      ) : (
        <details
          className="section-levels"
          open={open}
          onToggle={(event) => setOpen(event.currentTarget.open)}
        >
          <summary>Level by section</summary>
          {sections.map((section) => (
            <Slider
              key={`${section.name}:${section.start_seconds}`}
              label={`Level in ${section.name}`}
              showLabel
              value={sectionLevel(track.automation, section)}
              min={-24}
              max={12}
              step={0.5}
              defaultValue={0}
              origin={0}
              format={formatLevel}
              onPreview={(gain_db) => onPreview(withLevel(section, gain_db))}
              onCommit={(gain_db) => onCommit(withLevel(section, gain_db))}
            />
          ))}
        </details>
      )}
      {others.map((change) => (
        <div className="row row-between" key={change.start_seconds}>
          <span className="small">
            {formatTime(change.start_seconds)} to {formatTime(change.end_seconds)}:{" "}
            <span className="tech">{formatDb(change.gain_db)}</span>
          </span>
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              onCommit({ automation: track.automation.filter((item) => item !== change) })
            }
          >
            Clear
          </Button>
        </div>
      ))}
    </section>
  );
}
