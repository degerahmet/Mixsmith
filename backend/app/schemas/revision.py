"""Version history, comparison, and preview cleanup."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RevisionKind = Literal["baseline", "import", "edit", "restore"]
RevisionAuthor = Literal["user", "agent"]
Decision = Literal["accepted", "rejected"]
PreviewState = Literal["none", "rendering", "ready", "missing", "failed"]


class RevisionMetrics(BaseModel):
    render_id: str
    integrated_lufs: float | None
    loudness_range_lu: float | None
    true_peak_dbtp: float | None
    sample_peak_dbfs: float | None
    crest_factor_db: float | None
    plr_db: float | None
    clipped_samples: int | None
    stereo_correlation: float | None
    duration_seconds: float | None


class RevisionPreview(BaseModel):
    """The render that stands for this version in A/B playback."""

    # "missing": it was rendered, but the file is gone. Ask for it again.
    state: PreviewState
    render_id: str | None = None
    duration_seconds: float | None = None
    error: str | None = None


class RevisionRead(BaseModel):
    id: str
    session_id: int
    number: int
    parent_id: str | None
    parent_number: int | None
    kind: RevisionKind
    author: RevisionAuthor
    label: str | None
    summary: str
    changes: list[str]
    explanation: str | None
    metrics: RevisionMetrics | None
    decision: Decision | None
    execution_id: str | None
    is_current: bool
    # False when another branch continued from an earlier version.
    on_current_branch: bool
    track_count: int
    preview: RevisionPreview
    created_at: datetime
    updated_at: datetime


class RevisionDetail(RevisionRead):
    state: dict[str, Any]


class RevisionPage(BaseModel):
    items: list[RevisionRead]
    total: int
    # Session revision to pass as ``expected_revision``.
    session_revision: int


class RevisionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    label: str | None = Field(default=None, max_length=200)
    decision: Decision | None = None


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The session revision the user was looking at. A newer edit causes a 409.
    expected_revision: int = Field(ge=1)
    # Send the same value when retrying, and the restore happens once.
    request_id: str | None = Field(default=None, min_length=8, max_length=64)
    # Restore even if an original can no longer be found, leaving that track out.
    skip_missing: bool = False


class RestoreResult(BaseModel):
    revision: RevisionRead
    session_revision: int
    # Names of tracks left out because their original is gone (only with ``skip_missing``).
    missing_tracks: list[str]


class MetricDelta(BaseModel):
    name: str
    a: float | None
    b: float | None
    delta: float | None


class LoudnessMatch(BaseModel):
    """Playback-only attenuation of the louder side. Files and exports never change."""

    available: bool
    reason: str | None = None
    attenuate: Literal["a", "b"] | None = None
    db: float = 0.0


class RevisionComparison(BaseModel):
    a: RevisionRead
    b: RevisionRead
    # From a to b.
    changes: list[str]
    metrics: list[MetricDelta]
    playable: bool
    reason: str | None
    loudness_match: LoudnessMatch


class CleanupResult(BaseModel):
    dry_run: bool
    render_ids: list[str]
    files: int
    bytes: int
