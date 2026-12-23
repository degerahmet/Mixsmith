"""A short generated song: four stereo stems, synthesized here, so it is free to share.

Everything is deterministic: the same code always gives the same samples.
"""

from collections.abc import Callable

import numpy as np
from scipy import signal

from app.audio.types import AudioBuffer, as_buffer

RATE = 48_000
TEMPO = 96.0
BARS = 12
BEAT = 60.0 / TEMPO
# Root notes in Hz, one for each bar: A minor, F, C, G.
ROOTS = (55.0, 43.654, 65.406, 48.999)
CHORDS = ((0, 3, 7, 12), (0, 4, 7, 12), (0, 4, 7, 12), (0, 4, 7, 10))
# Lead melody as (beat in a four-bar phrase, length in beats, semitones above A3).
MELODY = (
    (0, 1.5, 7), (1.5, 0.5, 8), (2, 1.5, 7), (4, 1, 3), (5, 1, 5), (6, 1.75, 3),
    (8, 1.5, 3), (9.5, 0.5, 5), (10, 2, 7), (12, 1, 10), (13, 1, 8), (14, 1.75, 5),
)  # fmt: skip

Mono = np.ndarray


def _time(seconds: float) -> Mono:
    return np.arange(round(seconds * RATE)) / RATE


def _saw(hz: float, t: Mono, partials: int) -> Mono:
    """A band-limited sawtooth."""
    top = min(partials, int(RATE * 0.45 / hz))
    out = np.zeros_like(t)
    for k in range(1, top + 1):
        out += np.sin(2 * np.pi * hz * k * t) / k
    return np.asarray(out * (2 / np.pi))


def _add(target: AudioBuffer, start: float, left: Mono, right: Mono) -> None:
    first = round(start * RATE)
    count = min(left.size, target.shape[1] - first)
    if count > 0:
        target[0, first : first + count] += left[:count]
        target[1, first : first + count] += right[:count]


def _empty() -> np.ndarray:
    return np.zeros((2, round(BARS * 4 * BEAT * RATE) + RATE))


def _drums() -> AudioBuffer:
    rng = np.random.default_rng(1)
    out = _empty()
    t = _time(0.35)
    sweep = 2 * np.pi * np.cumsum(48 + 110 * np.exp(-t * 34)) / RATE
    kick = np.sin(sweep) * np.exp(-t * 11) * 0.6
    high = signal.butter(2, 1500, "highpass", fs=RATE, output="sos")
    noise = signal.sosfilt(high, rng.standard_normal((2, t.size)))
    snare = noise * np.exp(-t * 19) * 0.16 + np.sin(2 * np.pi * 185 * t) * np.exp(-t * 24) * 0.3
    top = signal.butter(4, 7500, "highpass", fs=RATE, output="sos")
    hat_noise = signal.sosfilt(top, rng.standard_normal((2, t.size)))
    for beat in range(BARS * 4):
        at = beat * BEAT
        if beat % 2 == 0 or beat % 8 == 5:
            _add(out, at, kick, kick)
        else:
            _add(out, at, snare[0], snare[1])
        for step in range(4):
            level = (0.13, 0.05, 0.09, 0.05)[step] * float(rng.uniform(0.85, 1.0))
            hat = hat_noise * np.exp(-t * (55 if step != 2 else 28)) * level
            _add(out, at + step * BEAT / 4, hat[0] * 0.7, hat[1])
    return as_buffer(out)


def _bass() -> AudioBuffer:
    out = _empty()
    for bar in range(BARS):
        root = ROOTS[bar % 4]
        for beat, length in ((0, 1.4), (1.5, 0.45), (2, 0.9), (3, 0.45), (3.5, 0.45)):
            t = _time(length * BEAT)
            envelope = np.minimum(1, t * 250) * np.minimum(1, (t[-1] - t) * 90) * np.exp(-t * 1.6)
            hz = root * (2 if beat == 3.5 else 1)
            note = (np.sin(2 * np.pi * hz * t) * 0.7 + _saw(hz, t, 7) * 0.35) * envelope * 0.42
            _add(out, (bar * 4 + beat) * BEAT, note, note)
    return as_buffer(out)


def _keys() -> AudioBuffer:
    out = _empty()
    for bar in range(BARS):
        t = _time(4 * BEAT + 0.4)
        envelope = np.minimum(1, t * 6) * np.minimum(1, np.maximum(0, t[-1] - t) * 2.5)
        for index, step in enumerate(CHORDS[bar % 4]):
            hz = ROOTS[bar % 4] * 4 * 2 ** (step / 12)
            left = _saw(hz * 0.9985, t, 9)
            right = _saw(hz * 1.0015, t, 9)
            lean = 0.35 + 0.1 * index
            _add(out, bar * 4 * BEAT, left * envelope * 0.1 * (1.2 - lean), right * envelope * 0.1)
    return as_buffer(out)


def _lead() -> AudioBuffer:
    """A voice-like lead: a sawtooth through two vowel resonances, with vibrato."""
    out = _empty()
    for phrase in range(1, BARS // 4):
        for beat, length, step in MELODY:
            t = _time(length * BEAT)
            hz = 220 * 2 ** (step / 12)
            vibrato = 1 + 0.006 * np.sin(2 * np.pi * 5.4 * t) * np.minimum(1, t * 2)
            phase = 2 * np.pi * np.cumsum(hz * vibrato) / RATE
            source = sum(np.sin(phase * k) / k for k in range(1, 26))
            voice = np.zeros_like(t)
            for centre, width, level in ((720, 130, 1.0), (1180, 160, 0.6), (2700, 300, 0.35)):
                b, a = signal.iirpeak(centre, centre / width, fs=RATE)
                voice += signal.lfilter(b, a, source) * level
            envelope = np.minimum(1, t * 28) * np.minimum(1, (t[-1] - t) * 16)
            note = voice * envelope * 0.3
            _add(out, (phrase * 16 + beat) * BEAT, note, note)
    return as_buffer(out)


STEMS: tuple[tuple[str, str, Callable[[], AudioBuffer]], ...] = (
    ("Drums", "drums", _drums),
    ("Bass", "bass", _bass),
    ("Keys", "keys", _keys),
    ("Lead vocal synth", "vocals", _lead),
)
