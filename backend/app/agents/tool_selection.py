"""Which tools one message gets: what its skills need, minus what the message does not
allow, most important first so a small context can drop from the end."""

import re

from app.agents.context import SessionFacts
from app.agents.intents import AUTOMATION, ROUTING, STRUCTURE, IntentResult, normalize
from app.agents.policies import OUTPUT_TOOLS, needs_change_request
from app.agents.skills import SkillRegistry
from app.agents.toolbox import BUS_TOOLS
from app.tools.registry import ToolRegistry

READ_BASICS = ("get_session", "get_track_details")
# A question that matched no skill: enough to look things up.
GENERAL = (
    "get_session",
    "get_track_details",
    "list_tracks",
    "analyze_track",
    "analyze_mix",
    "analyze_structure",
)
# Never worth their size to an assistant that is already scoped to one project.
NEVER = frozenset({"list_projects"})
ASKS_FOR_RENDER = re.compile(r"\b(?:render|preview|bounce)\w*\b")
# Tools that few messages need. They are offered when the words point at them, so the common
# tools fit the limit and a small model has less to choose from.
HINTED = {
    "apply_deesser": re.compile(r"\bde-?ess\w*|\bsibilan\w*|\bharsh\w*|\bess(?:es|y)?\b"),
    "apply_gate": re.compile(
        r"\bgat(?:e|ed|ing)\b|\bbleed\w*|\bspill\b|\bnois[ey]\w*|\bhum\b|\bhiss\w*|\bclean\w*|"
        r"\btight\w*|\bring(?:s|ing)?\b"
    ),
    "apply_delay": re.compile(r"\bdelay\w*|\becho\w*|\bspace\w*|\bdepth\b|\bslap-?back\b"),
    "apply_chorus": re.compile(
        r"\bchorus (?:effect|on|to)\b|\b(?:a|some|add) chorus\b|\bthick\w*|\blush\w*|\bshimmer\w*"
    ),
    "apply_multiband": re.compile(r"\bmulti-?band\b|\b(?:three|3)[- ]band\b"),
    "apply_sidechain": re.compile(
        r"\bside-?chain\w*|\bduck\w*|\bpump\w*|\bkick\b.*\b(?:bass|sub|808)\b|"
        r"\b(?:bass|sub|808)\b.*\bkick\b"
    ),
    **dict.fromkeys(BUS_TOOLS, ROUTING),
    "analyze_structure": STRUCTURE,
    "set_section_level": re.compile(f"{STRUCTURE.pattern}|{AUTOMATION.pattern}"),
    "apply_stereo_width": re.compile(r"\bwid(?:e|er|en\w*|th)\b|\bnarrow\w*|\bstereo\b|\bmono\b"),
}
# Mixer controls that not every specialist skill lists, but that must be there when named.
MIXER = {
    "set_track_pan": re.compile(r"\bpan(?:s|ned|ning)?\b|\b(?:to|on) the (?:left|right)\b"),
    "set_track_mute": re.compile(r"\b(?:un)?mut(?:e|es|ed|ing)\b"),
    "set_track_solo": re.compile(r"\b(?:un)?solo(?:s|ed|ing)?\b"),
}
# Nothing to do with these until a session has a bus; ``create_bus`` routes tracks itself.
NEEDS_BUS = frozenset({"update_bus", "remove_bus", "set_track_output"})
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
MAX_NAMED = 2


def named_tools(message: str, intent: IntentResult, previous: str = "") -> list[str]:
    """Tools that the words point at. ``previous`` is the exchange before this message, for a
    follow-up such as "yes, do it", which names nothing itself."""
    text = normalize(message)
    if intent.follow_up:
        text += " " + normalize(previous)
    return [name for name, hint in {**MIXER, **HINTED}.items() if hint.search(text)]


def select_tools(
    message: str,
    intent: IntentResult,
    facts: SessionFacts,
    registry: ToolRegistry,
    skills: SkillRegistry,
    *,
    previous: str = "",
) -> list[str]:
    text = normalize(message)
    chains = [t.effects for t in facts.tracks] + [bus["effects"] for bus in facts.buses]
    has_effects = bool(facts.master_effects) or any(chains)
    if any(normalize(str(bus["name"])) in text for bus in facts.buses):
        text += " bus"
    named = named_tools(text, intent, previous)
    wanted: list[str] = []
    for skill in skills.select(intent.skills):
        wanted += skill.tools
    if not wanted:
        wanted += GENERAL
    if intent.may_change and {"mixing", "vocal_processing"} & set(intent.intents):
        # What the message names is offered whichever skill was chosen.
        wanted = [*named, *wanted]
    # Changes come first when the message asks for one; a measurement first otherwise.
    if intent.may_change:
        wanted.sort(key=lambda name: name not in registry.names() or not _changes(registry, name))
    if intent.may_export:
        # Exports lead, or the tool limit could cut the one the user asked for.
        wanted = ["export_audio", *(n for n in wanted if n in OUTPUT_TOOLS), *wanted]
    ordered: list[str] = []
    # Measuring comes before changing, so the limit never cuts it.
    measure = [
        name for name in ("analyze_structure", "analyze_track", "analyze_mix") if name in wanted
    ]
    for name in [*READ_BASICS, *measure, *wanted]:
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
        if name in HINTED and name not in named:
            continue
        if name in NEEDS_BUS and not facts.buses:
            continue
        if name == "remove_effect" and not has_effects:
            continue
        ordered.append(name)
    return ordered[:MAX_TOOLS]


def core_only(names: list[str], named: list[str]) -> list[str]:
    """What stays when the context is small: the core tools, and the first few that the message
    named. Without those the request could not be done at all."""
    extra = [name for name in names if name in named and name not in CORE][:MAX_NAMED]
    return [name for name in names if name in CORE or name in extra]


def _changes(registry: ToolRegistry, name: str) -> bool:
    return needs_change_request(name, read_only=registry.get(name).read_only)
