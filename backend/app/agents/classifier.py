"""Task classification: what a request asks for, how hard it is, and whether a fixed
plan can do it without a model.

Rules first, always. A request that maps unambiguously onto one existing tool (measure
loudness, detect clipping, set a fader, mute a track, export to a supported format)
becomes a *deterministic plan* and never reaches a model. Everything else gets a
category and a complexity score from explicit features (tracks involved, steps, words
that signal ambiguity or conflicting goals, earlier failures), recorded with the
reasons, so the routing decision can be explained.

A small local model may be asked to re-check a borderline score, but only when its
answer could change the route (auto mode with cloud escalation allowed).
"""

import re
from dataclasses import dataclass, field
from typing import Any

from app.agents.context import SessionFacts, TrackFacts
from app.agents.schemas import Complexity, PlanStep, TaskCategory, TaskClassification

WORD = re.compile(r"[a-z0-9]+")
DB_NUMBER = r"(?P<db>[+-]?\d+(?:\.\d+)?)\s*(?:db|decibels?)"

# Words that name a track by role, mapped to the role stems they match.
ROLE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "vocal": ("vocal", "vox", "voice", "singer", "lead", "vocals"),
    "drum": ("drum", "drums", "kit", "percussion", "perc"),
    "bass": ("bass", "sub", "808"),
    "guitar": ("guitar", "gtr", "guitars"),
    "keys": ("keys", "piano", "synth", "pad", "organ"),
    "kick": ("kick",),
    "snare": ("snare",),
}
TRACK_STOPWORDS = frozenset(
    {
        "the", "a", "an", "track", "tracks", "stem", "stems", "channel", "mix", "my", "of",
        "on", "to", "by", "gain", "volume", "level", "fader", "and", "please", "all", "in",
    }
)  # fmt: skip

MEASURE = re.compile(
    r"\b(measure|analy[sz]e|check|detect|show|report|find|what(?:'s| is| are)|how loud|"
    r"is there|are there|get|read|tell me the)\b"
)
EXPLAIN = re.compile(r"\b(explain|why|interpret|what does|what do .* mean|meaning|summari[sz]e)\b")
ANALYSIS_TERMS = {
    "loudness": re.compile(r"\b(lufs|loudness|how loud|integrated)\b"),
    "true_peak": re.compile(r"\b(true[- ]?peak|peak level|peaks?|headroom|dbtp)\b"),
    "levels": re.compile(r"\b(rms|crest|dynamic range|dynamics|plr|psr)\b"),
    "clipping": re.compile(r"\b(clip|clips|clipping|clipped|overs?)\b"),
    "stereo": re.compile(r"\b(stereo|correlation|phase|mono compatib\w*|width)\b"),
    "silence": re.compile(r"\b(silence|silent)\b"),
    "spectrum": re.compile(r"\b(spectrum|spectral|frequency (?:balance|distribution)|tonal)\b"),
    "masking": re.compile(r"\b(mask|masking|masked|frequency conflicts?|clash\w*)\b"),
}
MIXING = re.compile(
    r"\b(mix|balance|eq|equali[sz]\w*|compress\w*|pan\w*|gain|volume|level|louder|quieter|"
    r"reverb|high[- ]?pass|low[- ]?pass|hpf|lpf|filter|clarity|clear\w*|muddy|harsh|punch\w*|"
    r"warm\w*|bright\w*|presence|de-?ess\w*|sibilan\w*|gate|gated|gating|delay|echo\w*|"
    r"chorus effect|thicken\w*|side-?chain\w*|duck\w*|multi-?band|"
    r"cut|boost|reduce|fix|resolve|improve|glue|tighten|tidy|clean\w*|space|depth|"
    r"widen|wider|mute|solo|sit|low end|sits?)\b"
)
MASTERING = re.compile(
    r"\b(master|mastering|limit\w*|ceiling|streaming|loudness target|spotify|apple music|"
    r"youtube|-?\d+ ?lufs)\b"
)
EXPORT = re.compile(r"\b(export|convert|bounce|save as|render (?:the )?(?:final|mix|master))\b")
PREVIEW = re.compile(r"\b(preview|render a preview|render preview)\b")
FORMATS = re.compile(r"\b(wav|wave|flac|aiff?|mp3|ogg|aac|m4a|opus)\b")
SUPPORTED_FORMATS = {"wav": "wav", "wave": "wav", "flac": "flac", "aif": "aiff", "aiff": "aiff"}

# Complexity features: (pattern, points, reason).
RESOLVE_MASKING = (
    r"\b(resolve|fix|reduce|clean up|untangle)\b.*\bmask\w*|\bmask\w*.*\b(resolve|fix)\b"
)
OPPOSING = (
    r"\b(while|but) (keep\w*|preserv\w*|maintain\w*|not)\b"
    r"|\bwithout (losing|changing|hurting)\b"
)
# Louder and more dynamic at once is the classic mastering trade-off.
LOUD_VS_DYNAMICS = (
    r"\b(louder|loudness|loud)\b.*\b(dynamic\w*|punch\w*|transient\w*|crest)\b"
    r"|\b(dynamic\w*|punch\w*|transient\w*)\b.*\b(louder|loud)\b"
)
HARD_LIMIT = (
    r"\b(under|below|at most|no more than|max(?:imum)?)\s+-?\d+(?:\.\d+)?\s*(dbtp|db|lufs)\b"
)
COMPLEX_MARKERS: tuple[tuple[re.Pattern[str], int, str], ...] = (
    (re.compile(r"\breference[- ]?(?:based|track|mix|master)?\b"), 3, "uses a reference"),
    (re.compile(RESOLVE_MASKING), 3, "asks to resolve frequency masking"),
    (re.compile(r"\bconflict\w*|\bcontradict\w*|\btrade-?offs?\b"), 3, "conflicting goals"),
    (
        re.compile(r"\b(stems|multitrack|multi-track|multiple tracks|several tracks)\b"),
        2,
        "several stems",
    ),
    (re.compile(r"\b(all|every) (tracks|stems|instruments|channels)\b"), 2, "every track"),
    (
        re.compile(
            r"\bintelligent\w*|\bautomatic(?:ally)? mix\w*|\bfull mix\b|"
            r"\bmix (?:these |the |all |my )?(?:stems|tracks)\b"
        ),
        2,
        "open-ended mixing",
    ),
    (re.compile(r"\bcomplex\b|\bcomplicated\b"), 2, "described as complex"),
    (re.compile(r"\bstrateg\w*\b"), 2, "asks for a strategy"),
    (re.compile(r"\bdiagnos\w*\b"), 2, "asks for a diagnosis"),
    (re.compile(r"\b(repeated|keeps? failing|still fail\w*|failures?)\b"), 2, "earlier failures"),
    (re.compile(OPPOSING), 2, "constraints that pull against each other"),
    (re.compile(LOUD_VS_DYNAMICS), 2, "loudness against dynamics"),
    (re.compile(HARD_LIMIT), 1, "a hard numeric limit"),
    (re.compile(r"\bmultiple\b"), 1, "several things"),
    (re.compile(r"\bresolve\b"), 1, "asks to resolve something"),
)
SUBJECTIVE = re.compile(
    r"\b(warmer|warm|punchier|punchy|punch|balanced|clarity|clearer|better|fuller|tighter|glue|air|airy|"
    r"muddy|harsh|boxy|thin|professional|radio|vibe|bigger|wider|crisp\w*|smooth\w*)\b"
)
SIMPLE_MARKERS = re.compile(r"\b(basic|simple|quick|just)\b")
CLAUSE_SPLIT = re.compile(r"\b(?:and then|then|and|after that|also)\b|[;,]")
QUESTION = re.compile(r"(\?\s*$|^(what|why|how|which|is|are|does|do|can|should|could)\b)")
ACTION = re.compile(
    r"\b(set|raise|lower|increase|decrease|boost|cut|add|apply|remove|pan|mute|solo|compress|"
    r"eq|limit|export|render|normali[sz]e|fix|reduce|make|turn)\b"
)


@dataclass
class Classified:
    classification: TaskClassification
    # A fixed plan for deterministic requests (no model needed).
    steps: list[PlanStep] = field(default_factory=list)
    objective: str = ""


def words(text: str) -> list[str]:
    return WORD.findall(text.lower())


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _track_keys(track: TrackFacts) -> set[str]:
    keys = {_stem(w) for w in words(track.name) if w not in TRACK_STOPWORDS and len(w) > 1}
    if track.role:
        keys |= {_stem(w) for w in words(track.role)}
    for canon, synonyms in ROLE_SYNONYMS.items():
        if keys & {_stem(s) for s in synonyms}:
            keys.add(canon)
    return keys


def resolve_tracks(phrase: str, facts: SessionFacts) -> list[TrackFacts]:
    """Tracks the phrase names, by name, role, or a common synonym ("vox" → vocals)."""
    tokens = {_stem(w) for w in words(phrase) if w not in TRACK_STOPWORDS}
    for canon, synonyms in ROLE_SYNONYMS.items():
        if tokens & {_stem(s) for s in synonyms}:
            tokens.add(canon)
    if not tokens:
        return []
    exact = [t for t in facts.tracks if t.name.lower().strip() == phrase.lower().strip()]
    if exact:
        return exact
    return [t for t in facts.tracks if _track_keys(t) & tokens]


def _one_track(phrase: str, facts: SessionFacts) -> TrackFacts | None:
    found = resolve_tracks(phrase, facts)
    return found[0] if len(found) == 1 else None


def _step(step_id: str, tool: str, purpose: str, **arguments: Any) -> PlanStep:
    return PlanStep(id=step_id, tool=tool, arguments=arguments, purpose=purpose)


# Deterministic plans


GAIN_BY = re.compile(
    r"\b(?P<verb>increase|raise|boost|turn up|bring up|lift|push|decrease|lower|reduce|cut|"
    r"turn down|bring down|drop|pull down)\s+(?:the\s+)?(?P<track>[\w ()&'-]+?)\s*"
    r"(?:gain|volume|level|fader)?\s+by\s+" + DB_NUMBER
)
GAIN_MAKE = re.compile(
    r"\bmake\s+(?:the\s+)?(?P<track>[\w ()&'-]+?)\s+"
    + DB_NUMBER
    + r"\s+(?P<dir>louder|quieter|softer)"
)
GAIN_TO = re.compile(
    r"\bset\s+(?:the\s+)?(?P<track>[\w ()&'-]+?)\s*(?:gain|volume|level|fader)\s+to\s+" + DB_NUMBER
)
PAN = re.compile(
    r"\bpan\s+(?:the\s+)?(?P<track>[\w ()&'-]+?)\s+(?:(?P<pct>\d{1,3})\s*%\s*)?"
    r"(?:to\s+(?:the\s+)?)?(?P<side>hard left|hard right|left|right|cent(?:er|re)|middle)\b"
)
MUTE = re.compile(r"\b(?P<op>unmute|mute|unsolo|solo)\s+(?:the\s+)?(?P<track>[\w ()&'-]+)")
FILTER = re.compile(
    r"\b(?P<kind>high[- ]?pass|hpf|low[- ]?cut|low[- ]?pass|lpf|high[- ]?cut)(?:\s+filter)?\s+"
    r"(?:(?:on|to)\s+)?(?:the\s+)?(?P<track>[\w ()&'-]+?)\s+(?:at|@|from)\s+"
    r"(?P<freq>\d+(?:\.\d+)?)\s*(?P<unit>k?hz)\b"
)
DOWN_VERBS = {"decrease", "lower", "reduce", "cut", "turn down", "bring down", "drop", "pull down"}


def _gain_plan(text: str, facts: SessionFacts) -> Classified | None:
    for pattern in (GAIN_BY, GAIN_MAKE, GAIN_TO):
        match = pattern.search(text)
        if not match:
            continue
        track = _one_track(match.group("track"), facts)
        if track is None:
            return None
        value = float(match.group("db"))
        if pattern is GAIN_TO:
            target, describe = value, f"Set {track.name} to {value:+g} dB"
        else:
            down = (
                match.group("verb") in DOWN_VERBS
                if pattern is GAIN_BY
                else match.group("dir") in ("quieter", "softer")
            )
            delta = -abs(value) if down else abs(value)
            target = round(track.gain_db + delta, 2)
            describe = f"Change {track.name} by {delta:+g} dB (to {target:+g} dB)"
        return _fixed(
            "set_track_gain",
            "mixing",
            [track.id],
            describe,
            [_step("step_1", "set_track_gain", describe, track_id=track.id, gain_db=target)],
        )
    return None


def _pan_plan(text: str, facts: SessionFacts) -> Classified | None:
    match = PAN.search(text)
    if not match:
        return None
    track = _one_track(match.group("track"), facts)
    if track is None:
        return None
    side = match.group("side")
    amount = 1.0 if match.group("pct") is None or "hard" in side else int(match.group("pct")) / 100
    amount = min(amount, 1.0)
    value = (
        0.0 if side in ("center", "centre", "middle") else (-amount if "left" in side else amount)
    )
    describe = f"Pan {track.name} to {value:+.2f}"
    return _fixed(
        "set_track_pan",
        "mixing",
        [track.id],
        describe,
        [_step("step_1", "set_track_pan", describe, track_id=track.id, pan=round(value, 3))],
    )


def _mute_plan(text: str, facts: SessionFacts) -> Classified | None:
    match = MUTE.search(text)
    if not match:
        return None
    track = _one_track(match.group("track"), facts)
    if track is None:
        return None
    op = match.group("op")
    tool = "set_track_solo" if "solo" in op else "set_track_mute"
    value = not op.startswith("un")
    describe = f"{op.capitalize()} {track.name}"
    field_name = "solo" if "solo" in op else "mute"
    return _fixed(
        tool,
        "mixing",
        [track.id],
        describe,
        [_step("step_1", tool, describe, track_id=track.id, **{field_name: value})],
    )


def _filter_plan(text: str, facts: SessionFacts) -> Classified | None:
    match = FILTER.search(text)
    if not match:
        return None
    track = _one_track(match.group("track"), facts)
    if track is None:
        return None
    freq = float(match.group("freq")) * (1000 if match.group("unit") == "khz" else 1)
    kind = match.group("kind").replace("-", "").replace(" ", "")
    tool = "apply_highpass" if kind in ("highpass", "hpf", "lowcut") else "apply_lowpass"
    describe = f"Add a {tool.removeprefix('apply_')} filter at {freq:g} Hz on {track.name}"
    return _fixed(
        tool,
        "mixing",
        [track.id],
        describe,
        [_step("step_1", tool, describe, track_id=track.id, frequency_hz=freq)],
    )


def _export_plan(text: str, facts: SessionFacts) -> Classified | None:
    if not EXPORT.search(text):
        return None
    formats = FORMATS.findall(text)
    # "Convert WAV to MP3": the target is the last format named.
    target = formats[-1] if formats else None
    if target is not None and target not in SUPPORTED_FORMATS:
        classified = _fixed("export_audio", "export", [], f"Export as {target.upper()}", [])
        classified.classification.unsupported = (
            f"Exporting to {target.upper()} is not supported. Mixsmith writes WAV, FLAC, or "
            "AIFF; convert the export with another tool if you need "
            f"{target.upper()}."
        )
        return classified
    fmt = SUPPORTED_FORMATS.get(target or "")
    describe = f"Export the mix{f' as {fmt.upper()}' if fmt else ''}"
    args: dict[str, Any] = {"session_id": facts.session_id}
    if fmt:
        args["format"] = fmt
    return _fixed(
        "export_audio", "export", [], describe, [_step("step_1", "export_audio", describe, **args)]
    )


def _analysis_plan(text: str, facts: SessionFacts) -> Classified | None:
    """Measurement requests with a clear target: the mix, one track, or masking."""
    if EXPLAIN.search(text) or not MEASURE.search(text):
        return None
    if MIXING.search(text) and not re.search(r"\b(level|gain|mix|balance)\b", text):
        return None
    terms = [name for name, pattern in ANALYSIS_TERMS.items() if pattern.search(text)]
    if not terms and not re.search(r"\b(analy[sz]e|measure)\b", text):
        return None
    if re.search(r"\b(fix|resolve|reduce|improve|adjust|apply|set|make)\b", text):
        return None
    if "masking" in terms:
        if len(facts.audible_tracks) < 2:
            return None
        describe = "Measure frequency masking between the audible tracks"
        return _fixed(
            "detect_masking",
            "analysis",
            [],
            describe,
            [_step("step_1", "detect_frequency_masking", describe, session_id=facts.session_id)],
            required=["masking"],
        )
    tracks = resolve_tracks(text, facts)
    if re.search(r"\b(mix|master|song|whole|session)\b", text) or not tracks:
        if re.search(r"\b(target|mastering metrics|streaming|how far)\b", text):
            describe = "Measure the mix against the project's loudness target"
            return _fixed(
                "mastering_metrics",
                "analysis",
                [],
                describe,
                [
                    _step(
                        "step_1",
                        "get_mastering_metrics",
                        describe,
                        source={"kind": "mix", "session_id": facts.session_id},
                    )
                ],
                required=terms or ["loudness"],
            )
        describe = f"Measure the mix ({', '.join(terms) or 'full analysis'})"
        return _fixed(
            f"measure_{terms[0] if terms else 'mix'}",
            "analysis",
            [],
            describe,
            [_step("step_1", "analyze_mix", describe, session_id=facts.session_id)],
            required=terms,
        )
    if len(tracks) == 1:
        track = tracks[0]
        describe = f"Measure {track.name} ({', '.join(terms) or 'full analysis'})"
        return _fixed(
            f"measure_track_{terms[0] if terms else 'all'}",
            "analysis",
            [track.id],
            describe,
            [_step("step_1", "analyze_track", describe, track_id=track.id)],
            required=terms,
        )
    return None


def _preview_plan(text: str, facts: SessionFacts) -> Classified | None:
    if not PREVIEW.search(text) or MIXING.search(text.replace("preview", "")):
        return None
    describe = "Render a preview of the mix"
    return _fixed(
        "render_preview",
        "preview",
        [],
        describe,
        [_step("step_1", "render_preview", describe, session_id=facts.session_id)],
    )


def _fixed(
    intent: str,
    category: TaskCategory,
    tracks: list[int],
    objective: str,
    steps: list[PlanStep],
    required: list[str] | None = None,
) -> Classified:
    mutating = category in ("mixing", "mastering")
    return Classified(
        classification=TaskClassification(
            category=category,
            complexity="trivial",
            intent=intent,
            deterministic=True,
            needs_mutation=mutating,
            affected_track_ids=tracks,
            required_analysis=required or [],
            score=0.0,
            reasons=["Maps onto one tool with every argument given"],
        ),
        steps=steps,
        objective=objective,
    )


DETERMINISTIC = (
    _export_plan,
    _gain_plan,
    _pan_plan,
    _filter_plan,
    _mute_plan,
    _analysis_plan,
    _preview_plan,
)


# Scoring


def _category(text: str) -> TaskCategory:
    if EXPORT.search(text):
        return "export"
    if MASTERING.search(text):
        return "mastering"
    if EXPLAIN.search(text) and not re.search(r"\b(fix|apply|make|set|resolve)\b", text):
        return "explanation"
    if MIXING.search(text):
        return "mixing"
    if MEASURE.search(text) or any(p.search(text) for p in ANALYSIS_TERMS.values()):
        return "analysis"
    # Nothing matched. A question is answered; anything else is treated as a mixing
    # request, so its plan may change the session (still validated and approved as usual).
    if QUESTION.search(text):
        return "explanation"
    return "mixing"


def classify(request: str, facts: SessionFacts, *, prior_failures: int = 0) -> Classified:
    text = " ".join(request.lower().split())
    # One operation only: "mute the drums and raise the vocal" needs a plan of its own.
    single = len([c for c in CLAUSE_SPLIT.split(text) if c and ACTION.search(c)]) <= 1
    if prior_failures == 0 and single:
        for build in DETERMINISTIC:
            result = build(text, facts)
            if result is not None:
                return result

    category = _category(text)
    reasons: list[str] = []
    features: dict[str, Any] = {}
    score = 0.0

    tracks = resolve_tracks(text, facts)
    features["tracks_named"] = len(tracks)
    if len(tracks) >= 3:
        score += 2
        reasons.append(f"involves {len(tracks)} tracks")
    elif len(tracks) == 2:
        score += 1
        reasons.append("involves two tracks")

    clauses = [c for c in CLAUSE_SPLIT.split(text) if c and ACTION.search(c)]
    features["action_clauses"] = len(clauses)
    if len(clauses) >= 3:
        score += 2
        reasons.append(f"{len(clauses)} separate operations")
    elif len(clauses) == 2:
        score += 1
        reasons.append("two operations")
    if re.search(r"\b(then|after|before|once|until)\b", text):
        score += 1
        reasons.append("steps depend on each other")

    marker_points = 0
    for pattern, points, reason in COMPLEX_MARKERS:
        if pattern.search(text):
            marker_points += points
            reasons.append(reason)
    score += min(marker_points, 6)

    subjective = sorted(set(SUBJECTIVE.findall(text)))
    features["subjective_terms"] = subjective
    if subjective:
        score += min(len(subjective), 2) * 0.5
        reasons.append(f"subjective goal ({', '.join(subjective[:3])})")

    if SIMPLE_MARKERS.search(text):
        score -= 1
        reasons.append("asked for something basic")
    if category in ("analysis", "explanation") and not marker_points:
        score -= 1
    if prior_failures:
        score += min(prior_failures * 2, 4)
        reasons.append(f"{prior_failures} earlier failed attempt(s)")
    if len(text) > 600:
        score += 1
        reasons.append("long request")

    complexity: Complexity
    if score >= 4:
        complexity = "complex"
    elif score >= 2:
        complexity = "moderate"
    else:
        complexity = "simple"
    features["borderline"] = 3 <= score < 5

    required = [name for name, pattern in ANALYSIS_TERMS.items() if pattern.search(text)]
    if category in ("mixing", "mastering") and "loudness" not in required:
        required.append("loudness")
    return Classified(
        classification=TaskClassification(
            category=category,
            complexity=complexity,
            intent=f"{category}_request",
            deterministic=False,
            needs_mutation=category in ("mixing", "mastering", "export"),
            affected_track_ids=[t.id for t in tracks],
            required_analysis=required,
            score=round(score, 2),
            reasons=reasons or ["no complexity signals"],
            features=features,
        )
    )


# Optional local re-check of borderline scores

CLASSIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "complexity": {"type": "string", "enum": ["simple", "moderate", "complex"]},
        "reason": {"type": "string"},
    },
    "required": ["complexity", "reason"],
    "additionalProperties": False,
}

CLASSIFY_SYSTEM = (
    "You rate how hard an audio mixing or mastering request is for a small local model. "
    "complex: several tracks with interacting changes, conflicting goals, reference "
    "matching, or diagnosing failures. moderate: a few related changes. simple: one clear "
    'change or an explanation. Answer only JSON: {"complexity": ..., "reason": ...}.'
)
