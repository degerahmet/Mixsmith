"""Ableton Live sets (.als): gzipped XML. Positions are in beats.

The format is not documented by Ableton. This reads the parts of Live 10 to 12 sets whose
meaning is well known, and reports everything else.
"""

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Literal

from app.importers import safe
from app.importers.model import (
    Clip,
    Finding,
    Plugin,
    ProjectImportError,
    SourceProject,
    SourceTrack,
)
from app.importers.units import TempoMap, TempoPoint, clamp, gain_to_db, number

MAX_LOOPS = 10_000
_ENVELOPES = "AutomationEnvelopes/Envelopes/AutomationEnvelope"
_KINDS: dict[str, Literal["audio", "group", "return", "instrument"]] = {
    "AudioTrack": "audio",
    "MidiTrack": "instrument",
    "GroupTrack": "group",
    "ReturnTrack": "return",
}
_PLUGINS = {
    "PluginDevice": "VST",
    "AuPluginDevice": "AU",
    "MxDeviceAudioEffect": "Max for Live",
    "MxDeviceInstrument": "Max for Live",
    "MxDeviceMidiEffect": "Max for Live",
}


def _value(element: ET.Element | None, path: str = "", default: str = "") -> str:
    found = element.find(path) if element is not None and path else element
    return found.get("Value", default) if found is not None else default


def _is_true(element: ET.Element | None, path: str, default: bool = False) -> bool:
    return _value(element, path, "true" if default else "false") == "true"


class _Reader:
    def __init__(self, root: ET.Element, live_set: ET.Element) -> None:
        self.live_set = live_set
        self.project = SourceProject(
            format="ableton",
            application="Ableton Live",
            version=(root.get("Creator") or "").replace("Ableton Live", "").strip() or None,
            pan_law="constant_power",
        )
        # Live 12 renamed the master track.
        self.master = live_set.find("MainTrack")
        if self.master is None:
            self.master = live_set.find("MasterTrack")

    def note(
        self,
        level: Literal["kept", "changed", "lost"],
        area: Literal["clips", "effects", "automation", "timing", "tracks"],
        message: str,
        track: str | None = None,
    ) -> None:
        finding = Finding(level=level, area=area, message=message, track=track)
        if finding not in self.project.findings:
            self.project.findings.append(finding)

    def read(self) -> SourceProject:
        self._tempo()
        if self.master is not None:
            mixer = self.master.find("DeviceChain/Mixer")
            self.project.master_gain_db = gain_to_db(number(_value(mixer, "Volume/Manual"), 1.0))
            self.project.master_plugins = self._devices(self.master)
        tracks = self.live_set.find("Tracks")
        children = list(tracks) if tracks is not None else []
        returns = [t for t in children if t.tag == "ReturnTrack"]
        self.returns = [_value(t, "Name/EffectiveName", "Return") for t in returns]
        for element in children:
            if element.tag in _KINDS:
                self._track(element)
        return self.project

    def _tempo(self) -> None:
        tempo = self.master.find("DeviceChain/Mixer/Tempo") if self.master is not None else None
        bpm = number(_value(tempo, "Manual"), 120.0)
        points: list[TempoPoint] = []
        target = tempo.find("AutomationTarget") if tempo is not None else None
        if self.master is not None and target is not None:
            for envelope in self.master.iterfind(_ENVELOPES):
                if _value(envelope, "EnvelopeTarget/PointeeId") == target.get("Id"):
                    points = [
                        TempoPoint(number(e.get("Time")), number(e.get("Value"), bpm), True)
                        for e in envelope.iterfind("Automation/Events/FloatEvent")
                    ]
        self.tempo = TempoMap(points, bpm)
        self.project.tempo = self.tempo.points[0].bpm
        if self.tempo.changes:
            self.note("changed", "timing", "Tempo changes were used to place the clips.")

    def _devices(self, track: ET.Element) -> list[Plugin]:
        found: list[Plugin] = []
        for chain in ("DeviceChain/DeviceChain/Devices", "DeviceChain/Devices"):
            for device in track.iterfind(f"{chain}/*"):
                name = ""
                for path in (
                    "PluginDesc/VstPluginInfo/PlugName",
                    "PluginDesc/Vst3PluginInfo/Name",
                    "PluginDesc/AuPluginInfo/Name",
                    "UserName",
                ):
                    name = name or _value(device, path)
                found.append(
                    Plugin(
                        name=(name or device.tag)[:200],
                        format=_PLUGINS.get(device.tag, "Ableton"),
                        enabled=_is_true(device, "On/Manual", True),
                    )
                )
        return found

    def _track(self, element: ET.Element) -> None:
        mixer = element.find("DeviceChain/Mixer")
        name = _value(element, "Name/UserName") or _value(element, "Name/EffectiveName")
        parent = _value(element, "TrackGroupId", "-1")
        track = SourceTrack(
            key=element.get("Id") or f"track-{len(self.project.tracks)}",
            name=(name or f"Track {len(self.project.tracks) + 1}")[:200],
            kind=_KINDS[element.tag],
            parent=parent if parent not in ("-1", "") else None,
            gain_db=gain_to_db(number(_value(mixer, "Volume/Manual"), 1.0)),
            pan=clamp(number(_value(mixer, "Pan/Manual"), 0.0), -1.0, 1.0),
            mute=not _is_true(mixer, "Speaker/Manual", True),
            solo=_is_true(mixer, "SoloSink"),
            plugins=self._devices(element),
        )
        for index, send in enumerate(
            mixer.iterfind("Sends/TrackSendHolder") if mixer is not None else ()
        ):
            # The lowest position of a send knob is about -70 dB, which means off.
            if number(_value(send, "Send/Manual")) > 0.0004 and index < len(self.returns):
                track.sends.append(f"to {self.returns[index]}")
        # Every envelope holds one point when nothing is automated.
        moving = [
            envelope
            for envelope in element.iterfind(_ENVELOPES)
            if len(envelope.findall("Automation/Events/*")) > 1
        ]
        if moving:
            track.automation.append(f"{len(moving)} settings")
        sequencer = element.find("DeviceChain/MainSequencer")
        if sequencer is not None:
            for clip in sequencer.iterfind("Sample/ArrangerAutomation/Events/AudioClip"):
                self._clip(clip, track)
            if any(True for _ in sequencer.iterfind("ClipSlotList/ClipSlot/ClipSlot/Value/*")):
                self.note("lost", "clips", "Session View clips are not carried over.", track.name)
        self.project.tracks.append(track)

    def _clip(self, clip: ET.Element, track: SourceTrack) -> None:
        if _is_true(clip, "Disabled"):
            self.note("changed", "clips", "A deactivated clip was left out.", track.name)
            return
        reference = clip.find("SampleRef/FileRef")
        asset = _value(reference, "RelativePath") or _value(reference, "Path")
        if not asset:
            asset = _value(reference, "Name")
        begin = number(_value(clip, "CurrentStart"), number(clip.get("Time")))
        end = number(_value(clip, "CurrentEnd"), begin)
        if not asset or end - begin <= 0:
            return
        loop = clip.find("Loop")
        loop_on = _is_true(loop, "LoopOn")
        loop_start = number(_value(loop, "LoopStart"))
        loop_end = number(_value(loop, "LoopEnd"))
        content = loop_start + number(_value(loop, "StartRelative"))
        warped = _is_true(clip, "IsWarped")
        gain = gain_to_db(number(_value(clip, "SampleVolume"), 1.0))
        pitch = number(_value(clip, "PitchCoarse")) + number(_value(clip, "PitchFine")) / 100

        if any(True for _ in clip.iterfind("Envelopes/Envelopes/ClipEnvelope")):
            self.note("lost", "automation", "Clip envelopes are not carried over.", track.name)
        start_seconds, end_seconds = self.tempo.seconds(begin), self.tempo.seconds(end)
        fade_in, fade_out = 0.0, 0.0
        if _is_true(clip, "Fade"):
            beat = 60 / (self.project.tempo or 120)
            fade_in = number(_value(clip, "Fades/FadeInLength")) * beat
            fade_out = number(_value(clip, "Fades/FadeOutLength")) * beat

        pieces: list[tuple[float, float, float, float]] = []
        if not warped:
            # An unwarped clip measures its content in seconds and has no loop.
            rate = 2 ** (pitch / 12)
            pieces.append((start_seconds, end_seconds, max(0.0, content), rate))
        else:
            markers = sorted(
                {
                    (number(m.get("BeatTime")), number(m.get("SecTime")))
                    for m in clip.iterfind("WarpMarkers/WarpMarker")
                }
            )
            if len(markers) < 2:
                self.note("lost", "clips", "A warped clip has no markers.", track.name)
                return
            position = begin
            for _ in range(MAX_LOOPS):
                stop = end
                if loop_on and content < loop_end and loop_end > loop_start:
                    stop = min(end, position + loop_end - content)
                pieces.extend(self._warped(position, stop, content, markers))
                if stop >= end - 1e-9:
                    break
                position, content = stop, loop_start
        for index, (first, last, source, rate) in enumerate(pieces):
            if last - first < 1e-6:
                continue
            track.clips.append(
                Clip(
                    asset=asset,
                    start=first,
                    length=last - first,
                    source_start=source,
                    gain_db=gain,
                    fade_in=fade_in if index == 0 else 0.0,
                    fade_out=fade_out if index == len(pieces) - 1 else 0.0,
                    rate=1.0 if abs(rate - 1) < 1e-4 else rate,
                    keep_pitch=warped,
                    pitch_semitones=pitch if warped else 0.0,
                )
            )

    def _warped(
        self, position: float, stop: float, content: float, markers: list[tuple[float, float]]
    ) -> list[tuple[float, float, float, float]]:
        """Pieces (start, end, source start, rate) between warp markers, in seconds."""
        pieces: list[tuple[float, float, float, float]] = []
        last_content = content + stop - position
        for index in range(len(markers) - 1):
            (b0, s0), (b1, s1) = markers[index], markers[index + 1]
            if s1 - s0 <= 0:
                continue
            low = content if index == 0 else max(b0, content)
            high = last_content if index == len(markers) - 2 else min(b1, last_content)
            if high - low <= 1e-9:
                continue
            per_beat = (s1 - s0) / (b1 - b0)
            source = s0 + (low - b0) * per_beat
            if source < 0:
                low -= source / per_beat
                source = 0.0
                if high - low <= 1e-9:
                    continue
            first = self.tempo.seconds(position + low - content)
            last = self.tempo.seconds(position + high - content)
            pieces.append((first, last, source, (high - low) * per_beat / (last - first)))
        return pieces


def read(path: Path) -> SourceProject:
    root = safe.parse_xml(safe.read_gzip(path))
    live_set = root.find("LiveSet") if root.tag == "Ableton" else None
    if live_set is None:
        raise ProjectImportError("This is not an Ableton Live set")
    return _Reader(root, live_set).read()
