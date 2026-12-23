"""Rendering a track's clips into one stem that starts at the first clip."""

from collections.abc import Callable, Sequence

import numpy as np
from pedalboard import time_stretch

from app.audio import dsp
from app.audio.types import AudioBuffer, as_buffer
from app.importers.model import Clip

# Returns the decoded audio of a clip's file, and its sample rate.
Source = Callable[[str], tuple[AudioBuffer, int]]


def _cut(audio: AudioBuffer, start: int, count: int, loop: tuple[int, int] | None) -> AudioBuffer:
    """``count`` frames from ``start``, repeating the loop once its end is reached."""
    if loop is None or start + count <= loop[1]:
        return audio[:, start : start + count]
    first = audio[:, start : loop[1]]
    body = audio[:, loop[0] : loop[1]]
    if body.shape[1] == 0:
        return first
    repeats = -(-(count - first.shape[1]) // body.shape[1])
    return np.concatenate([first, *[body] * repeats], axis=1)[:, :count]


def _clip_audio(clip: Clip, audio: AudioBuffer, source_rate: int, rate: int) -> AudioBuffer:
    frames = round(clip.length * rate)
    start = round(clip.source_start * source_rate)
    count = round(clip.length * clip.rate * source_rate)
    loop = None
    if clip.loop_start is not None:
        end = audio.shape[1] if clip.loop_end is None else round(clip.loop_end * source_rate)
        loop = (round(clip.loop_start * source_rate), min(end, audio.shape[1]))
    part = as_buffer(_cut(audio, start, count, loop))
    if part.shape[1] == 0:
        return np.zeros((audio.shape[0], frames), dtype=np.float32)
    if clip.keep_pitch and (clip.rate != 1.0 or clip.pitch_semitones):
        part = as_buffer(
            time_stretch(
                part,
                source_rate,
                stretch_factor=clip.rate,
                pitch_shift_in_semitones=clip.pitch_semitones,
            )
        )
    elif clip.rate != 1.0:
        # Like a tape: faster is also higher.
        places = np.arange(round(part.shape[1] / clip.rate)) * clip.rate
        known = np.arange(part.shape[1])
        part = as_buffer(np.stack([np.interp(places, known, channel) for channel in part]))
    part = dsp.resample(part, source_rate, rate)
    if part.shape[1] < frames:
        part = as_buffer(np.pad(part, ((0, 0), (0, frames - part.shape[1]))))
    part = np.array(part[:, :frames], dtype=np.float32)
    if clip.gain_db:
        part *= np.float32(10 ** (clip.gain_db / 20))
    fade_in = min(frames, round(clip.fade_in * rate))
    fade_out = min(frames, round(clip.fade_out * rate))
    if fade_in > 0:
        part[:, :fade_in] *= np.linspace(0, 1, fade_in, endpoint=False, dtype=np.float32)
    if fade_out > 0:
        part[:, -fade_out:] *= np.linspace(1, 0, fade_out, dtype=np.float32)
    return part


def render(clips: Sequence[Clip], source: Source, rate: int) -> tuple[AudioBuffer, float]:
    """Mix clips into one buffer. Returns the audio and where it starts, in seconds."""
    first = min(round(clip.start * rate) for clip in clips)
    last = max(round(clip.start * rate) + round(clip.length * rate) for clip in clips)
    out = np.zeros((1, last - first), dtype=np.float32)
    # Clips of one file follow each other, so that it is decoded once.
    for clip in sorted(clips, key=lambda item: item.asset):
        audio, source_rate = source(clip.asset)
        if audio.shape[0] > 2:
            audio = dsp.to_channels(audio, 2)
        part = _clip_audio(clip, audio, source_rate, rate)
        if part.shape[0] > out.shape[0]:
            out = np.repeat(out, 2, axis=0)
        at = round(clip.start * rate) - first
        out[:, at : at + part.shape[1]] += part
    return as_buffer(out), first / rate
