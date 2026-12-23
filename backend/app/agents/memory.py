"""What the assistant remembers: rolling conversation summaries and preferences.

Summaries are written by rules, not by a model: that costs no inference time on small
machines and cannot invent anything. A summary keeps, in order of value, the user's
constraints word for word ("keep the reverb on the snare"), what was asked, and what was
changed at which revision. It is always presented as history: current settings and
measurements come from the project itself.

Preferences ("I like warm vocals") are only *proposed* when a message mentions one. The
assistant uses a preference after the user confirmed it.
"""

# ruff: noqa: RUF001  (Turkish letters are intended)
import re
from typing import Any

from pydantic import BaseModel, Field

MAX_REQUESTS = 8
MAX_ACTIONS = 12
MAX_CONSTRAINTS = 16
REQUEST_CHARS = 160

SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")
CONSTRAINT = re.compile(
    r"\b(?:do not|don'?t|never|always|keep|leave|must(?: not)?|without|only|avoid|preserve|"
    r"at (?:most|least)|no more than|asla|sakın|dokunma\w*|koru\w*|değiştirme)\b",
    re.IGNORECASE,
)
PREFERENCE = re.compile(
    r"\b(?:i (?:always |usually |generally |really )?(?:prefer|like|love|want all|hate)|"
    r"i (?:don'?t|do not|never) (?:like|want|use)|from now on|for all my (?:songs|mixes|projects)|"
    r"my (?:style|sound|taste) is|her zaman|genelde .* sever\w*|tercih ederim)\b",
    re.IGNORECASE,
)
# "I like it", "I like that one": feedback on one result, not a lasting preference.
NOT_A_PREFERENCE = re.compile(
    r"\b(?:like|love|hate|prefer|want) (?:it|this|that|these|those|the (?:first|second|new|old|"
    r"previous|last|current))\b|\blike you to\b|\?$",
    re.IGNORECASE,
)


def sentences(text: str) -> list[str]:
    return [" ".join(m.group().split()) for m in SENTENCE.finditer(text) if m.group().strip()]


def constraints_in(text: str) -> list[str]:
    return [s for s in sentences(text) if CONSTRAINT.search(s)]


def preference_in(text: str) -> str | None:
    for sentence in sentences(text):
        if (
            8 <= len(sentence) <= 300
            and PREFERENCE.search(sentence)
            and not NOT_A_PREFERENCE.search(sentence)
        ):
            return sentence.strip()
    return None


class Summary(BaseModel):
    # Position of the last message the summary covers.
    through: int = 0
    constraints: list[str] = Field(default_factory=list)
    requests: list[str] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list)

    def text(self) -> str:
        parts = []
        if self.constraints:
            parts.append("The user asked for these limits: " + " | ".join(self.constraints))
        if self.requests:
            parts.append("Earlier requests: " + " | ".join(self.requests))
        if self.actions:
            parts.append("Earlier results: " + " | ".join(self.actions))
        return "\n".join(parts)


def _short(text: str, limit: int = REQUEST_CHARS) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 3].rstrip() + "..."


def describe_change(change: dict[str, Any]) -> str:
    """One line about a session change made by a tool, from its arguments."""
    tool = str(change.get("tool"))
    where = change.get("track") or (f"bus {change['bus']}" if change.get("bus") else "master bus")
    args = {
        k: v
        for k, v in (change.get("arguments") or {}).items()
        if k
        not in (
            "project_id",
            "session_id",
            "track_id",
            "track_ids",
            "bus_id",
            "expected_revision",
            "effect_type",
        )
        and v is not None
    }
    if tool == "set_track_gain":
        return f"{where}: fader to {args.get('gain_db'):+g} dB"
    if tool == "set_track_pan":
        return f"{where}: pan to {args.get('pan'):+g}"
    if tool == "set_track_mute":
        return f"{where}: {'muted' if args.get('mute') else 'unmuted'}"
    if tool == "set_track_solo":
        return f"{where}: {'soloed' if args.get('solo') else 'solo off'}"
    if tool == "set_section_level":
        place = args.get("section") or (
            f"{args.get('start_seconds', 0):g} to {args.get('end_seconds', 0):g} s"
        )
        return f"{where}: {args.get('gain_db', 0):+g} dB in {place}"
    if tool == "create_bus":
        return f"new bus {args.get('name')}"
    if tool == "remove_bus":
        return f"{where}: removed"
    if tool == "update_bus":
        return f"{where}: {_settings(args)}"
    if tool == "set_track_output":
        return f"{where}: output to {change.get('bus') or 'the master'}"
    if tool == "set_track_send":
        if args.get("remove"):
            return f"{where}: removed send to {change.get('bus')}"
        return f"{where}: send to {change.get('bus')} at {args.get('level_db', -12):+g} dB"
    if tool == "apply_eq":
        bands = ", ".join(
            f"{b.get('gain_db', 0):+g} dB at {b.get('frequency_hz', 1000):g} Hz"
            for b in args.get("bands") or []
        )
        return f"{where}: added EQ ({bands or 'no bands'})"
    if tool == "remove_effect":
        return f"{where}: removed effect {args.get('index')}"
    if tool == "update_effect":
        detail = _settings(args.get("changes") or {})
        return f"{where}: changed effect {args.get('index')} ({detail})"
    name = tool.removeprefix("apply_").replace("_", " ")
    detail = _settings(args)
    return f"{where}: added {name}" + (f" ({detail})" if detail else "")


def _settings(values: dict[str, Any]) -> str:
    parts = []
    for key, value in list(values.items())[:6]:
        shown = f"{value:g}" if isinstance(value, float) else str(value)
        if isinstance(value, list | dict):
            shown = f"{len(value)} values"
        parts.append(f"{key.replace('_', ' ')} {shown}")
    return ", ".join(parts)


def extend(
    summary: Summary | None,
    messages: list[tuple[int, str, str]],
    actions: dict[int, str],
) -> Summary:
    """Fold ``messages`` (position, role, content) into the summary. ``actions`` maps an
    assistant message's position to what its run changed. Messages already covered are
    skipped, so calling it again changes nothing."""
    result = summary.model_copy(deep=True) if summary else Summary()
    for position, role, content in messages:
        if position <= result.through:
            continue
        result.through = position
        if role == "user":
            limits = constraints_in(content)
            for sentence in limits:
                if sentence not in result.constraints:
                    result.constraints.append(sentence)
            if content.strip() not in limits:
                result.requests.append(_short(content))
        elif position in actions:
            result.actions.append(actions[position])
    result.requests = result.requests[-MAX_REQUESTS:]
    result.actions = result.actions[-MAX_ACTIONS:]
    result.constraints = result.constraints[-MAX_CONSTRAINTS:]
    return result
