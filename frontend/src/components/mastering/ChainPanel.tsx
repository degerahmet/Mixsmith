import type { MasteringConfig, MasteringEdit, StageName } from "../../api/masteringTypes";
import type { Effect } from "../../api/types";
import { EmptyState } from "../Status";
import { EffectCard } from "../studio/EffectChain";
import { DEFAULTS, EFFECT_ORDER, type EffectType, META, TRACK_ONLY } from "../studio/effects/specs";
import { Button } from "../ui/Button";
import { Menu, MenuItem, MenuLabel } from "../ui/Menu";
import { changedFields } from "./compare";

const STAGE_LABELS: Record<StageName, string> = {
  input_gain: "Input gain",
  corrective_eq: "Corrective EQ",
  dynamics: "Dynamics",
  tonal_enhancement: "Tone",
  stereo: "Stereo",
  final_eq: "Final EQ",
  limiting: "Final limiter",
};

/** Where an effect added by hand belongs. */
const STAGE_OF: Record<EffectType, StageName> = {
  gain: "input_gain",
  highpass: "corrective_eq",
  lowpass: "corrective_eq",
  eq: "corrective_eq",
  compressor: "dynamics",
  limiter: "limiting",
  saturation: "tonal_enhancement",
  reverb: "tonal_enhancement",
  stereo_width: "stereo",
  pan: "stereo",
  deesser: "dynamics",
  gate: "dynamics",
  multiband: "dynamics",
  sidechain: "dynamics",
  delay: "tonal_enhancement",
  chorus: "tonal_enhancement",
};

const HAND_ADDED = "Added by hand.";

/** The master's effect chain. Each change is saved, and rendered masters turn outdated. */
export function ChainPanel({
  config,
  canUndo,
  busy,
  onEdit,
}: {
  config: MasteringConfig;
  canUndo: boolean;
  busy: boolean;
  onEdit: (edit: MasteringEdit) => void;
}) {
  const { chain } = config;
  const hasLimiter = chain.at(-1)?.stage === "limiting";
  const movable = hasLimiter ? chain.length - 1 : chain.length;

  function move(index: number, by: -1 | 1) {
    const order = chain.map((stage) => stage.id);
    [order[index], order[index + by]] = [order[index + by]!, order[index]!];
    onEdit({ kind: "order", order });
  }

  return (
    <div className="mw-chain">
      <div className="mw-row">
        <Menu
          align="start"
          trigger={
            <Button size="sm" icon="plus">
              Add effect
            </Button>
          }
        >
          <MenuLabel>Add before the final limiter</MenuLabel>
          {EFFECT_ORDER.filter(
            (type) => !TRACK_ONLY.includes(type) && (type !== "limiter" || !hasLimiter),
          ).map((type) => (
            <MenuItem
              key={type}
              icon={META[type].icon}
              onSelect={() =>
                onEdit({ kind: "add", effect: { ...DEFAULTS[type] }, stage: STAGE_OF[type] })
              }
            >
              {META[type].name}
            </MenuItem>
          ))}
        </Menu>
        <Button
          size="sm"
          variant="ghost"
          icon="undo"
          disabled={!canUndo || busy}
          onClick={() => onEdit({ kind: "undo" })}
        >
          Undo change
        </Button>
      </div>
      {chain.length === 0 ? (
        <EmptyState title="No effects in this chain" icon="sliders" />
      ) : (
        <ol className="fx-list">
          {chain.map((stage, index) => (
            <li key={stage.id} className="fx-list-item">
              <EffectCard
                effect={stage.effect}
                position={index + 1}
                count={chain.length}
                disabled={false}
                canMoveUp={index > 0 && index < movable}
                canMoveDown={index < movable - 1}
                note={
                  <>
                    <strong>{STAGE_LABELS[stage.stage]}.</strong> {stage.reason}
                  </>
                }
                onReset={
                  stage.reason === HAND_ADDED
                    ? undefined
                    : () => onEdit({ kind: "reset", id: stage.id })
                }
                onCommit={(effect: Effect) => {
                  const changes = changedFields(stage.effect, effect);
                  if (Object.keys(changes).length > 0) {
                    onEdit({ kind: "update", id: stage.id, changes });
                  }
                }}
                onRemove={() => onEdit({ kind: "remove", id: stage.id })}
                onMove={(by) => move(index, by)}
              />
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
