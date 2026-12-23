"""Buses and sends: how tracks are grouped on their way to the master bus.

A track goes to the master, or through one bus (a group). It can also send a copy of itself,
after its fader and pan, to any other bus, such as a shared reverb. Every bus feeds the
master; buses do not feed each other, so there are no loops and no order to get wrong.
"""

from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from app.audio.effects import EffectChain

MAX_BUSES = 16
BUS_ID_PATTERN = r"^[a-z0-9]{1,32}$"


class Send(BaseModel):
    model_config = ConfigDict(extra="forbid")

    bus: str = Field(pattern=BUS_ID_PATTERN, description="Id of the bus that gets the copy")
    level_db: float = Field(default=-12.0, ge=-60.0, le=12.0, description="Send level in dB")


class Bus(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(pattern=BUS_ID_PATTERN)
    name: str = Field(min_length=1, max_length=100)
    gain_db: float = Field(default=0.0, ge=-96.0, le=24.0)
    mute: bool = False
    effects: EffectChain = Field(default_factory=list)

    @field_validator("effects")
    @classmethod
    def no_sidechain(cls, value: EffectChain) -> EffectChain:
        if any(effect.type == "sidechain" for effect in value):
            raise ValueError("A sidechain works on tracks, not on a bus")
        return value


_BUSES: TypeAdapter[list[Bus]] = TypeAdapter(list[Bus])
_SENDS: TypeAdapter[list[Send]] = TypeAdapter(list[Send])


def parse_buses(data: Any) -> list[Bus]:
    return _BUSES.validate_python(data or [])


def parse_sends(data: Any) -> list[Send]:
    return _SENDS.validate_python(data or [])


def dump(items: Iterable[Bus | Send]) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in items]
