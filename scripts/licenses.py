#!/usr/bin/env python3
"""List the license every installed dependency declares, copyleft ones first.

    backend/.venv/bin/python scripts/licenses.py

Reads the metadata of the Python environment that runs it and of frontend/node_modules.
What a package declares is a starting point for a review, not legal advice.
"""

import json
import re
from importlib import metadata
from pathlib import Path

LOCK = Path(__file__).resolve().parent.parent / "frontend" / "package-lock.json"
UNKNOWN = "not declared"
COPYLEFT = re.compile(r"\b(A?GPL|LGPL|MPL|EPL|CDDL)|General Public|Mozilla", re.IGNORECASE)


def python_packages() -> list[tuple[str, str, str]]:
    rows = set()
    for package in metadata.distributions():
        info = package.metadata
        classifiers = [
            value.removeprefix("License :: ").removeprefix("OSI Approved :: ")
            for value in info.get_all("Classifier") or []
            if value.startswith("License ::")
        ]
        text = (info.get("License") or "").strip()
        # Some packages put the whole license text in the field.
        declared = info.get("License-Expression") or "; ".join(classifiers) or text[:80]
        rows.add((info["Name"], package.version, declared.replace("\n", " ") or UNKNOWN))
    return sorted(rows, key=lambda row: row[0].lower())


def node_packages(development: bool) -> list[tuple[str, str, str]]:
    packages = json.loads(LOCK.read_text())["packages"]
    rows = {
        (
            path.rpartition("node_modules/")[2],
            entry["version"],
            entry.get("license", UNKNOWN),
        )
        for path, entry in packages.items()
        if path and bool(entry.get("dev")) == development
    }
    return sorted(rows)


def show(title: str, rows: list[tuple[str, str, str]]) -> None:
    print(f"\n## {title} ({len(rows)})\n")
    for name, version, declared in sorted(rows, key=lambda row: not COPYLEFT.search(row[2])):
        mark = "!" if COPYLEFT.search(declared) or declared == UNKNOWN else " "
        print(f"{mark} {name} {version}: {declared}")


if __name__ == "__main__":
    show("Python (backend and its tools)", python_packages())
    show("npm, shipped in the web app", node_packages(development=False))
    show("npm, development only", node_packages(development=True))
