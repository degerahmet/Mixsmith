/**
 * Where a track goes: straight to the master or through a bus, and how much of it is sent to
 * other buses. Live playback follows a bus's fader and mute; its effects and all sends are
 * heard in renders.
 */
import { useState } from "react";

import type { Bus, BusUpdate, Send, Track, TrackUpdate } from "../../api/types";
import { formatDb } from "../../audio/format";
import { InputField, SelectField } from "../FormField";
import { Button } from "../ui/Button";
import { Slider } from "../ui/Controls";

/** The slider's lowest value means there is no send. */
const SEND_OFF = -60;
const formatSend = (db: number) => (db <= SEND_OFF ? "Off" : formatDb(db, "dB"));

function withSend(sends: Send[], bus: string, level_db: number): Send[] {
  const others = sends.filter((send) => send.bus !== bus);
  return level_db <= SEND_OFF ? others : [...others, { bus, level_db }];
}

export function TrackRouting({
  track,
  buses,
  onPreview,
  onCommit,
  onAddBus,
}: {
  track: Track;
  buses: Bus[];
  onPreview: (changes: TrackUpdate) => void;
  onCommit: (changes: TrackUpdate) => void;
  onAddBus: () => void;
}) {
  return (
    <section className="routing" aria-label={`${track.name} routing`}>
      {buses.length === 0 ? (
        <div className="routing-empty">
          <p className="muted small">Add a bus to group tracks or share an effect.</p>
          <Button variant="soft" size="sm" icon="plus" onClick={onAddBus}>
            Add bus
          </Button>
        </div>
      ) : (
        <>
          <SelectField
            label="Output"
            value={track.output_bus ?? ""}
            options={[
              { value: "", label: "Master" },
              ...buses.map((bus) => ({ value: bus.id, label: bus.name })),
            ]}
            onChange={(event) => {
              const output_bus = event.target.value || null;
              // A track feeds a bus once, so a send to its new output goes away.
              const sends = track.sends.filter((send) => send.bus !== output_bus);
              onCommit({ output_bus, sends });
            }}
          />
          {buses
            .filter((bus) => bus.id !== track.output_bus)
            .map((bus) => (
              <Slider
                key={bus.id}
                label={`Send to ${bus.name}`}
                showLabel
                value={track.sends.find((send) => send.bus === bus.id)?.level_db ?? SEND_OFF}
                min={SEND_OFF}
                max={12}
                step={0.5}
                defaultValue={SEND_OFF}
                format={formatSend}
                onPreview={(level) => onPreview({ sends: withSend(track.sends, bus.id, level) })}
                onCommit={(level) => onCommit({ sends: withSend(track.sends, bus.id, level) })}
              />
            ))}
        </>
      )}
    </section>
  );
}

export function BusSettings({
  bus,
  onCommit,
  onRemove,
}: {
  bus: Bus;
  onCommit: (changes: BusUpdate) => void;
  onRemove: () => void;
}) {
  const [name, setName] = useState(bus.name);
  function save() {
    const next = name.trim();
    if (!next) setName(bus.name);
    else if (next !== bus.name) onCommit({ name: next });
  }
  return (
    <section className="routing" aria-label={`${bus.name} bus settings`}>
      <InputField
        label="Bus name"
        value={name}
        maxLength={100}
        onChange={(event) => setName(event.target.value)}
        onBlur={save}
        onKeyDown={(event) => {
          if (event.key === "Enter") event.currentTarget.blur();
        }}
      />
      <Button variant="ghost" size="sm" icon="trash" onClick={onRemove}>
        Remove bus
      </Button>
    </section>
  );
}
