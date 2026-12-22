"""Before/after evaluation of a mix or master, for people who want to judge it by ear.

    python -m app.evaluation --out evaluation            # the generated demo song
    python -m app.evaluation --before a.wav --after b.wav --out evaluation

It writes a report with measurements of both versions, loudness-matched copies named X and
Y in random order, and a listening sheet to fill in. Numbers show what changed. Whether it
is better is decided by listening, so the report never says so.
"""

import argparse
import math
import re
import secrets
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.audio import analysis, dsp, io, mixer
from app.audio.effects import (
    CompressorEffect,
    Effect,
    EQBand,
    HighPassEffect,
    LimiterEffect,
    ParametricEQEffect,
    ReverbEffect,
)
from app.audio.types import AudioBuffer, AudioError
from app.demo_song import RATE, STEMS

METRICS = (
    ("integrated_lufs", "Integrated loudness", "LUFS"),
    ("true_peak_dbtp", "True peak", "dBTP"),
    ("loudness_range_lu", "Loudness range", "LU"),
    ("crest_factor_db", "Crest factor", "dB"),
    ("plr_db", "Peak to loudness", "dB"),
    ("spectral_centroid_hz", "Spectral centroid", "Hz"),
    ("spectral_tilt_db_per_octave", "Spectral tilt", "dB/oct"),
    ("stereo_correlation", "Stereo correlation", ""),
    ("side_to_mid_db", "Side to mid", "dB"),
)

# A difference between two absolute levels is relative.
_DELTA = {"LUFS": "LU", "dBTP": "dB"}

# A plain, documented mix of the demo song. It exists to exercise the engine and to give
# listeners something to compare, not as a preset.
DEMO_MIX: dict[str, tuple[float, float, list[Effect]]] = {
    "Drums": (-1.0, 0.0, [CompressorEffect(threshold_db=-14, ratio=2.5, attack_ms=20)]),
    "Bass": (
        -2.0,
        0.0,
        [
            HighPassEffect(frequency_hz=35),
            CompressorEffect(threshold_db=-20, ratio=3, attack_ms=15),
        ],
    ),
    "Keys": (
        -3.0,
        0.0,
        [
            HighPassEffect(frequency_hz=140),
            ParametricEQEffect(bands=[EQBand(frequency_hz=1100, gain_db=-2.5, q=1.0)]),
        ],
    ),
    "Lead vocal synth": (
        2.0,
        0.0,
        [
            HighPassEffect(frequency_hz=110),
            CompressorEffect(threshold_db=-22, ratio=3),
            ReverbEffect(room_size=0.35, wet_level=0.12, dry_level=0.9),
        ],
    ),
}
DEMO_MASTER = mixer.MasterBus(
    effects=[
        CompressorEffect(threshold_db=-14, ratio=1.6, attack_ms=30, release_ms=200),
        LimiterEffect(ceiling_db=-1.0),
    ]
)


@dataclass(frozen=True)
class Independent:
    """Measurements by FFmpeg's ebur128 filter, which shares no code with Mixsmith."""

    integrated_lufs: float
    true_peak_dbtp: float


def measure_with_ffmpeg(path: Path) -> Independent | None:
    """A second opinion on loudness and true peak. None when FFmpeg is not installed."""
    ffmpeg = io.ffmpeg_path()
    if ffmpeg is None:
        return None
    command = [ffmpeg, "-nostdin", "-hide_banner", "-i", str(path)]
    command += ["-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"]
    result = subprocess.run(command, capture_output=True, text=True, timeout=600, check=False)
    summary = result.stderr.rpartition("Summary:")[2]
    loudness = re.search(r"I:\s+(-?[\d.]+) LUFS", summary)
    peak = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summary)
    if result.returncode != 0 or loudness is None or peak is None:
        raise AudioError("FFmpeg could not measure the file")
    return Independent(float(loudness.group(1)), float(peak.group(1)))


def render_demo(folder: Path) -> tuple[Path, Path]:
    """The demo song with all faders at zero, and with the demo mix."""
    plain, mixed = [], []
    for name, _, synthesize in STEMS:
        path = folder / f"{name}.wav"
        io.write(path, synthesize(), RATE, bit_depth=32)
        gain, pan, effects = DEMO_MIX[name]
        plain.append(mixer.MixTrack(path=path, name=name))
        mixed.append(mixer.MixTrack(path=path, name=name, gain_db=gain, pan=pan, effects=effects))
    options = mixer.RenderOptions(sample_rate=RATE, tail_seconds=1.0)
    before, after = folder / "before.wav", folder / "after.wav"
    io.write(before, mixer.render(plain, mixer.MasterBus(), options), RATE, bit_depth=32)
    io.write(after, mixer.render(mixed, DEMO_MASTER, options), RATE, bit_depth=32)
    return before, after


def _matched(
    before: AudioBuffer, after: AudioBuffer, loud_before: float, loud_after: float
) -> tuple[AudioBuffer, AudioBuffer]:
    """Turn the louder one down, never the quieter one up, so nothing can clip."""
    target = min(loud_before, loud_after)
    return (
        dsp.apply_gain(before, target - loud_before),
        dsp.apply_gain(after, target - loud_after),
    )


def _named(note: str) -> str:
    """Comparison notes say A and B. Here those are before and after."""
    note = re.sub(r"\bA\b", "the version before", note)
    return re.sub(r"\bB\b", "the version after", note)


def _shown(value: float | None, unit: str) -> str:
    return "not measurable" if value is None else f"{value:.2f} {unit}".strip()


LISTENING_SHEET = """# Listening sheet

Two versions, `X.wav` and `Y.wav`, matched in loudness. Which one is "before" is written in
`key.txt`. Fill in this sheet before you open it.

- Listener and date:
- Speakers or headphones:
- Room or place:

Listen at one comfortable level and do not change it. Go back and forth as often as you like.

| Question | X | Y | No difference | What did you hear? |
| --- | --- | --- | --- | --- |
| Lead is easier to follow | | | | |
| Low end is clear, not boomy | | | | |
| Drums have the punch the song needs | | | | |
| Nothing is harsh or tiring | | | | |
| Space and width suit the song | | | | |
| No clicks, pumping, or distortion | | | | |
| Which one would you release? | | | | |

One loud moment to check, and one quiet one (time and what you heard):

After opening `key.txt`: keep the change, change it further, or go back?
"""


def evaluate(before: Path, after: Path, out: Path, *, swap: bool | None = None) -> Path:
    """Write the report, the matched copies, and the listening sheet. Returns the report."""
    audio_before, rate_before = io.load(before)
    audio_after, rate_after = io.load(after)
    if rate_before != rate_after:
        audio_after = dsp.resample(audio_after, rate_after, rate_before)
    report_before = analysis.analyze(audio_before, rate_before)
    report_after = analysis.analyze(audio_after, rate_before)
    comparison = analysis.compare(report_before, report_after)

    lines = [
        "# Before and after",
        "",
        "Measured by Mixsmith from the two files. Numbers describe a change; they do not say",
        "which version sounds better. Use the listening sheet for that.",
        "",
        "| Measurement | Before | After | Change |",
        "| --- | --- | --- | --- |",
    ]
    for key, label, unit in METRICS:
        metric = comparison.metrics[key]
        change = "" if metric.delta is None else f"{metric.delta:+.2f} {_DELTA.get(unit, unit)}"
        lines.append(
            f"| {label} | {_shown(metric.a, unit)} | {_shown(metric.b, unit)} | {change.strip()} |"
        )
    lines += ["", *[f"- {_named(note)}" for note in comparison.notes]]

    checks = [measure_with_ffmpeg(path) for path in (before, after)]
    lines += ["", "## Independent check", ""]
    if checks[0] is None or checks[1] is None:
        lines.append("Not done: FFmpeg is not installed.")
    else:
        lines += [
            "Loudness and true peak of the same files, measured by FFmpeg (`ebur128`):",
            "",
            "| File | Loudness | Difference | True peak | Difference |",
            "| --- | --- | --- | --- | --- |",
        ]
        for label, check, own in (
            ("Before", checks[0], report_before),
            ("After", checks[1], report_after),
        ):
            lufs = own.loudness.integrated_lufs
            loud = "" if lufs is None else f"{lufs - check.integrated_lufs:+.2f} LU"
            peak = own.levels.true_peak_dbtp - check.true_peak_dbtp
            if not math.isfinite(peak):
                peak = 0.0
            lines.append(
                f"| {label} | {check.integrated_lufs:.1f} LUFS | {loud} "
                f"| {check.true_peak_dbtp:.1f} dBTP | {peak:+.2f} dB |"
            )

    out.mkdir(parents=True, exist_ok=True)
    loud_before = report_before.loudness.integrated_lufs
    loud_after = report_after.loudness.integrated_lufs
    if loud_before is None or loud_after is None:
        lines += ["", "No listening files: one version is too short or too quiet to match."]
    else:
        pair = _matched(audio_before, audio_after, loud_before, loud_after)
        swapped = bool(secrets.randbits(1)) if swap is None else swap
        names = ("Y", "X") if swapped else ("X", "Y")
        for name, audio in zip(names, pair, strict=True):
            io.write(out / f"{name}.wav", audio, rate_before, bit_depth=24)
        key = f"{names[0]} is before\n{names[1]} is after\n"
        (out / "key.txt").write_text(key, encoding="utf-8")
        (out / "listening-sheet.md").write_text(LISTENING_SHEET, encoding="utf-8")
    report = out / "report.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare two versions of a song.")
    parser.add_argument("--before", type=Path, help="Audio file of the first version")
    parser.add_argument("--after", type=Path, help="Audio file of the second version")
    parser.add_argument("--out", type=Path, required=True, help="Folder for the results")
    options = parser.parse_args()
    if (options.before is None) != (options.after is None):
        parser.error("Give both --before and --after, or neither for the demo song")
    try:
        if options.before is not None:
            report = evaluate(options.before, options.after, options.out)
        else:
            with tempfile.TemporaryDirectory() as folder:
                report = evaluate(*render_demo(Path(folder)), options.out)
    except AudioError as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Wrote {report}")


if __name__ == "__main__":
    main()
