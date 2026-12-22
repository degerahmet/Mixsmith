# Mastering DSP

Buffers are `float32`, shaped `(channels, frames)`. Filters and gain curves are computed in
64-bit. Processing is offline, so look-ahead costs no latency and the result stays aligned
with the source.

## Chain

| Stage | Processor | Added when |
| --- | --- | --- |
| Input gain | Gain | True peak is above -3 dBTP |
| Corrective EQ | 20 Hz high-pass | The source has a DC offset |
| Corrective EQ | Parametric EQ | A band stands far out, or a reference is used |
| Dynamics | Compressor, linked channels, up to 2.5:1 | The profile compresses and the source is not already dense (PSR below 8 dB) |
| Tone | Saturation, 4x oversampled, mixed in parallel | Saturation times intensity is at least 5% |
| Stereo | Mid/side width, optional centered low end | Stereo sources, if the profile asks |
| Final EQ | Parametric EQ | The profile or controls add a tone preference |
| Limiting | True-peak limiter | Always, and always last |

Without a reference, corrective EQ only cuts. A band that is missing is often an arrangement
choice, and boosting it mostly raises noise. The window is deliberately wide: 6 dB around
rough typical levels, and half of what lies beyond, scaled by intensity.

You can add any engine effect before the final limiter. Reset brings back the generated
settings of one effect; effects you added yourself have nothing to go back to.

## Processors

- **EQ, compressor, saturation curve:** see `app/audio/effects.py` (EQ and compression run in
  Pedalboard). Linked compression applies one gain to both channels, so the image stays put.
- **Stereo width** scales the side signal. The mid signal is untouched, so the mono sum does
  not change. The centered low end uses a zero-phase high-pass on the side signal. Mono input
  passes unchanged.
- **Limiter:** 5 ms look-ahead, oversampled peak detection, exponential release, and a final
  safety clip at the ceiling. Gain reduction is fully in place before a peak arrives.

## Loudness control

The chain before the limiter runs once. The limiter's input gain then starts at the distance
to the target and is corrected in at most three passes, until the result is within 0.5 LU.

The gain can never exceed what keeps limiting within "Most limiting allowed", because the true
peak before the limiter is known. If the target is out of reach, the master stops at the
closest level and says how far away it is and what would have to give. If an oversampled peak
ends up over the ceiling, the next pass uses a lower one.

## Configuration

A chain is plain JSON with a `schema_version`, a profile name, targets, and stages. Each stage
has a unique id, a stage name, typed effect settings, and a reason:

```json
{
  "schema_version": 1,
  "profile": "balanced",
  "targets": {"integrated_lufs": -14, "true_peak_dbtp": -1, "loudness_tolerance_lu": 0.5,
              "max_limiter_reduction_db": 4, "max_crest_loss_db": 4},
  "chain": [
    {"id": "limiting-1", "stage": "limiting", "reason": "...",
     "effect": {"type": "limiter", "ceiling_db": -1, "true_peak": true}}
  ]
}
```

Ids must be unique and the final limiter must come last; everything else is refused with a
message. A candidate stores the limiter gain that was found, so rendering its settings again
gives the same samples.
