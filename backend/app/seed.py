"""Create a demo project, plus the starter kit's demo user and items. Safe to run more than once.

Run with `make seed` or `python -m app.seed`.
"""

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models import Item, Project, User
from app.schemas.project import ProjectSettings
from app.services import projects, workspace

DEMO_EMAIL = "demo@example.com"
DEMO_PASSWORD = "demo-password"

DEMO_PROJECT = "Demo song"

DEMO_ITEMS = [
    ("Read the README", "Start with the quickstart and the project structure."),
    ("Add a new resource", "Follow the step-by-step guide in the README."),
    ("Change SECRET_KEY", "Generate a random value before deploying anywhere."),
    ("Ship something", None),
]


def seed_project() -> None:
    with SessionLocal() as db:
        if db.scalar(select(Project).where(Project.name == DEMO_PROJECT)) is not None:
            print(f"Project {DEMO_PROJECT!r} already exists, nothing to do.")
            return
        project = projects.create_project(
            db,
            name=DEMO_PROJECT,
            description="Drop stems into the originals folder to get started.",
            settings=ProjectSettings(),
        )
        print(f"Created project {DEMO_PROJECT!r} at {workspace.workspace_path(project)}.")


def seed_user() -> None:
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == DEMO_EMAIL)) is not None:
            print(f"Demo user {DEMO_EMAIL} already exists, nothing to do.")
            return
        user = User(email=DEMO_EMAIL, hashed_password=hash_password(DEMO_PASSWORD))
        db.add(user)
        db.flush()
        db.add_all(
            Item(title=title, description=description, owner_id=user.id)
            for title, description in DEMO_ITEMS
        )
        db.commit()
        print(f"Created {DEMO_EMAIL} (password: {DEMO_PASSWORD}) with {len(DEMO_ITEMS)} items.")


def seed() -> None:
    seed_project()
    seed_user()


if __name__ == "__main__":
    seed()
