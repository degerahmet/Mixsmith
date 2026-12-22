"""Audio engineering skills: one ``SKILL.md`` per folder in ``backend/skills``.

A skill is guidance, not code: when it applies, which tools it needs, a workflow, and
parameter ranges. The files are the only copy. Two consumers read them:

- Ollama and Codex get the text of the skills chosen for a message in their instructions,
  as much of it as the context budget allows (``Skill.render``).
- Codex also finds them through its own skill discovery: ``install_for_codex`` copies the
  files into ``.agents/skills`` of the empty scratch folder Codex runs in.

The frontmatter follows the Agent Skills format (``name``, ``description``,
``allowed-tools``, ``metadata``). Only plain ``key: value`` lines are supported, so no
YAML parser is needed.
"""

import re
import shutil
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
SKILL_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SKILL_CHARS = 8000

REQUIRED_SECTIONS = (
    "Purpose",
    "When to use",
    "Project context",
    "Workflow",
    "Principles",
    "Parameter safety",
    "Common mistakes",
    "Quality checks",
    "Expected output",
    "Completion criteria",
)
# What to keep at each detail level, most detailed first.
LEVELS: tuple[tuple[str, ...], ...] = (
    (
        "Purpose",
        "Workflow",
        "Principles",
        "Parameter safety",
        "Common mistakes",
        "Quality checks",
        "Expected output",
        "Completion criteria",
    ),
    ("Workflow", "Principles", "Parameter safety"),
    ("Workflow", "Parameter safety"),
    ("Parameter safety",),
)


class SkillError(ValueError):
    """A SKILL.md that cannot be used."""


@dataclass(frozen=True)
class Skill:
    name: str
    title: str
    description: str
    tools: tuple[str, ...]
    sections: dict[str, str]
    path: Path

    def render(self, level: int = 0) -> str:
        """The skill as prompt text. Higher levels leave more sections out."""
        wanted = LEVELS[min(level, len(LEVELS) - 1)]
        parts = [f"## Skill: {self.title}"]
        parts += [f"{name}:\n{self.sections[name]}" for name in wanted]
        return "\n".join(parts)


def _frontmatter(text: str, path: Path) -> tuple[dict[str, str], str]:
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    if match is None:
        raise SkillError(f"{path}: the file must start with a --- frontmatter block")
    fields: dict[str, str] = {}
    for line in match[1].splitlines():
        if not line.strip() or line.strip() == "metadata:":
            continue
        key, separator, value = line.strip().partition(":")
        if not separator:
            raise SkillError(f"{path}: unreadable frontmatter line {line!r}")
        fields[key.strip()] = value.strip().strip('"')
    return fields, match[2]


def parse_skill(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    if len(text) > MAX_SKILL_CHARS:
        raise SkillError(f"{path}: skills must stay under {MAX_SKILL_CHARS} characters")
    fields, body = _frontmatter(text, path)
    name = fields.get("name", "")
    if not SKILL_NAME.fullmatch(name) or name != path.parent.name:
        raise SkillError(f"{path}: name must match the folder name {path.parent.name!r}")
    if not fields.get("description"):
        raise SkillError(f"{path}: a description is required")
    sections = {
        match[1].strip(): match[2].strip()
        for match in re.finditer(r"^## (.+?)\n(.*?)(?=^## |\Z)", body, re.DOTALL | re.MULTILINE)
    }
    missing = [section for section in REQUIRED_SECTIONS if not sections.get(section)]
    if missing:
        raise SkillError(f"{path}: missing sections: {', '.join(missing)}")
    return Skill(
        name=name,
        title=fields.get("title") or name,
        description=fields["description"],
        tools=tuple(fields.get("allowed-tools", "").split()),
        sections=sections,
        path=path,
    )


class SkillRegistry:
    def __init__(self, folder: Path = SKILLS_DIR) -> None:
        self.folder = folder
        self._skills = {
            skill.name: skill
            for skill in (parse_skill(path) for path in sorted(folder.glob("*/SKILL.md")))
        }

    def names(self) -> list[str]:
        return list(self._skills)

    def all(self) -> list[Skill]:
        return list(self._skills.values())

    def get(self, name: str) -> Skill:
        try:
            return self._skills[name]
        except KeyError:
            raise SkillError(f"There is no skill named {name!r}") from None

    def select(self, names: list[str]) -> list[Skill]:
        return [self.get(name) for name in names]

    def install_for_codex(self, workdir: Path) -> Path:
        """Copy the skills where Codex looks for them: ``<cwd>/.agents/skills``."""
        target = workdir / ".agents" / "skills"
        shutil.rmtree(target, ignore_errors=True)
        for skill in self._skills.values():
            folder = target / skill.name
            folder.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(skill.path, folder / "SKILL.md")
        return target


@lru_cache(maxsize=1)
def get_skills() -> SkillRegistry:
    return SkillRegistry()
