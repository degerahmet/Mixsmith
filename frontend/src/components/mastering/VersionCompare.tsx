import { AnimatePresence, motion } from "motion/react";

import { useEngineSnapshot, usePlaybackController } from "../../audio/playback";
import { Button } from "../ui/Button";
import { Switch } from "../ui/Controls";
import { Icon } from "../ui/Icon";
import { fade, spring } from "../../design/motion";
import { type Side, type VersionOption, analysisOf, loudnessMatch, versionLabel } from "./versions";

interface VersionCompareProps {
  a: VersionOption | undefined;
  b: VersionOption | undefined;
  /** Which side the shared engine is playing, if either. */
  active: Side | null;
  onListen: (side: Side) => void;
  matched: boolean;
  onMatchedChange: (matched: boolean) => void;
}

function measuredLine(option: VersionOption | undefined): string {
  if (!option) return "Pick a version below";
  if (!option.render) return "Live · not measured, effects heard only in renders";
  const analysis = option.render.analysis;
  if (!analysis) return "Not measured";
  const lufs = analysis.loudness.integrated_lufs;
  return `${lufs === null ? "n/a" : lufs.toFixed(1)} LUFS · ${analysis.levels.true_peak_dbtp.toFixed(1)} dBTP`;
}

function SideCard({
  side,
  option,
  active,
  onListen,
}: {
  side: Side;
  option: VersionOption | undefined;
  active: boolean;
  onListen: () => void;
}) {
  return (
    <button
      type="button"
      className="ms-ab-card"
      data-side={side}
      data-active={active || undefined}
      aria-pressed={active}
      disabled={!option}
      onClick={onListen}
    >
      {active && (
        <motion.span
          layoutId="ms-ab-active"
          className="ms-ab-glow"
          transition={spring.layout}
          aria-hidden="true"
        />
      )}
      <span className="ms-ab-letter" aria-hidden="true">
        {side}
      </span>
      <span className="ms-ab-text">
        <AnimatePresence mode="wait" initial={false}>
          <motion.span
            key={option?.key ?? "none"}
            className="ms-ab-name"
            variants={fade}
            initial="hidden"
            animate="visible"
            exit="exit"
          >
            <span className="visually-hidden">Listen to {side}: </span>
            {option ? versionLabel(option) : "Nothing picked"}
          </motion.span>
        </AnimatePresence>
        <span className="ms-ab-meta tech">{measuredLine(option)}</span>
      </span>
      {active && <Icon name="headphones" size={18} active className="ms-ab-now" />}
    </button>
  );
}

/**
 * The A/B switch. Both sides play through the shared engine; switching keeps the playhead,
 * so the comparison stays in sync.
 */
export function VersionCompare({
  a,
  b,
  active,
  onListen,
  matched,
  onMatchedChange,
}: VersionCompareProps) {
  const controller = usePlaybackController();
  const { playing } = useEngineSnapshot();
  const match = loudnessMatch(analysisOf(a), analysisOf(b));
  const liveSide = !a?.render ? "A" : !b?.render ? "B" : null;

  const matchLabel = !match
    ? "Loudness-matched comparison"
    : match.db < 0.05
      ? "Loudness-matched (already within 0.1 dB)"
      : `Loudness-matched (−${match.db.toFixed(1)} dB on ${match.side})`;

  return (
    <section className="ms-ab" aria-label="A/B comparison">
      <div className="ms-ab-cards">
        <SideCard side="A" option={a} active={active === "A"} onListen={() => onListen("A")} />
        <SideCard side="B" option={b} active={active === "B"} onListen={() => onListen("B")} />
      </div>
      <div className="ms-ab-actions">
        <Button
          variant="primary"
          icon={playing ? "pause" : "play"}
          disabled={!a && !b}
          onClick={() => {
            if (playing) controller.engine.pause();
            else {
              if (active === null) onListen(a ? "A" : "B");
              void controller.engine.play();
            }
          }}
        >
          {playing ? "Pause" : "Play"}
        </Button>
        <Button
          icon="repeat"
          disabled={!a || !b}
          onClick={() => onListen(active === "A" ? "B" : "A")}
        >
          Switch to {active === "A" ? "B" : "A"}
        </Button>
      </div>
      <div className="ms-ab-match">
        <Switch
          checked={matched && match !== null}
          onCheckedChange={onMatchedChange}
          disabled={match === null}
          label={matchLabel}
          description={
            match
              ? "Lowers the louder version by the difference in measured integrated loudness, so you judge tone and dynamics, not level. Only this comparison is affected, never the mix or an export."
              : liveSide
                ? `Needs a measurement of both versions. ${liveSide} is the live mix, which is not measured: render a preview of the mix and compare that instead.`
                : "Needs a measured integrated loudness for both versions."
          }
        />
      </div>
    </section>
  );
}
