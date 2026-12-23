"""Intent detection for conversations: what a message asks for, which skills that needs,
and whether it may change the session. Rules only, so it costs no model time.

The same patterns as the orchestrator's classifier decide most of it. The result picks
the tools a provider is given: a question never gets tools that change the session, so a
model cannot change anything while answering one. Rules read English, plus a small set of
Turkish words mapped onto it.

When a request would change a track and the words fit several tracks ("the bass" with a
"Bass DI" and a "Bass Amp"), ``ambiguous_track_ids`` lists them and the runtime asks.
"""

# ruff: noqa: RUF001  (Turkish letters are intended)
import re
from dataclasses import dataclass, field
from typing import Literal

from app.agents.classifier import (
    ACTION,
    ANALYSIS_TERMS,
    EXPLAIN,
    EXPORT,
    MASTERING,
    MEASURE,
    MIXING,
    QUESTION,
    ROLE_SYNONYMS,
    resolve_tracks,
    words,
)
from app.agents.context import SessionFacts

Intent = Literal[
    "general_conversation",
    "project_inspection",
    "audio_analysis",
    "mixing",
    "mastering",
    "vocal_processing",
    "reference_comparison",
    "quality_review",
    "export",
    "revision_management",
]

VOCAL = re.compile(r"\b(vocals?|vox|voices?|singers?|sibilan\w*|de-?ess\w*)\b")
REFERENCE = re.compile(r"\breferences?\b|\b(?:sound|sounds) like\b|\bmatch (?:the|this|that|my)\b")
QUALITY = re.compile(
    r"\b(quality|qc|problems?|issues?|ready (?:for|to)|is (?:it|this|the mix|my mix) ready|"
    r"anything wrong|sanity check)\b"
)
REVISION = re.compile(
    r"\b(undo|revert|restore|roll ?back|go back|previous (?:version|revision)|snapshots?|"
    r"version history|last change|what (?:did you|have you) change\w*)\b"
)
INSPECT = re.compile(
    r"\b(tracks?|session|project|stems?|effects?|chains?|plugins?|settings|faders?|renders?)\b"
)
# "Can you make it louder?" is a request; "Should I make it louder?" is a question.
REQUEST = re.compile(r"\b(?:can|could|would|will) you\b|\bplease\b|\bi(?:'d| would) like you to\b")
ADVICE = re.compile(
    r"\b(should i|how (?:do|can|should|would) i|(?:what|how) would you|suggest\w*|recommend\w*|"
    r"any (?:tips|ideas|advice)|advice|explain)\b"
)
NO_CHANGES = re.compile(
    r"\b(?:do not|don'?t|without) (?:chang\w*|modify\w*|touch\w*|apply\w*|edit\w*) "
    r"(?:anything|any\w*|it|the (?:mix|session|project))\b|\bno changes\b|"
    r"\b(?:only|just) (?:analy[sz]e|measure|check|look)\b|\banalysis only\b"
)
FOLLOW_UP = re.compile(
    r"^(?:yes|yep|yeah|ok(?:ay)?|sure|do (?:it|that|this|so)|go ahead|apply(?: it| that| them)?|"
    r"again|more|less|a (?:bit|little) (?:more|less)|try again|retry|continue|sounds good,? do)\b"
)
DECLINE = re.compile(r"\b(?:but|no|not|don'?t|stop|thanks|thank you)\b")
CHANGE_WORDS = re.compile(
    r"\b(make|set|raise|lower|increase|decrease|boost|cut|add|apply|remove|pan|mute|unmute|solo|"
    r"unsolo|compress|eq|limit|normali[sz]e|fix|reduce|turn|bring|tame|soften|tighten|widen|"
    r"brighten|warm|clean|balance|mix|master|give|push|pull|bypass|enable|disable|resolve|"
    r"improve|change|adjust|dial|filter|high-?pass|low-?pass|gate|de-?ess|thicken|duck|side-?chain)\b"
)

# Buses, groups, and sends.
ROUTING = re.compile(
    r"\bbus(?:es|ses)?\b|\bgroup(?:s|ed|ing)?\b|\bsends?\b(?! me)|\b(?:fx|effect) returns?\b|"
    r"\bparallel\b|\brout(?:e|es|ed|ing)\b|\b(?:shared|same) (?:reverb|delay)\b"
)
# Tempo, key, and parts of the song.
STRUCTURE = re.compile(
    r"\btempo\w*|\bbpm\b|\bkey\b|\bsections?\b|\b(?:pre-?)?chorus(?:es)?\b(?! effect)|\bverses?\b|"
    r"\bbridges?\b|\bintro\b|\boutro\b|\bdrop\b|\bstructure\b"
)
# A level that changes over time, or in one part of the song.
AUTOMATION = re.compile(
    r"\bautomat\w*|\bfade (?:in|out)\b|\b(?:from|at|until|after|between) \d+:\d\d\b|"
    r"\b(?:from|at|until|after|between) \d+(?:\.\d+)? ?s(?:ec\w*)?\b"
)
ROUTE_WORDS = re.compile(r"\b(?:create|group|route|send|put|move|delete)\b")
TO_MASTER = re.compile(r"\b(?:to|into) (?:the )?master\b")

MIX_NOUN = re.compile(r"\b(?:the|my|this|a|final|current) (?:mix|master)\b")

# Skills for one kind of source or goal. One or two of them replace the general mixing skill
# (or, for backing vocals, the lead vocal skill), so the prompt does not grow.
SPECIALISTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "gain-staging",
        re.compile(
            r"\bgain[- ]?stag\w*|\b(?:rough|static|first|initial) (?:mix|balance)\b|\bheadroom\b|"
            r"\bbalance (?:everything|(?:all|the|my) (?:of |the |my )?(?:mix|tracks|stems|levels|"
            r"session|song))\b"
        ),
    ),
    (
        "drum-processing",
        re.compile(
            r"\b(?:drums?|kicks?|snares?|toms?|hi-?hats?|cymbals?|overheads?|percussion|"
            r"transients?)\b"
        ),
    ),
    (
        "low-end",
        re.compile(r"\b(?:side-?chain\w*|bass|sub|808s?|low[- ]?end|rumble|boom(?:y|ing))\b"),
    ),
    ("guitar-processing", re.compile(r"\b(?:guitars?|gtrs?)\b")),
    ("keys-synths", re.compile(r"\b(?:keys|keyboards?|pianos?|synths?|pads?|organs?|rhodes)\b")),
    (
        "stereo-depth",
        re.compile(
            r"\b(?:stereo|wide|wider|widen\w*|width|narrow\w*|depth|panning|spacious|"
            r"(?:more|some) space|mono compatib\w*)\b"
        ),
    ),
)
MAX_SPECIALISTS = 2
BACKING_VOCALS = re.compile(
    r"\b(?:backing|background|bg) (?:vocals?|vox|voices?)\b|\bbgvs?\b|\bharmon(?:y|ies)\b|"
    r"\bad-?libs?\b|\bchoirs?\b"
)
LEAD_VOCAL = re.compile(r"\b(?:lead|main)\b")
ARRANGEMENT = re.compile(
    r"\barrange\w*|\bclash\w*|\bmask(?:ing|ed|s)?\b|\bcrowded\b|\bclutter\w*|"
    r"\bfrequency conflicts?\b|\btoo busy\b|\bcompet(?:e|es|ing)\b"
)
# Where a file goes. Only counts next to an export or a readiness check: "master this for
# streaming" is mastering.
DESTINATION = re.compile(
    r"\b(?:streaming|spotify|apple music|youtube|tidal|soundcloud|tiktok|instagram|clubs?|djs?|"
    r"video|film|broadcast|radio|podcast|distribut\w*|release)\b"
)
DELIVERY = re.compile(r"\bdeliver(?:y|able|ables)?\b")
TEACH = re.compile(
    r"\bteach\w*|\btutor\w*|\blearn(?:ing)?\b|\bstep[- ]by[- ]step\b|"
    r"\bexplain (?:what you|each|every|as you|your)\b|\bwalk me through\b"
)

# Turkish stems and the English words they stand for in the rules above.
TURKISH: tuple[tuple[str, str], ...] = (
    (r"\b(?:arka|geri) vokal\w*|\bvokal armoni\w*", "backing vocals"),
    (r"\bvokal\w*", "vocal"),
    (r"\bdavul\w*", "drums"),
    (r"\bgitar\w*", "guitar"),
    (r"\btrampet\w*", "snare"),
    # "bas" alone can also mean "press", so only with a noun ending or next to "kick".
    (r"\bbas(?:ı|ın|ları|lar|ların|ta|taki)\b|\bbas gitar\w*|\bkick\W{1,3}bas\b", "bass"),
    (r"\bklavye\w*", "keys"),
    (r"\bpiyano\w*", "piano"),
    (r"\bgenişlet\w*|\bdaha geniş\b", "widen"),
    (r"\bderinlik\w*|\bderinliğ\w*", "depth"),
    (r"\bkaba (?:denge|miks|mix)\w*", "rough balance"),
    (r"\bçakış\w*", "clash"),
    (r"\baranjman\w*", "arrangement"),
    (r"\bhazır m[ıi]\b", "ready for"),
    (r"\bkulüp\w*|\bkulüb\w*", "club"),
    (r"\bteslim\w*", "delivery"),
    (r"\btıslama\w*|\bs harf\w*|\bs ses\w*", "sibilance"),
    (r"\bgrup(?:la|ta|a|lar|u)?\w*", "group"),
    (r"\bortak (?:bir )?(?:reverb|delay|yankı)\w*", "shared reverb"),
    (r"\bgönder\w*|\byönlendir\w*", "send"),
    (r"\bnakarat\w*", "chorus"),
    (r"\bbölüm\w*", "section"),
    (r"\bhangi ton\w*|\btonu ne\b|\btonalite\w*", "key"),
    (r"\byankı\w*|\beko\w*", "echo"),
    (r"\böğret\w*|\böğren\w*|\badım adım\b", "teach"),
    (r"\bmiks\w*", "mix"),
    (r"\bmasterla\w*", "master"),
    (r"\bkıs\w*|\bazalt\w*|\bdüşür\w*", "lower"),
    (r"\bsustur\w*|\bsessize al\w*", "mute"),
    (r"\byükselt\w*|\bartır\w*", "raise"),
    (r"\bekle\b|\bekler misin\b", "add"),
    (r"\bkaldır\w*", "remove"),
    (r"\bnetleştir\w*|\bdaha net\b", "make clearer"),
    (r"\bdengele\w*", "balance"),
    (r"\bdüzelt\w*|\biyileştir\w*", "fix"),
    (r"\buygula\w*", "apply"),
    (r"\banaliz\w*|\bölç\w*|\bkontrol et\w*", "analyze"),
    (r"\bdışa aktar\w*", "export"),
    (r"\bgeri al\w*", "undo"),
    (r"\breferans\w*", "reference"),
    (r"\bneden\b|\bnasıl\b|\bnedir\b", "explain"),
    (r"\bdeğiştirme(?:den)?\b", "no changes"),
    (r"^(?:evet|tamam|olur)\b", "yes"),
)

MUTATING: frozenset[Intent] = frozenset({"mixing", "mastering", "vocal_processing"})

SKILLS_FOR: dict[Intent, tuple[str, ...]] = {
    "general_conversation": (),
    "project_inspection": (),
    "audio_analysis": ("audio-analysis",),
    "mixing": ("audio-analysis", "mixing-engineer"),
    "mastering": ("audio-analysis", "mastering-engineer"),
    "vocal_processing": ("audio-analysis", "vocal-processing"),
    "reference_comparison": ("reference-analysis",),
    "quality_review": ("audio-analysis", "audio-quality-control"),
    "export": ("audio-quality-control",),
    "revision_management": (),
}


@dataclass
class IntentResult:
    intents: list[Intent]
    skills: list[str]
    # Tools that change the session may be offered.
    may_change: bool
    may_export: bool
    # Tracks the message names, by id.
    mentioned_track_ids: list[int] = field(default_factory=list)
    # A short reply to the message before it ("yes, do it"): its words say little.
    follow_up: bool = False
    # Several tracks fit a word that means one: ask before changing anything.
    ambiguous_track_ids: list[int] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


def normalize(text: str) -> str:
    """Lower case, single spaces, and English hints for the Turkish words found."""
    base = " ".join(text.replace("İ", "i").replace("’", "'").lower().split())
    hints = [english for pattern, english in TURKISH if re.search(pattern, base)]
    if hints and hints[0] == "yes":
        return " ".join([*hints, base])
    return " ".join([base, *hints])


def _choose_skills(text: str, found: list[Intent], *, may_change: bool) -> list[str]:
    """The skills for the intents found, with specialists in place of general ones."""
    skills: list[str] = []
    for intent in found:
        skills += [name for name in SKILLS_FOR[intent] if name not in skills]

    def swap(old: str, new: list[str]) -> None:
        at = skills.index(old)
        skills[at : at + 1] = [name for name in new if name not in skills]

    if "mixing-engineer" in skills:
        special = [name for name, pattern in SPECIALISTS if pattern.search(text)]
        if "gain-staging" in special:
            special = ["gain-staging"]
        # Three kinds of source at once is a mix, not a specialty.
        if 0 < len(special) <= MAX_SPECIALISTS:
            swap("mixing-engineer", special)
    elif SPECIALISTS[0][1].search(text):
        skills.append("gain-staging")
    if "vocal-processing" in skills and BACKING_VOCALS.search(text):
        lead = ["vocal-processing"] if LEAD_VOCAL.search(text) else []
        at = skills.index("vocal-processing")
        skills[at : at + 1] = [*lead, "backing-vocals"]
    if ARRANGEMENT.search(text):
        skills.append("arrangement-analysis")
    checking = "export" in found or "quality_review" in found
    if DELIVERY.search(text) or (checking and DESTINATION.search(text)):
        # First, so its tools survive the tool limit. It covers the general checks too.
        skills = ["delivery-check", *(s for s in skills if s != "audio-quality-control")]
    if may_change and "audio-quality-control" not in skills:
        skills.append("audio-quality-control")
    if TEACH.search(text):
        skills.append("teaching")
    return skills


def _ambiguous(text: str, facts: SessionFacts) -> list[int]:
    if re.search(r"\b(all|every|both|each)\b", text):
        return []
    if any(track.name.lower() in text for track in facts.tracks if len(track.name) > 5):
        return []
    tokens = words(text)
    for role in ROLE_SYNONYMS:
        # Singular only: "vocals" may well mean every vocal track.
        if role in tokens and role != "keys":
            found = resolve_tracks(role, facts)
            if len(found) > 1:
                return [track.id for track in found]
    return []


def detect(
    message: str,
    facts: SessionFacts,
    *,
    selected_track_ids: list[int] | None = None,
    previous: list[Intent] | None = None,
    previous_skills: list[str] | None = None,
) -> IntentResult:
    """Classify one message. ``previous`` is what the last message of the conversation
    was about, and ``previous_skills`` the skills it used, so "yes, do it" continues it."""
    text = normalize(message)
    reasons: list[str] = []
    found: list[Intent] = []

    follow_up = bool(FOLLOW_UP.search(text)) and len(words(text)) <= 12
    follow_up = follow_up and not DECLINE.search(text)
    question = bool(QUESTION.search(text)) or bool(ADVICE.search(text))
    question = question or bool(EXPLAIN.search(text))
    # "Export the mix": here "mix" names the audio, it does not ask for mixing.
    verbs = MIX_NOUN.sub(" ", text)
    asks_for_change = bool(CHANGE_WORDS.search(verbs) or ACTION.search(verbs))
    routing = bool(ROUTING.search(text))
    asks_for_change = asks_for_change or (routing and bool(ROUTE_WORDS.search(text)))
    wants_change = asks_for_change and (not question or bool(REQUEST.search(text)))
    if ADVICE.search(text) or NO_CHANGES.search(text):
        wants_change = False
        reasons.append("asked for advice or analysis only")

    vocal = bool(VOCAL.search(text))
    # In "route the bass to the master", the master is only a destination.
    mastering = bool(MASTERING.search(TO_MASTER.sub(" ", text) if routing else text))
    mixing = bool(MIXING.search(verbs)) or (routing and asks_for_change)
    if REVISION.search(text):
        found.append("revision_management")
    if EXPORT.search(text):
        found.append("export")
    if REFERENCE.search(text):
        found.append("reference_comparison")
    if mastering:
        found.append("mastering")
    if vocal and (mixing or asks_for_change or question):
        found.append("vocal_processing")
    mentioned = resolve_tracks(text, facts)
    # "Make the vocals clearer" is vocal work; "balance vocals and drums" is mixing too.
    tokens = set(words(text))
    others = any(
        role in tokens or f"{role}s" in tokens for role in ROLE_SYNONYMS if role != "vocal"
    )
    undo_only = found == ["revision_management"]
    if mixing and not mastering and not undo_only and (others or not vocal):
        found.append("mixing")
    if QUALITY.search(text):
        found.append("quality_review")
    measured = any(pattern.search(text) for pattern in ANALYSIS_TERMS.values())
    if measured or re.search(r"\banaly[sz]\w*|\bmeasur\w*", text):
        found.append("audio_analysis")
    if not found and STRUCTURE.search(text) and question:
        found.append("audio_analysis")
    if not found and INSPECT.search(text) and (question or MEASURE.search(text)):
        found.append("project_inspection")
    named = mentioned or INSPECT.search(text) or any(p.search(text) for _, p in SPECIALISTS)
    if not found and wants_change and (named or "it" in words(text)):
        found.append("mixing")
    if follow_up and previous:
        carried = [i for i in previous if i not in found and i != "general_conversation"]
        if carried:
            found = [*carried, *found]
            reasons.append("continues the previous request")
        wants_change = True
    if not found and DELIVERY.search(text):
        found.append("quality_review")
    if not found and (ARRANGEMENT.search(text) or SPECIALISTS[0][1].search(text)):
        found.append("audio_analysis")
    if not found:
        found.append("general_conversation")

    may_change = wants_change and any(i in MUTATING for i in found)
    may_export = "export" in found and (not question or bool(REQUEST.search(text)))
    skills = _choose_skills(text, found, may_change=may_change)
    if follow_up and previous_skills and not any(p.search(text) for _, p in SPECIALISTS):
        # "Yes, do it" keeps the guidance the request started with.
        skills = [*previous_skills, *(name for name in skills if name not in previous_skills)]
        if any(name in previous_skills for name, _ in SPECIALISTS):
            skills = [name for name in skills if name != "mixing-engineer"]

    ambiguous: list[int] = []
    if may_change and not selected_track_ids and "mastering" not in found:
        ambiguous = _ambiguous(text, facts)
    return IntentResult(
        intents=found,
        skills=skills,
        may_change=may_change,
        may_export=may_export,
        follow_up=follow_up and bool(previous),
        mentioned_track_ids=[track.id for track in mentioned],
        ambiguous_track_ids=ambiguous,
        reasons=reasons or [f"matched {', '.join(found)}"],
    )
