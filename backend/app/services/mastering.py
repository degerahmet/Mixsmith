"""Mastering metrics: how a measured mix compares with the project's delivery targets."""

from pydantic import BaseModel

from app.audio.analysis import AnalysisReport
from app.schemas.project import ProjectSettings

# Within this many LU of the target counts as on target.
LOUDNESS_TOLERANCE_LU = 1.0


class MasteringMetrics(BaseModel):
    integrated_lufs: float | None
    target_lufs: float
    # Target minus measured: positive means the master should get louder.
    loudness_delta_lu: float | None
    loudness_on_target: bool | None
    true_peak_dbtp: float
    true_peak_ceiling_db: float
    # Ceiling minus true peak: negative means the ceiling is exceeded.
    true_peak_headroom_db: float
    true_peak_ok: bool
    loudness_range_lu: float | None
    plr_db: float | None
    psr_db: float | None
    crest_factor_db: float
    sample_peak_dbfs: float
    clipped_samples: int
    intersample_overs: int
    stereo_correlation: float
    duration_seconds: float
    # Short, plain-language observations. Suggestions only; nothing is changed.
    notes: list[str]


def mastering_metrics(report: AnalysisReport, settings: ProjectSettings) -> MasteringMetrics:
    lufs = report.loudness.integrated_lufs
    true_peak = report.levels.true_peak_dbtp
    delta = None if lufs is None else round(settings.target_lufs - lufs, 2)
    headroom = round(settings.true_peak_ceiling_db - true_peak, 2)
    notes: list[str] = []
    if delta is None:
        notes.append("Integrated loudness could not be measured: the audio is too short or quiet.")
    elif delta > LOUDNESS_TOLERANCE_LU:
        notes.append(
            f"{delta:.1f} LU below the {settings.target_lufs:g} LUFS target. Raise the limiter's "
            "input gain (or the master gain before the limiter)."
        )
    elif delta < -LOUDNESS_TOLERANCE_LU:
        notes.append(
            f"{-delta:.1f} LU above the {settings.target_lufs:g} LUFS target. Streaming services "
            "will turn it down; lower the limiter's input gain to keep more dynamics."
        )
    if headroom < 0:
        notes.append(
            f"True peak {true_peak:.2f} dBTP exceeds the {settings.true_peak_ceiling_db:g} dBTP "
            "ceiling. End the master chain with a true-peak limiter at the ceiling."
        )
    if report.clipping.has_clipping:
        notes.append(f"{report.clipping.clipped_samples} clipped samples were found.")
    if report.levels.psr_db is not None and report.levels.psr_db < 6:
        notes.append(
            f"PSR is {report.levels.psr_db:.1f} dB: the loudest passages are heavily limited."
        )
    if report.stereo.correlation < 0:
        notes.append("Left and right are negatively correlated: check for phase problems.")
    return MasteringMetrics(
        integrated_lufs=lufs,
        target_lufs=settings.target_lufs,
        loudness_delta_lu=delta,
        loudness_on_target=None if delta is None else abs(delta) <= LOUDNESS_TOLERANCE_LU,
        true_peak_dbtp=true_peak,
        true_peak_ceiling_db=settings.true_peak_ceiling_db,
        true_peak_headroom_db=headroom,
        true_peak_ok=headroom >= 0,
        loudness_range_lu=report.loudness.loudness_range_lu,
        plr_db=report.levels.plr_db,
        psr_db=report.levels.psr_db,
        crest_factor_db=report.levels.crest_factor_db,
        sample_peak_dbfs=report.levels.sample_peak_dbfs,
        clipped_samples=report.clipping.clipped_samples,
        intersample_overs=report.clipping.intersample_overs,
        stereo_correlation=report.stereo.correlation,
        duration_seconds=report.duration_seconds,
        notes=notes,
    )
