"""Which tools one message gets: what its skills need, minus what the message does not
allow, most important first so a small context can drop from the end."""

import re

from app.agents.context import SessionFacts
from app.agents.intents import IntentResult, normalize
from app.agents.policies import OUTPUT_TOOLS, needs_change_request
from app.agents.skills import SkillRegistry
from app.tools.registry import ToolRegistry

READ_BASICS = ("get_session", "get_track_details")
# A question that matched no skill: enough to look things up.
GENERAL = ("get_session", "get_track_details", "list_tracks", "analyze_track", "analyze_mix")
# Never worth their size to an assistant that is already scoped to one project.
NEVER = frozenset({"list_projects"})
ASKS_FOR_RENDER = re.compile(r"\b(?:render|preview|bounce)\w*\b")
# Kept when the context is so small that most tools must go.
CORE = (
    "get_session",
    "analyze_track",
    "analyze_mix",
    "set_track_gain",
    "apply_eq",
    "apply_compression",
    "apply_limiter",
    "export_audio",
)
MAX_TOOLS = 16


def select_tools(
    message: str,
    intent: IntentResult,
    facts: SessionFacts,
    registry: ToolRegistry,
    skills: SkillRegistry,
) -> list[str]:
    text = normalize(message)
    has_effects = bool(facts.master_effects) or any(t.effects for t in facts.tracks)
    wanted: list[str] = []
    for skill in skills.select(intent.skills):
        wanted += skill.tools
    if not wanted:
        wanted += GENERAL
    # Changes come first when the message asks for one; a measurement first otherwise.
    if intent.may_change:
        wanted.sort(key=lambda name: name not in registry.names() or not _changes(registry, name))
    if intent.may_export:
        # Exports lead, or the tool limit could cut the one the user asked for.
        wanted = ["export_audio", *(n for n in wanted if n in OUTPUT_TOOLS), *wanted]
    ordered: list[str] = []
    for name in [*READ_BASICS, *wanted]:
        if name in ordered or name in NEVER or name not in registry.names():
            continue
        # A new master is a preview: it changes no settings, so asking for a render is enough.
        asked = name == "render_master_preview" and ASKS_FOR_RENDER.search(text)
        if _changes(registry, name) and not intent.may_change and not asked:
            continue
        if name in OUTPUT_TOOLS and not intent.may_export:
            continue
        if name == "render_preview" and not ASKS_FOR_RENDER.search(text):
            continue
        if name == "analyze_reference" and not facts.references:
            continue
        if name == "detect_frequency_masking" and len(facts.tracks) < 2:
            continue
        if name == "remove_effect" and not has_effects:
            continue
        ordered.append(name)
    return ordered[:MAX_TOOLS]


def core_only(names: list[str]) -> list[str]:
    return [name for name in names if name in CORE]


def _changes(registry: ToolRegistry, name: str) -> bool:
    return needs_change_request(name, read_only=registry.get(name).read_only)
