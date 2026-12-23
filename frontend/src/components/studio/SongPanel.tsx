/**
 * Tempo, key, and sections of the song. They are estimates, so the panel says so and shows
 * the other likely readings. Sections can be renamed, moved, split, and joined; that marks
 * places in time and never changes the sound.
 */
import type { NamedSection, SongStructure } from "../../api/types";
import { errorMessage } from "../../api/client";
import { formatTime } from "../../audio/format";
import { usePlaybackController } from "../../audio/playback";
import { useAnalyzeStructure, useSaveSections, useStructure } from "../../hooks/useStudio";
import { EmptyState, ErrorMessage, Loading } from "../Status";
import { Button, IconButton } from "../ui/Button";
import { useToast } from "../ui/useToast";
import { canSplitAt, joinToPrevious, moveStart, renameSection, splitAt } from "./songSections";

const orList = (items: (string | number)[]) => items.join(" or ");
const formatBpm = (bpm: number) => String(Math.round(bpm * 10) / 10);

function Estimates({ estimate }: { estimate: SongStructure }) {
  const { tempo, key } = estimate;
  return (
    <dl className="song-facts">
      <div>
        <dt>Tempo</dt>
        <dd className="tech">{tempo ? `${formatBpm(tempo.bpm)} BPM` : "No steady beat found"}</dd>
        {tempo && tempo.alternatives.length > 0 && (
          <dd className="panel-hint">Could be {orList(tempo.alternatives.map(formatBpm))}</dd>
        )}
      </div>
      <div>
        <dt>Key</dt>
        <dd className="tech">{key ? key.name : "No clear key found"}</dd>
        {key && key.alternatives.length > 0 && (
          <dd className="panel-hint">Could be {orList(key.alternatives)}</dd>
        )}
      </div>
    </dl>
  );
}

function SectionRow({
  section,
  index,
  onSeek,
  onRename,
  onMove,
  onJoin,
}: {
  section: NamedSection;
  index: number;
  onSeek: () => void;
  onRename: (name: string) => void;
  onMove: (seconds: number) => void;
  onJoin: () => void;
}) {
  return (
    <li className="song-section" data-tone={index % 4}>
      <IconButton
        icon="play"
        size="sm"
        variant="ghost"
        label={`Go to ${section.name}`}
        onClick={onSeek}
      />
      <input
        key={`name ${section.name}`}
        defaultValue={section.name}
        maxLength={60}
        aria-label={`Name of section ${index + 1}`}
        onBlur={(event) => {
          const name = event.target.value.trim();
          if (name && name !== section.name) onRename(name);
          else event.target.value = section.name;
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
        }}
      />
      <input
        key={`start ${section.start_seconds}`}
        className="tech"
        type="number"
        min={0}
        step={0.1}
        defaultValue={section.start_seconds}
        aria-label={`Start of ${section.name} in seconds`}
        onBlur={(event) => {
          const seconds = event.target.valueAsNumber;
          if (Number.isFinite(seconds) && seconds !== section.start_seconds) onMove(seconds);
          else event.target.value = String(section.start_seconds);
        }}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
        }}
      />
      <span className="panel-hint tech">
        {formatTime(section.end_seconds - section.start_seconds)}
      </span>
      {index > 0 && (
        <IconButton
          icon="x"
          size="sm"
          variant="ghost"
          label={`Join ${section.name} to the section before`}
          onClick={onJoin}
        />
      )}
    </li>
  );
}

export function SongPanel({
  projectId,
  sessionId,
  hasTracks,
}: {
  projectId: string;
  sessionId: number;
  hasTracks: boolean;
}) {
  const structure = useStructure(projectId, sessionId);
  const analyze = useAnalyzeStructure(projectId, sessionId);
  const save = useSaveSections(projectId, sessionId);
  const { engine } = usePlaybackController();
  const toast = useToast();

  if (structure.isPending) return <Loading label="Loading the song" />;
  if (structure.error) {
    return <ErrorMessage message={errorMessage(structure.error)} onRetry={structure.refetch} />;
  }
  const { estimate, sections, edited } = structure.data;
  const error = analyze.error ?? save.error;
  const edit = (next: NamedSection[]) => {
    if (next !== sections) save.mutate(next);
  };

  return (
    <div className="song">
      <div className="row row-between analysis-subhead">
        <span className="panel-hint">Estimated from the original files. Your ears decide.</span>
        {!estimate && (
          <Button
            size="sm"
            icon="activity"
            loading={analyze.isPending}
            disabled={!hasTracks}
            onClick={() => analyze.mutate()}
          >
            {analyze.isPending ? "Analyzing..." : "Find tempo, key, and sections"}
          </Button>
        )}
      </div>
      {error && (
        <p className="form-error" role="alert">
          {errorMessage(error)}
        </p>
      )}
      {estimate && <Estimates estimate={estimate} />}
      {sections.length > 0 ? (
        <>
          <ol className="song-sections" aria-label="Song sections">
            {sections.map((section, index) => (
              <SectionRow
                key={index}
                section={section}
                index={index}
                onSeek={() => engine.seek(section.start_seconds)}
                onRename={(name) => edit(renameSection(sections, index, name))}
                onMove={(seconds) => edit(moveStart(sections, index, seconds))}
                onJoin={() => edit(joinToPrevious(sections, index))}
              />
            ))}
          </ol>
          <div className="row">
            <Button
              size="sm"
              icon="plus"
              onClick={() => {
                // The position is read on click: it changes every frame while playing.
                if (canSplitAt(sections, engine.position)) edit(splitAt(sections, engine.position));
                else toast({ title: "Move the playhead inside a section to split it there" });
              }}
            >
              Split at playhead
            </Button>
            {edited && (
              <Button size="sm" variant="ghost" onClick={() => save.mutate([])}>
                Discard my section edits
              </Button>
            )}
          </div>
        </>
      ) : estimate ? (
        <p className="muted">The audio is too short or too quiet to find sections.</p>
      ) : (
        <EmptyState title="Not analyzed yet" icon="music">
          <p className="muted">
            {hasTracks
              ? "Find the beat, the key, and where the song changes."
              : "Import audio first."}
          </p>
        </EmptyState>
      )}
    </div>
  );
}
