# Evaluating a master

Each full-length candidate is measured after it is written, and compared with its source and
targets. There is no overall quality score: passing means "no technical problem found", not
"sounds good".

| Check | Fails | Warns |
| --- | --- | --- |
| Numerical validity | NaN, infinite, or empty audio | |
| True peak | More than 0.1 dB over the ceiling | |
| Clipping | Any run of full-scale samples | |
| Loudness | | Outside the target's tolerance (0.5 LU) |
| Duration | More than 2 ms different | |
| Channels | Channel count lost | |
| Silence | Over 5% more silence than the source | |
| Dynamics | | Typical crest factor drops more than 4 dB |
| Limiting | | More reduction than allowed |
| Tonal change | | A band moved more than 4 dB |
| Mono compatibility | | Mono sum loses over 4.5 dB, or 1.5 dB more than the source; negative correlation |

A check that cannot be made is `unavailable`, with the reason. The result is `failed` if any
check failed, else `warning` if any warned, else `passed`. A failed candidate cannot be
finalized or exported. A warning is information; it may be exactly what you wanted.

The **Report** tab shows the findings, the loudness passes, and why each effect is in the
chain. "Download report (JSON)" adds the full measurements, settings, and versions, so a
result can be examined or reproduced elsewhere:

```
GET /api/projects/{id}/mastering-candidates/{candidate}/report
```

## What the tests cover, and what they do not

`tests/test_mastering_engine.py`, `test_mastering_api.py`, and `test_mastering_tools.py` use
generated signals to check determinism, alignment, ceilings, loudness targets, limits, files,
and recovery. They cannot tell whether a master is musically good. No listening study has been
done, so Mixsmith makes no claim of professional mastering quality. Always compare at matched
loudness, on more than one playback system.
