import { errorMessage } from "../../api/client";
import { formatDb } from "../../audio/format";
import type { MasterBus } from "../../api/types";
import { useUpdateMaster } from "../../hooks/useStudio";
import { EffectChain } from "../studio/EffectChain";
import { Slider } from "../ui/Controls";

/** Master gain and the master effect chain, saved to the session's master bus. */
export function MasterBusPanel({
  projectId,
  sessionId,
  master,
}: {
  projectId: string;
  sessionId: number;
  master: MasterBus;
}) {
  const update = useUpdateMaster(projectId, sessionId);

  return (
    <div className="ms-bus">
      <div className="ms-bus-gain">
        <Slider
          label="Master gain"
          showLabel
          value={master.gain_db}
          min={-24}
          max={12}
          step={0.1}
          origin={0}
          defaultValue={0}
          format={(value) => formatDb(value)}
          onPreview={(gain_db) => update.preview({ gain_db })}
          onCommit={(gain_db) => update.commit({ gain_db, effects: master.effects })}
        />
        <p className="panel-hint">
          The live mix follows master gain. Master effects are heard in renders: render a preview to
          hear and measure them.
        </p>
      </div>
      {update.error && (
        <p className="ms-error small" role="alert">
          Could not save the master bus: {errorMessage(update.error)}
        </p>
      )}
      <EffectChain
        title="Master effects"
        effects={master.effects}
        onChange={(effects) => update.commit({ gain_db: master.gain_db, effects })}
      />
    </div>
  );
}
