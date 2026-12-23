"""The buses of a session, and which tracks feed them.

Buses are stored as JSON on the session, like the master chain. Every change goes through
``sessions.bump_revision``, so it has a history entry and can be undone.
"""

import uuid
from collections.abc import Iterable, Sequence

from sqlalchemy.orm import Session

from app.audio.routing import MAX_BUSES, Bus, Send, dump, parse_buses, parse_sends
from app.db.types import utcnow
from app.models import AudioSession, Project
from app.services import sessions, workspace


class RoutingError(ValueError):
    """The bus or the send does not fit the session."""


class BusNotFoundError(RoutingError):
    pass


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def list_buses(session: AudioSession) -> list[Bus]:
    return parse_buses(session.buses)


def find(session: AudioSession, bus_id: str) -> Bus:
    for bus in list_buses(session):
        if bus.id == bus_id:
            return bus
    raise BusNotFoundError(f"Session {session.id} has no bus {bus_id!r}")


def check_routing(session: AudioSession, output_bus: str | None, sends: Sequence[Send]) -> None:
    """Refuse routing to a bus that does not exist, or to the same bus twice."""
    known = {bus.id for bus in list_buses(session)}
    targets = [send.bus for send in sends] + ([output_bus] if output_bus is not None else [])
    for target in targets:
        if target not in known:
            raise BusNotFoundError(f"Session {session.id} has no bus {target!r}")
    if len(set(targets)) != len(targets):
        raise RoutingError("A track can feed each bus only once, as its output or as a send")


def drop_missing(session: AudioSession) -> None:
    """Send tracks whose bus is gone to the master, and forget their sends to it."""
    known = {bus["id"] for bus in session.buses or []}
    for track in session.tracks:
        if track.output_bus is not None and track.output_bus not in known:
            track.output_bus = None
        kept = [send for send in track.sends or [] if send["bus"] in known]
        if len(kept) != len(track.sends or []):
            track.sends = kept


def save(
    db: Session,
    project: Project,
    session: AudioSession,
    buses: Sequence[Bus],
    *,
    route: Iterable[int] = (),
    route_to: str | None = None,
    expected_revision: int | None = None,
) -> int:
    """Replace the session's buses. Tracks of a removed bus go to the master.

    ``route`` lists tracks that should go through ``route_to`` in the same change.
    """
    if len(buses) > MAX_BUSES:
        raise RoutingError(f"A session holds at most {MAX_BUSES} buses")
    if len({bus.id for bus in buses}) != len(buses):
        raise RoutingError("Two buses have the same id")
    tracks = {track.id: track for track in session.tracks}
    moved = list(dict.fromkeys(route))
    for track_id in moved:
        if track_id not in tracks:
            raise RoutingError(f"Track {track_id} is not in this session")
    revision = sessions.bump_revision(db, session, expected_revision)
    session.buses = dump(buses)
    for track_id in moved:
        track = tracks[track_id]
        track.output_bus = route_to
        track.sends = dump(s for s in parse_sends(track.sends) if s.bus != route_to)
    drop_missing(session)
    project.updated_at = utcnow()
    db.commit()
    workspace.write_metadata(project)
    return revision


def create(
    db: Session,
    project: Project,
    session: AudioSession,
    *,
    name: str,
    gain_db: float = 0.0,
    track_ids: Iterable[int] = (),
    expected_revision: int | None = None,
) -> tuple[Bus, int]:
    bus = Bus(id=new_id(), name=name, gain_db=gain_db)
    revision = save(
        db,
        project,
        session,
        [*list_buses(session), bus],
        route=track_ids,
        route_to=bus.id,
        expected_revision=expected_revision,
    )
    return bus, revision


def update(
    db: Session,
    project: Project,
    session: AudioSession,
    bus_id: str,
    changes: dict[str, object],
    *,
    expected_revision: int | None = None,
) -> tuple[Bus, int]:
    current = find(session, bus_id)
    updated = Bus.model_validate({**current.model_dump(mode="json"), **changes, "id": bus_id})
    buses = [updated if bus.id == bus_id else bus for bus in list_buses(session)]
    return updated, save(db, project, session, buses, expected_revision=expected_revision)


def delete(
    db: Session,
    project: Project,
    session: AudioSession,
    bus_id: str,
    *,
    expected_revision: int | None = None,
) -> tuple[Bus, int]:
    removed = find(session, bus_id)
    buses = [bus for bus in list_buses(session) if bus.id != bus_id]
    return removed, save(db, project, session, buses, expected_revision=expected_revision)
