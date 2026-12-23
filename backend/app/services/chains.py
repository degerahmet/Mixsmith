"""Edit effect chains one effect at a time: on a track, a bus, or a session's master bus.

The REST API replaces whole chains; agents (MCP tools, assistants) work better with
small steps: add an EQ, change one compressor setting, remove an effect. Every edit is
validated by the effect models in ``app.audio.effects`` and bumps the session revision.
"""

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.audio.effects import MAX_CHAIN_LENGTH, Effect, SidechainEffect, dump_chain, parse_chain
from app.db.types import utcnow
from app.models import AudioSession, Project, Track
from app.services import buses, sessions, workspace


@dataclass(frozen=True)
class BusTarget:
    session: AudioSession
    bus_id: str


# A session stands for its master bus.
ChainTarget = Track | AudioSession | BusTarget


class ChainEditError(ValueError):
    """The edit does not fit the chain (bad index, full chain, invalid settings)."""


def session_of(target: ChainTarget) -> AudioSession:
    return target if isinstance(target, AudioSession) else target.session


def get_chain(target: ChainTarget) -> list[Effect]:
    if isinstance(target, BusTarget):
        return buses.find(target.session, target.bus_id).effects
    return parse_chain(target.effects if isinstance(target, Track) else target.master_effects)


def _save(
    db: Session,
    project: Project,
    target: ChainTarget,
    chain: list[Effect],
    expected_revision: int | None,
) -> int:
    if isinstance(target, BusTarget):
        _, revision = buses.update(
            db,
            project,
            target.session,
            target.bus_id,
            {"effects": dump_chain(chain)},
            expected_revision=expected_revision,
        )
        return revision
    revision = sessions.bump_revision(db, session_of(target), expected_revision)
    if isinstance(target, Track):
        target.effects = dump_chain(chain)
    else:
        target.master_effects = dump_chain(chain)
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(project)
    return revision


def _check_index(chain: list[Effect], index: int) -> None:
    if not 0 <= index < len(chain):
        raise ChainEditError(
            f"No effect at index {index}; the chain has {len(chain)} effect(s)"
            + (f" (indexes 0 to {len(chain) - 1})" if chain else "")
        )


def _check_sidechain(target: ChainTarget, effect: SidechainEffect) -> None:
    if not isinstance(target, Track):
        raise ChainEditError("A sidechain works on tracks, not on a bus")
    if effect.source is None:
        return
    if effect.source == target.stored_filename:
        raise ChainEditError("A track cannot be its own sidechain source")
    if all(effect.source != track.stored_filename for track in target.session.tracks):
        raise ChainEditError("The sidechain source is not a track of this session")


def add_effect(
    db: Session,
    project: Project,
    target: ChainTarget,
    effect: Effect,
    *,
    position: int | None = None,
    expected_revision: int | None = None,
) -> tuple[int, int]:
    """Insert an effect (at the end by default). Returns (its index, new revision)."""
    if isinstance(effect, SidechainEffect):
        _check_sidechain(target, effect)
    chain = get_chain(target)
    if len(chain) >= MAX_CHAIN_LENGTH:
        raise ChainEditError(f"A chain holds at most {MAX_CHAIN_LENGTH} effects")
    index = len(chain) if position is None else position
    if not 0 <= index <= len(chain):
        raise ChainEditError(f"Position must be between 0 and {len(chain)}")
    chain.insert(index, effect)
    return index, _save(db, project, target, chain, expected_revision)


def update_effect(
    db: Session,
    project: Project,
    target: ChainTarget,
    index: int,
    changes: dict[str, Any],
    *,
    expected_type: str | None = None,
    expected_revision: int | None = None,
) -> tuple[Effect, int]:
    """Change some settings of one effect. Returns (the updated effect, new revision)."""
    chain = get_chain(target)
    _check_index(chain, index)
    current = chain[index]
    if expected_type is not None and current.type != expected_type:
        raise ChainEditError(
            f"The effect at index {index} is {current.type!r}, not {expected_type!r}"
        )
    if "type" in changes and changes["type"] != current.type:
        raise ChainEditError("An effect's type cannot change; remove it and add a new one")
    merged = {**current.model_dump(mode="json"), **changes}
    try:
        updated = parse_chain([merged])[0]
    except ValidationError as exc:
        raise ChainEditError(_first_error(exc)) from exc
    if isinstance(updated, SidechainEffect):
        _check_sidechain(target, updated)
    chain[index] = updated
    return updated, _save(db, project, target, chain, expected_revision)


def remove_effect(
    db: Session,
    project: Project,
    target: ChainTarget,
    index: int,
    *,
    expected_type: str | None = None,
    expected_revision: int | None = None,
) -> tuple[Effect, int]:
    """Take one effect out of the chain. Returns (the removed effect, new revision)."""
    chain = get_chain(target)
    _check_index(chain, index)
    if expected_type is not None and chain[index].type != expected_type:
        raise ChainEditError(
            f"The effect at index {index} is {chain[index].type!r}, not {expected_type!r}"
        )
    removed = chain.pop(index)
    return removed, _save(db, project, target, chain, expected_revision)


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    # The location starts with the list index and the effect type tag; drop both.
    field = ".".join(str(part) for part in error["loc"][2:])
    message = str(error["msg"]).removeprefix("Value error, ")
    return f"{field}: {message}" if field else message
