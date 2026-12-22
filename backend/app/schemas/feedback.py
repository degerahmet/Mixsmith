"""Feedback on replies and versions, and the Personal Sound Profile."""

import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

Dimension = Literal[
    "vocal_presence",
    "vocal_warmth",
    "bass",
    "dynamics",
    "compression",
    "reverb",
    "stereo_width",
]
DIMENSIONS: tuple[Dimension, ...] = (
    "vocal_presence",
    "vocal_warmth",
    "bass",
    "dynamics",
    "compression",
    "reverb",
    "stereo_width",
)
TargetType = Literal["message", "render", "revision"]
Rating = Literal["like", "dislike"]
FeedbackKind = Literal["creative", "technical"]
PreferenceScope = Literal["global", "genre", "project"]

_WISH = re.compile(rf"^({'|'.join(DIMENSIONS)}):(more|less)$")


def _valid_wish(value: str) -> str:
    if not _WISH.fullmatch(value):
        raise ValueError("Use '<dimension>:more' or '<dimension>:less'")
    return value


Wish = Annotated[str, AfterValidator(_valid_wish)]


class FeedbackWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    rating: Rating
    kind: FeedbackKind = "creative"
    comment: str = Field(default="", max_length=1000)
    # What the user would like instead, in their own explicit choice.
    wishes: list[Wish] = Field(default_factory=list, max_length=len(DIMENSIONS))
    # Required for messages, so the reply can be found.
    conversation_id: str | None = Field(default=None, max_length=64)

    @field_validator("wishes")
    @classmethod
    def one_wish_per_dimension(cls, value: list[str]) -> list[str]:
        if len({wish.split(":")[0] for wish in value}) != len(value):
            raise ValueError("Choose more or less once per dimension")
        return value

    @model_validator(mode="after")
    def technical_has_no_wishes(self) -> "FeedbackWrite":
        if self.kind == "technical" and self.wishes:
            raise ValueError("A technical problem says nothing about sound preferences")
        return self


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    target_type: TargetType
    target_id: str
    conversation_id: str | None
    execution_id: str | None
    revision_id: str | None
    rating: Rating
    kind: FeedbackKind
    comment: str
    wishes: list[str]
    created_at: datetime
    updated_at: datetime


class PreferenceWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    dimension: Dimension
    amount: int = Field(ge=-2, le=2)
    scope: PreferenceScope = "global"
    project_id: str | None = Field(default=None, max_length=36)
    genre: str | None = Field(default=None, min_length=1, max_length=50)
    note: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def scope_fields(self) -> "PreferenceWrite":
        if (self.scope == "project") != (self.project_id is not None):
            raise ValueError("Give project_id for project preferences, and only for those")
        if (self.scope == "genre") != (self.genre is not None):
            raise ValueError("Give genre for genre preferences, and only for those")
        return self


class PreferenceRead(BaseModel):
    id: int
    scope: PreferenceScope
    project_id: str | None
    project_name: str | None
    genre: str | None
    dimension: Dimension
    amount: int
    note: str
    source: Literal["manual", "feedback"]
    created_at: datetime
    updated_at: datetime


class PreferenceSuggestion(BaseModel):
    """A pattern in explicit feedback. Not a preference until the user confirms it."""

    scope: Literal["global", "project"]
    project_id: str | None
    project_name: str | None
    dimension: Dimension
    amount: int
    evidence: list[str]
    reason: str


class SuggestionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["global", "project"]
    project_id: str | None = None
    dimension: Dimension
    confirm: bool


class SoundProfile(BaseModel):
    preferences: list[PreferenceRead]
    suggestions: list[PreferenceSuggestion]
