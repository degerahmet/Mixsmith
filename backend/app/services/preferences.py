"""The Personal Sound Profile: confirmed sound preferences, kept on this machine.

Preferences are never learned silently. Explicit wishes in creative feedback ("less
reverb") can produce a *suggestion* once they repeat; it becomes a preference only when
the user confirms it. A like or dislike on its own never suggests anything, and neither
does feedback about technical problems.

Order of precedence, strongest first: what the user asks for now, this project's
preferences, the project's genre, global preferences.
"""

from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import Feedback, Preference, Project
from app.schemas.feedback import (
    DIMENSIONS,
    Dimension,
    PreferenceRead,
    PreferenceSuggestion,
    PreferenceWrite,
)
from app.schemas.project import ProjectSettings

# Separate pieces of feedback that must agree before anything is suggested.
MIN_EVIDENCE = 2

_WORDS = {
    "vocal_presence": "vocal presence",
    "vocal_warmth": "vocal warmth",
    "bass": "bass",
    "dynamics": "dynamic range",
    "compression": "compression",
    "reverb": "reverb",
    "stereo_width": "stereo width",
}
_AMOUNTS = {-2: "much less", -1: "less", 0: "unchanged", 1: "more", 2: "much more"}


def scope_key(scope: str, project_id: str | None = None, genre: str | None = None) -> str:
    if scope == "project":
        return f"project:{project_id}"
    if scope == "genre":
        return f"genre:{normalize_genre(genre or '')}"
    return "global"


def normalize_genre(genre: str) -> str:
    return " ".join(genre.casefold().split())


def _find(db: Session, key: str, dimension: str) -> Preference | None:
    return db.scalar(
        select(Preference).where(Preference.scope == key, Preference.dimension == dimension)
    )


def save(
    db: Session,
    payload: PreferenceWrite,
    *,
    source: str = "manual",
    status: str = "confirmed",
    evidence: list[str] | None = None,
) -> Preference:
    """Set one dimension in one scope, replacing what was there."""
    key = scope_key(payload.scope, payload.project_id, payload.genre)
    row = _find(db, key, payload.dimension)
    if row is None:
        row = Preference(scope=key, dimension=payload.dimension)
        db.add(row)
    row.project_id = payload.project_id
    row.genre = normalize_genre(payload.genre) if payload.genre else None
    row.amount = payload.amount
    row.note = payload.note
    row.source = source
    row.status = status
    row.evidence = evidence or []
    db.commit()
    db.refresh(row)
    return row


def confirmed(db: Session) -> list[PreferenceRead]:
    names = {id_: name for id_, name in db.execute(select(Project.id, Project.name))}
    rows = db.scalars(
        select(Preference)
        .where(Preference.status == "confirmed")
        .order_by(Preference.scope, Preference.id)
    )
    return [
        PreferenceRead.model_validate(
            {
                "id": row.id,
                "scope": row.scope.split(":", 1)[0],
                "project_id": row.project_id,
                "project_name": names.get(row.project_id) if row.project_id else None,
                "genre": row.genre,
                "dimension": row.dimension,
                "amount": row.amount,
                "note": row.note,
                "source": row.source,
                "created_at": row.created_at,
                "updated_at": row.updated_at,
            }
        )
        for row in rows
    ]


def remove(db: Session, preference_id: int) -> bool:
    row = db.get(Preference, preference_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def reset(db: Session) -> None:
    """Forget the whole profile, including suggestions turned down earlier."""
    db.execute(delete(Preference))
    db.commit()


# Suggestions


@dataclass
class _Votes:
    more: list[str]
    less: list[str]

    def result(self) -> tuple[int, list[str]] | None:
        """A direction only when it repeats and nothing contradicts it."""
        if self.more and self.less:
            return None
        ids = self.more or self.less
        if len(ids) < MIN_EVIDENCE:
            return None
        return (1 if self.more else -1), ids


def suggestions(db: Session) -> list[PreferenceSuggestion]:
    """Patterns worth asking about. Nothing is stored by looking at them."""
    rows = db.execute(
        select(Feedback.id, Feedback.project_id, Feedback.wishes)
        .where(Feedback.kind == "creative")
        .order_by(Feedback.created_at, Feedback.id)
    ).all()
    by_project: dict[str, dict[str, _Votes]] = defaultdict(
        lambda: defaultdict(lambda: _Votes([], []))
    )
    for feedback_id, project_id, wishes in rows:
        for wish in wishes or []:
            dimension, direction = wish.split(":")
            votes = by_project[project_id][dimension]
            (votes.more if direction == "more" else votes.less).append(feedback_id)

    names = {id_: name for id_, name in db.execute(select(Project.id, Project.name))}
    saved = {(p.scope, p.dimension): p for p in db.scalars(select(Preference))}
    found: list[PreferenceSuggestion] = []
    for dimension in DIMENSIONS:
        everywhere = _Votes([], [])
        projects = set()
        for project_id, dimensions in by_project.items():
            if dimension in dimensions:
                projects.add(project_id)
                everywhere.more += dimensions[dimension].more
                everywhere.less += dimensions[dimension].less
        agreed = everywhere.result()
        if agreed is not None and len(projects) > 1:
            _suggest(found, saved, None, None, dimension, *agreed)
            continue
        for project_id in sorted(projects):
            agreed = by_project[project_id][dimension].result()
            if agreed is not None:
                _suggest(found, saved, project_id, names.get(project_id), dimension, *agreed)
    return found


def _suggest(
    found: list[PreferenceSuggestion],
    saved: dict[tuple[str, str], Preference],
    project_id: str | None,
    project_name: str | None,
    dimension: Dimension,
    amount: int,
    evidence: list[str],
) -> None:
    key = scope_key("project" if project_id else "global", project_id)
    known = saved.get((key, dimension))
    # Do not ask again about something already answered, unless enough new feedback came in.
    if known is not None and (
        known.status == "confirmed" or len(set(evidence) - set(known.evidence)) < MIN_EVIDENCE
    ):
        return
    where = f"in {project_name}" if project_name else "across your projects"
    found.append(
        PreferenceSuggestion(
            scope="project" if project_id else "global",
            project_id=project_id,
            project_name=project_name,
            dimension=dimension,
            amount=amount,
            evidence=evidence,
            reason=f"You asked for {_AMOUNTS[amount]} {_WORDS[dimension]} "
            f"{len(evidence)} times {where}.",
        )
    )


def decide(db: Session, suggestion: PreferenceSuggestion, *, confirm: bool) -> Preference:
    return save(
        db,
        PreferenceWrite(
            dimension=suggestion.dimension,
            amount=suggestion.amount,
            scope=suggestion.scope,
            project_id=suggestion.project_id,
        ),
        source="feedback",
        status="confirmed" if confirm else "dismissed",
        evidence=suggestion.evidence,
    )


# Use


def effective(db: Session, project: Project) -> list[Preference]:
    """The confirmed preferences that apply to a project, one per dimension."""
    genre = ProjectSettings.model_validate(project.settings or {}).genre
    keys = ["global"]
    if genre:
        keys.append(scope_key("genre", genre=genre))
    keys.append(scope_key("project", project.id))
    chosen: dict[str, Preference] = {}
    rows = db.scalars(
        select(Preference).where(Preference.scope.in_(keys), Preference.status == "confirmed")
    )
    for row in sorted(rows, key=lambda r: keys.index(r.scope)):
        chosen[row.dimension] = row
    return [chosen[d] for d in DIMENSIONS if d in chosen]


def prompt_lines(db: Session, project: Project) -> list[str]:
    """Short lines for a model. Only direction and scope: notes, feedback, and other
    projects are never sent to a provider."""
    lines = []
    for row in effective(db, project):
        if row.amount == 0:
            continue
        where = {"global": "general", "genre": "genre", "project": "this project"}[
            row.scope.split(":", 1)[0]
        ]
        lines.append(f"{_AMOUNTS[row.amount]} {_WORDS[row.dimension]} ({where})")
    return lines
