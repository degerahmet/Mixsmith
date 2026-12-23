"""DAWproject files (.dawproject): a ZIP with project.xml, an open exchange format.

Written against version 1.0 of the published schema (github.com/bitwig/dawproject, MIT).
"""

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.audio.effects import EQBand, HighPassEffect, LowPassEffect, ParametricEQEffect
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

PROJECT_FILE = "project.xml"
MAX_LOOPS = 10_000
_PLUGIN_FORMATS = {
    "Vst2Plugin": "VST2",
    "Vst3Plugin": "VST3",
    "ClapPlugin": "CLAP",
    "AuPlugin": "AU",
}
_EQ_KINDS: dict[str, Literal["peak", "low_shelf", "high_shelf"]] = {
    "bell": "peak",
    "lowShelf": "low_shelf",
    "highShelf": "high_shelf",
}


@dataclass(frozen=True)
class _Window:
    """The part of the timeline a clip can show, and how its content time maps to it."""

    # Timeline seconds between which something is heard.
    start: float
    end: float
    # Timeline position, in the units of ``beats``, of content time zero.
    origin: float
    beats: bool
    gain_db: float = 0.0
    fade_in: float = 0.0
    fade_out: float = 0.0


def _level_db(element: ET.Element | None) -> float:
    if element is None or element.get("value") is None:
        return 0.0
    value = number(element.get("value"), 1.0)
    return clamp(value, -96.0, 24.0) if element.get("unit") == "decibel" else gain_to_db(value)


def _pan(element: ET.Element | None) -> float:
    if element is None or element.get("value") is None:
        return 0.0
    value = number(element.get("value"), 0.5)
    # "normalized" runs from 0 to 1 with 0.5 in the middle; "linear" from -1 to 1.
    return clamp(value * 2 - 1 if element.get("unit") == "normalized" else value, -1.0, 1.0)


def _is_true(element: ET.Element | None, default: bool = False) -> bool:
    value = element.get("value") if element is not None else None
    return default if value is None else value in ("true", "1")


def _equalizer(device: ET.Element) -> list[HighPassEffect | LowPassEffect | ParametricEQEffect]:
    """The equalizer as Mixsmith effects, or nothing when a band has no counterpart."""
    bands: list[EQBand] = []
    filters: list[HighPassEffect | LowPassEffect] = []
    if _level_db(device.find("InputGain")) or _level_db(device.find("OutputGain")):
        return []
    for band in device.findall("Band"):
        if not _is_true(band.find("Enabled"), True):
            continue
        frequency = band.find("Freq")
        hz = number(frequency.get("value") if frequency is not None else None)
        if frequency is None or frequency.get("unit") != "hertz" or not 20 <= hz <= 20_000:
            return []
        kind = band.get("type", "")
        q_element = band.find("Q")
        q = number(q_element.get("value") if q_element is not None else None, 0.707)
        if kind in _EQ_KINDS:
            gain = _level_db(band.find("Gain"))
            if not -24 <= gain <= 24 or not 0.1 <= q <= 18:
                return []
            bands.append(EQBand(kind=_EQ_KINDS[kind], frequency_hz=hz, gain_db=gain, q=q))
        elif kind in ("highPass", "lowPass") and band.get("order") in ("1", "2", "4", "8"):
            slope = {"1": 6, "2": 12, "4": 24, "8": 48}[band.get("order", "")]
            effect = HighPassEffect if kind == "highPass" else LowPassEffect
            filters.append(
                effect.model_validate({"frequency_hz": hz, "slope_db_per_octave": slope})
            )
        else:
            return []
    equalizer = [ParametricEQEffect(bands=bands)] if bands else []
    return [*filters, *equalizer]


class _Reader:
    def __init__(self, root: ET.Element) -> None:
        application = root.find("Application")
        self.root = root
        self.project = SourceProject(
            format="dawproject",
            application=(application.get("name") if application is not None else None)
            or "DAWproject",
            version=application.get("version") if application is not None else None,
        )
        self.channels: dict[str, str] = {}

    def note(
        self,
        level: Literal["kept", "changed", "lost"],
        area: Literal["audio", "clips", "effects", "routing", "automation", "timing", "tracks"],
        message: str,
        track: str | None = None,
    ) -> None:
        finding = Finding(level=level, area=area, message=message, track=track)
        if finding not in self.project.findings:
            self.project.findings.append(finding)

    def read(self) -> SourceProject:
        self._tempo()
        for track in self.root.findall("Structure/Track"):
            self._track(track, None)
        by_id = {track.key: track for track in self.project.tracks}
        self._name_sends()
        arrangement = self.root.find("Arrangement")
        lanes = arrangement.find("Lanes") if arrangement is not None else None
        if lanes is not None:
            self._lanes(lanes, None, True, by_id)
        if self.root.findall("Scenes/*"):
            self.note("lost", "clips", "Clip launcher scenes are not carried over.")
        return self.project

    def _tempo(self) -> None:
        transport = self.root.find("Transport")
        tempo = transport.find("Tempo") if transport is not None else None
        signature = transport.find("TimeSignature") if transport is not None else None
        bpm = number(tempo.get("value") if tempo is not None else None, 120.0)
        self.project.tempo = bpm
        if signature is not None:
            self.project.time_signature = (
                f"{signature.get('numerator', '4')}/{signature.get('denominator', '4')}"
            )
        points = self.root.find("Arrangement/TempoAutomation")
        changes = [
            TempoPoint(
                number(point.get("time")),
                number(point.get("value"), bpm),
                point.get("interpolation") == "linear",
            )
            for point in self.root.findall("Arrangement/TempoAutomation/RealPoint")
        ]
        if points is not None and points.get("timeUnit") == "seconds" and len(changes) > 1:
            self.note("lost", "timing", "Tempo changes given in seconds are not supported.")
            changes = changes[:1]
        self.tempo = TempoMap(changes, bpm)
        if self.tempo.changes:
            self.note("changed", "timing", "Tempo changes were used to place the clips.")

    def _device(self, device: ET.Element, track: SourceTrack | None) -> Plugin:
        name = device.get("deviceName") or device.get("name") or device.tag
        plugin = Plugin(
            name=name[:200],
            format=_PLUGIN_FORMATS.get(device.tag, "built-in"),
            vendor=device.get("deviceVendor"),
            enabled=_is_true(device.find("Enabled"), True),
        )
        for setting in device:
            if setting.get("value") is not None and setting.tag != "Enabled":
                value = setting.get("value", "")
                plugin.parameters[setting.tag] = (
                    value == "true" if value in ("true", "false") else number(value)
                )
        if device.tag == "Equalizer":
            effects = _equalizer(device)
            if effects:
                plugin.mapped = True
                target = track.effects if track else self.project.master_effects
                for effect in effects:
                    effect.enabled = plugin.enabled
                    target.append(effect)
        return plugin

    def _track(self, element: ET.Element, parent: str | None) -> None:
        channel = element.find("Channel")
        content = (element.get("contentType") or "").split()
        name = (element.get("name") or f"Track {len(self.project.tracks) + 1}")[:200]
        devices = channel.findall("Devices/*") if channel is not None else []
        if channel is not None and channel.get("role") == "master":
            self.project.master_gain_db = _level_db(channel.find("Volume"))
            self.project.master_plugins = [self._device(d, None) for d in devices]
            return
        role = channel.get("role") if channel is not None else None
        nested = element.findall("Track")
        track = SourceTrack(
            key=element.get("id") or f"track-{len(self.project.tracks)}",
            name=name,
            kind="group"
            if nested or "tracks" in content
            else "return"
            if role == "effect"
            else "instrument"
            if content == ["notes"]
            else "audio",
            parent=parent,
        )
        if channel is not None:
            self.channels[channel.get("id") or ""] = name
            track.gain_db = _level_db(channel.find("Volume"))
            track.pan = _pan(channel.find("Pan"))
            track.mute = _is_true(channel.find("Mute"))
            track.solo = channel.get("solo") in ("true", "1")
            track.plugins = [self._device(device, track) for device in devices]
            for send in channel.findall("Sends/Send"):
                if _is_true(send.find("Enable"), True) and _level_db(send.find("Volume")) > -90:
                    track.sends.append(send.get("destination") or "")
        self.project.tracks.append(track)
        for child in nested:
            self._track(child, track.key)

    def _name_sends(self) -> None:
        for track in self.project.tracks:
            track.sends = [f"to {self.channels.get(send, 'another track')}" for send in track.sends]

    def _lanes(
        self,
        element: ET.Element,
        track: SourceTrack | None,
        beats: bool,
        by_id: dict[str, SourceTrack],
    ) -> None:
        beats = _in_beats(element.get("timeUnit"), beats)
        track = by_id.get(element.get("track") or "", track)
        for child in element:
            if child.tag == "Lanes":
                self._lanes(child, track, beats, by_id)
            elif child.tag == "Clips":
                target = by_id.get(child.get("track") or "", track)
                if target is not None:
                    unit = _in_beats(child.get("timeUnit"), beats)
                    everything = _Window(0.0, float("inf"), 0.0, unit)
                    self._clips(child, target, everything, 0)
            elif child.tag == "Points":
                self._automation(child, by_id.get(child.get("track") or "", track))

    def _automation(self, points: ET.Element, track: SourceTrack | None) -> None:
        if len(points.findall("*")) > 1:
            name = track.name if track else None
            self.note("lost", "automation", "Automation is not carried over.", name)

    def _time(self, value: float, beats: bool) -> float:
        return self.tempo.seconds(value) if beats else value

    def _clips(self, element: ET.Element, track: SourceTrack, window: _Window, depth: int) -> None:
        if depth > 8:
            raise ProjectImportError("Clips are nested too deeply")
        beats = _in_beats(element.get("timeUnit"), window.beats)
        if beats != window.beats and window.origin != 0:
            self.note("lost", "clips", "A clip mixing beats and seconds was left out.", track.name)
            return
        for clip in element.findall("Clip"):
            if clip.get("enable") == "false":
                self.note("changed", "clips", "A disabled clip was left out.", track.name)
                continue
            for part in self._windows(clip, window, beats):
                self._content(clip, track, part, depth)

    def _windows(self, clip: ET.Element, outer: _Window, beats: bool) -> Iterator[_Window]:
        """Where the clip's content is heard: one window, or one for each round of a loop."""
        at = outer.origin + number(clip.get("time"))
        start = self._time(at, beats)
        if clip.get("duration") is not None:
            end = self._time(at + number(clip.get("duration")), beats)
        else:
            end = outer.end
        content_beats = _in_beats(clip.get("contentTimeUnit"), beats)
        play_start = number(clip.get("playStart"))
        # Content time is measured from here on the timeline, in the content's own unit.
        base = at if content_beats == beats else start
        if content_beats and not beats:
            self.note("lost", "clips", "A clip with beats inside seconds was left out.")
            return
        fades = _in_beats(clip.get("fadeTimeUnit"), beats)
        fade_in = number(clip.get("fadeInTime"))
        fade_out = number(clip.get("fadeOutTime"))
        if fades:
            fade_in = self.tempo.seconds(at + fade_in) - start
            fade_out = fade_out * 60 / (self.project.tempo or 120)
        loop_start = number(clip.get("loopStart"), 0.0)
        loop_end = number(clip.get("loopEnd"), 0.0)
        looping = clip.get("loopEnd") is not None and loop_end - loop_start > 1e-6

        position = base
        content = play_start
        for _ in range(MAX_LOOPS):
            stop = end
            following = position + (loop_end - content)
            if looping and content < loop_end:
                stop = min(end, self._time(following, content_beats))
            first, last = self._time(position, content_beats), stop
            if first >= end - 1e-9 or first >= outer.end:
                return
            yield _Window(
                start=max(first, outer.start),
                end=min(last, outer.end),
                origin=position - content,
                beats=content_beats,
                gain_db=outer.gain_db,
                fade_in=fade_in if position == base else 0.0,
                fade_out=fade_out if last >= end - 1e-9 else 0.0,
            )
            if stop >= end - 1e-9:
                return
            position, content = following, loop_start
        self.note("lost", "clips", "A loop repeats too often; the rest was left out.")

    def _content(self, clip: ET.Element, track: SourceTrack, window: _Window, depth: int) -> None:
        for child in clip:
            if child.tag == "Clips":
                self._clips(child, track, window, depth + 1)
            elif child.tag == "Audio":
                self._audio(child, track, window, [])
            elif child.tag == "Warps":
                audio = child.find("Audio")
                points = [
                    (number(warp.get("time")), number(warp.get("contentTime")))
                    for warp in child.findall("Warp")
                ]
                if _in_beats(child.get("contentTimeUnit"), False):
                    self.note("lost", "timing", "Warps in beats are not supported.", track.name)
                    points = []
                if audio is not None:
                    self._audio(audio, track, window, sorted(points))
            elif child.tag == "Lanes":
                for lane in child:
                    if lane.tag == "Clips":
                        self._clips(lane, track, window, depth + 1)
                    elif lane.tag == "Points":
                        self._automation(lane, track)
                    elif lane.tag == "Notes":
                        self._notes(track)
            elif child.tag == "Notes":
                self._notes(track)

    def _notes(self, track: SourceTrack) -> None:
        self.note("lost", "clips", "Notes have no audio. Render them to a stem.", track.name)

    def _audio(
        self,
        audio: ET.Element,
        track: SourceTrack,
        window: _Window,
        warps: list[tuple[float, float]],
    ) -> None:
        file = audio.find("File")
        path = file.get("path") if file is not None else None
        if not path:
            return
        if len(warps) < 2:
            # Not warped: audio time is content time.
            origin = self._time(window.origin, window.beats)
            self._add(track, path, window, window.start, window.end, window.start - origin, 1.0)
            return
        for index in range(len(warps) - 1):
            (t0, s0), (t1, s1) = warps[index], warps[index + 1]
            first = self._time(window.origin + t0, window.beats)
            last = self._time(window.origin + t1, window.beats)
            if last - first < 1e-6 or s1 - s0 <= 0:
                continue
            rate = (s1 - s0) / (last - first)
            # The first and last segments continue beyond their markers.
            start = window.start if index == 0 else max(first, window.start)
            end = window.end if index == len(warps) - 2 else min(last, window.end)
            source = s0 + (start - first) * rate
            if source < 0:
                start -= source / rate
                source = 0.0
            self._add(track, path, window, start, end, source, rate)

    def _add(
        self,
        track: SourceTrack,
        path: str,
        window: _Window,
        start: float,
        end: float,
        source: float,
        rate: float,
    ) -> None:
        if end - start < 1e-6:
            return
        if end == float("inf"):
            # No length anywhere: play the file to its end, limited by the file itself.
            end = start + 4 * 3600
        if source < 0:
            start, source = start - source / rate, 0.0
        if abs(rate - 1) < 1e-4:
            rate = 1.0
        if track.kind == "instrument":
            track.kind = "audio"
        track.clips.append(
            Clip(
                asset=path,
                start=start,
                length=end - start,
                source_start=source,
                gain_db=window.gain_db,
                fade_in=window.fade_in if start <= window.start + 1e-6 else 0.0,
                fade_out=window.fade_out if end >= window.end - 1e-6 else 0.0,
                rate=rate,
            )
        )


def _in_beats(unit: str | None, inherited: bool) -> bool:
    return inherited if unit is None else unit == "beats"


def read(path: Path) -> SourceProject:
    """Read the project.xml of an unpacked .dawproject."""
    root = safe.parse_xml(safe.read_plain(path))
    if root.tag != "Project":
        raise ProjectImportError("This is not a DAWproject file")
    return _Reader(root).read()
