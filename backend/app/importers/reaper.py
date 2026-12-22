"""REAPER projects (.rpp): a nested text format. Positions are in seconds."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from app.importers.model import (
    Clip,
    Finding,
    Plugin,
    ProjectImportError,
    SourceProject,
    SourceTrack,
)
from app.importers.units import clamp, gain_to_db, number

MAX_BYTES = 64 * (1 << 20)
MAX_DEPTH = 64
_PLUGIN_CHUNKS = {"VST", "AU", "JS", "DX", "CLAP", "LV2", "VIDEO_EFFECT"}
_AUDIO_SOURCES = {"WAVE", "MP3", "FLAC", "AIFF", "VORBIS", "OPUS", "WAVPACK"}
_ENVELOPES = {
    "VOLENV": "volume",
    "VOLENV2": "volume",
    "PANENV": "pan",
    "PANENV2": "pan",
    "WIDTHENV": "width",
    "WIDTHENV2": "width",
    "MUTEENV": "mute",
}


@dataclass
class _Chunk:
    name: str
    args: list[str]
    items: list["str | _Chunk"] = field(default_factory=list)

    def chunks(self, name: str) -> Iterator["_Chunk"]:
        return (item for item in self.items if isinstance(item, _Chunk) and item.name == name)

    def value(self, name: str) -> list[str] | None:
        """Arguments of the first line with this name."""
        for item in self.items:
            if isinstance(item, str) and item.split(" ", 1)[0] == name:
                return _words(item)[1:]
        return None


def _words(line: str) -> list[str]:
    """Split a line at spaces, keeping text quoted with ", ', or ` together."""
    words: list[str] = []
    index = 0
    while index < len(line):
        if line[index] == " ":
            index += 1
            continue
        if line[index] in "\"'`":
            end = line.find(line[index], index + 1)
            end = len(line) if end < 0 else end
            words.append(line[index + 1 : end])
        else:
            end = line.find(" ", index)
            end = len(line) if end < 0 else end
            words.append(line[index:end])
        index = end + 1
    return words


def _parse(path: Path) -> _Chunk:
    if path.stat().st_size > MAX_BYTES:
        raise ProjectImportError("The REAPER project is larger than 64 MB")
    root: _Chunk | None = None
    stack: list[_Chunk] = []
    with path.open("r", encoding="utf-8", errors="replace") as lines:
        for raw in lines:
            line = raw.strip()
            if not line:
                continue
            if line.startswith("<"):
                words = _words(line[1:]) or [""]
                chunk = _Chunk(words[0], words[1:])
                if root is None:
                    if chunk.name != "REAPER_PROJECT":
                        break
                    root = chunk
                elif stack:
                    stack[-1].items.append(chunk)
                if len(stack) >= MAX_DEPTH:
                    raise ProjectImportError("The REAPER project is nested too deeply")
                stack.append(chunk)
            elif line == ">":
                if stack:
                    stack.pop()
            elif stack:
                stack[-1].items.append(line)
    if root is None:
        raise ProjectImportError("This is not a REAPER project")
    if stack:
        raise ProjectImportError("The REAPER project is incomplete: its end is missing")
    return root


def _at(values: list[str] | None, index: int, default: float = 0.0) -> float:
    return number(values[index], default) if values and len(values) > index else default


def _plugins(chain: _Chunk | None) -> list[Plugin]:
    found: list[Plugin] = []
    enabled = True
    for item in chain.items if chain else []:
        if isinstance(item, str):
            if item.startswith("BYPASS "):
                values = _words(item)[1:]
                enabled = _at(values, 0) == 0 and _at(values, 1) == 0
        elif item.name in _PLUGIN_CHUNKS:
            title = item.args[0] if item.args else item.name
            kind, _, rest = title.partition(": ")
            found.append(
                Plugin(name=(rest or title)[:200], format=kind if rest else item.name)
                if item.name != "JS"
                else Plugin(name=title[:200], format="JS")
            )
            found[-1].enabled = enabled
            enabled = True
    return found


@dataclass
class _Take:
    selected: bool = False
    gain: float = 1.0
    pan: float = 0.0
    offset: float = 0.0
    rate: float = 1.0
    keep_pitch: bool = True
    pitch: float = 0.0
    channel_mode: int = 0
    source: _Chunk | None = None


def _takes(item: _Chunk) -> list[_Take]:
    takes = [_Take()]
    for entry in item.items:
        take = takes[-1]
        if isinstance(entry, _Chunk):
            if entry.name == "SOURCE":
                take.source = entry
            continue
        words = _words(entry)
        values = words[1:]
        match words[0]:
            case "TAKE":
                takes.append(_Take(selected="SEL" in values))
            case "VOLPAN" if len(takes) == 1:
                take.pan, take.gain = _at(values, 1), _at(values, 2, 1.0)
            case "TAKEVOLPAN":
                take.pan, take.gain = _at(values, 0), _at(values, 1, 1.0)
            case "SOFFS":
                take.offset = _at(values, 0)
            case "PLAYRATE":
                take.rate = clamp(_at(values, 0, 1.0), 0.05, 20.0)
                take.keep_pitch = _at(values, 1, 1.0) != 0
                take.pitch = clamp(_at(values, 2), -48.0, 48.0)
            case "CHANMODE":
                take.channel_mode = int(_at(values, 0))
    return takes


def _clip(item: _Chunk, track: SourceTrack, project: SourceProject) -> Clip | None:
    def note(level: str, area: str, message: str) -> None:
        project.findings.append(
            Finding.model_validate(
                {"level": level, "area": area, "message": message, "track": track.name}
            )
        )

    if _at(item.value("MUTE"), 0) != 0:
        note("changed", "clips", "A muted item was left out.")
        return None
    takes = _takes(item)
    take = next((candidate for candidate in takes if candidate.selected), takes[0])
    if len(takes) > 1:
        note("lost", "clips", "Only the active take of an item is imported.")
    source = take.source
    offset = take.offset
    if source is not None and source.args and source.args[0] == "SECTION":
        if _at(source.value("MODE"), 0) not in (0.0, 1.0):
            note("lost", "clips", "A reversed item is not supported and was left out.")
            return None
        offset += _at(source.value("STARTPOS"), 0)
        source = next(source.chunks("SOURCE"), None)
    kind = source.args[0] if source is not None and source.args else ""
    if kind == "MIDI" or source is None:
        track.kind = "instrument" if not track.clips else track.kind
        note("lost", "clips", "MIDI and empty items have no audio. Render them to a stem.")
        return None
    file = source.value("FILE")
    if kind not in _AUDIO_SOURCES or not file or not file[0]:
        note("lost", "clips", f"An item of type {kind or 'unknown'} is not audio.")
        return None
    if take.pan:
        note("lost", "clips", "Pan of a single item is not carried over.")
    if take.gain < 0:
        note("lost", "clips", "Inverted polarity of an item is not carried over.")
    if take.channel_mode:
        note("lost", "clips", "A channel mode (such as reversed or mono) is not carried over.")
    if any(isinstance(entry, _Chunk) and entry.name.endswith("ENV") for entry in item.items):
        note("lost", "automation", "Take envelopes are not carried over.")
    if any(True for _ in item.chunks("TAKEFX")):
        note("lost", "effects", "Take effects are not carried over.")

    fades = [item.value("FADEIN"), item.value("FADEOUT")]
    lengths = [max(0.0, _at(fade, 1), _at(fade, 2)) for fade in fades]
    if any(
        length > 0.05 and _at(fade, 0) != 0 for fade, length in zip(fades, lengths, strict=True)
    ):
        note("changed", "clips", "Curved fades become straight fades.")
    loops = _at(item.value("LOOP"), 0) != 0
    return Clip(
        asset=file[0],
        start=_at(item.value("POSITION"), 0),
        length=max(0.0, _at(item.value("LENGTH"), 0)),
        source_start=max(0.0, offset),
        gain_db=clamp(
            gain_to_db(_at(item.value("VOLPAN"), 0, 1.0)) + gain_to_db(take.gain), -96, 24
        ),
        fade_in=lengths[0],
        fade_out=lengths[1],
        rate=take.rate,
        keep_pitch=take.keep_pitch,
        pitch_semitones=take.pitch,
        # Loops the whole file; the length of the file is known once it is found.
        loop_start=0.0 if loops else None,
    )


def read(path: Path) -> SourceProject:
    root = _parse(path)
    tempo = root.value("TEMPO")
    rate = root.value("SAMPLERATE")
    master = root.value("MASTER_VOLUME")
    project = SourceProject(
        format="reaper",
        application="REAPER",
        version=root.args[1] if len(root.args) > 1 else None,
        tempo=_at(tempo, 0) or None,
        time_signature=f"{tempo[1]}/{tempo[2]}" if tempo and len(tempo) > 2 else None,
        sample_rate=int(_at(rate, 0)) or None,
        master_gain_db=gain_to_db(_at(master, 0, 1.0)),
        master_plugins=_plugins(next(root.chunks("MASTERFXLIST"), None)),
    )
    if _at(master, 1):
        project.findings.append(
            Finding(level="lost", area="mixer", message="Master pan is not carried over.")
        )
    parents: list[str] = []
    chunks = list(root.chunks("TRACK"))
    names = [
        ((chunk.value("NAME") or [""])[0] or f"Track {index + 1}")[:200]
        for index, chunk in enumerate(chunks)
    ]
    for index, chunk in enumerate(chunks):
        volume = chunk.value("VOLPAN")
        states = chunk.value("MUTESOLO")
        folder = chunk.value("ISBUS")
        depth = int(_at(folder, 1))
        track = SourceTrack(
            key=str(index),
            name=names[index],
            kind="group" if depth > 0 else "audio",
            parent=parents[-1] if parents else None,
            gain_db=gain_to_db(_at(volume, 0, 1.0)),
            pan=clamp(_at(volume, 1), -1.0, 1.0),
            mute=_at(states, 0) != 0,
            solo=_at(states, 1) != 0,
            plugins=_plugins(next(chunk.chunks("FXCHAIN"), None)),
        )
        for item in chunk.items:
            if isinstance(item, _Chunk):
                if item.name in _ENVELOPES and _at(item.value("ACT"), 0) != 0:
                    track.automation.append(_ENVELOPES[item.name])
            elif item.startswith("AUXRECV "):
                sender = int(_at(_words(item)[1:], 0, -1))
                if 0 <= sender < len(names):
                    track.sends.append(f"from {names[sender]}")
        if _at(chunk.value("MAINSEND"), 0, 1.0) == 0:
            project.findings.append(
                Finding(
                    level="changed",
                    area="routing",
                    track=track.name,
                    message="It did not feed the master directly. In Mixsmith it does.",
                )
            )
        for item in chunk.chunks("ITEM"):
            clip = _clip(item, track, project)
            if clip is not None and clip.length > 0:
                track.clips.append(clip)
        project.tracks.append(track)
        if depth > 0:
            parents.append(track.key)
        elif depth < 0:
            del parents[depth:]
    return project
