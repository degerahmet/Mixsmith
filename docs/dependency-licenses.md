# Dependency licenses

Reviewed on 2026-12-22 from what the installed packages declare (`make licenses`). This is an
engineering inventory, not legal advice.

**Decided by the copyright holder on 2026-12-23: Mixsmith stays under PolyForm Noncommercial
1.0.0, commercial use is not allowed, and for now only source code is shared.** Do not
distribute Docker images, installers, or desktop builds: they would contain Pedalboard, and
the conflict below is avoided for them, not solved.

**Also on 2026-12-23, the copyright holder chose to have [desktop packages](desktop.md) that
contain everything, Pedalboard included, knowing about this conflict.** Building one for
yourself is not distribution. Giving one to others is, and no release with packages has been
approved, so the workflow that builds them does not upload them.

## Known conflict

### Pedalboard is GPLv3, and Mixsmith is PolyForm Noncommercial

The audio engine imports [Pedalboard](https://github.com/spotify/pedalboard) for EQ, reverb,
compression, distortion, fallback decoding, and time stretching. Pedalboard is licensed under GPLv3, and so are
parts bundled in it (JUCE, the VST3 SDK, Rubber Band, FFTW, LAME).

GPLv3 does not allow extra restrictions on a combined work that is distributed. "Noncommercial
only" is such a restriction. Publishing Mixsmith's source, which only names Pedalboard as a
dependency, is a different case from shipping something that contains both, such as a Docker
image, an installer, or a desktop app. The second is the clear problem.

| Option | Effect |
| --- | --- |
| License Mixsmith under GPLv3 (or AGPLv3) | Ruled out: it would allow commercial use. |
| Replace Pedalboard | Needed before any image or installer is shared. Keeps the current license and removes the conflict. EQ and filters are easy in SciPy; compressor, reverb, and time stretching for imported clips need new code, and results would change slightly. |
| Publish source only, no images or installers (chosen for now) | Lowers the risk but does not clearly remove it. |
| Ask a lawyer about the current setup | Needed anyway if the current license should stay. |

## What to call it

PolyForm Noncommercial 1.0.0 restricts commercial use, so it does not meet the Open Source
Definition. Project texts say "source-available", not "open source".

## Other copyleft and notice obligations

| Component | License | Where | What it asks for when distributed |
| --- | --- | --- | --- |
| libsndfile, inside `soundfile` wheels (soundfile itself is BSD) | LGPL-2.1-or-later | Backend | Notice, license text, and a way to replace the library |
| `soxr` (SoX resampler) | LGPL-2.1-or-later | Backend | The same |
| `certifi` | MPL-2.0 | Backend | Source of changed files. None are changed. |
| FFmpeg | LGPL or GPL, depending on the build. Debian's is GPL. | Docker image; otherwise the user's own copy | Notices and source offer for the image |
| Plus Jakarta Sans, JetBrains Mono | OFL-1.1 | Web app | Notice; not sold by themselves |
| WaveSurfer.js | BSD-3-Clause | Web app | Notice |
| `lightningcss`, `pathspec` | MPL-2.0 | Build tools only | Nothing, not shipped |

Every other installed package declares a permissive license (MIT, BSD, ISC, Apache-2.0, 0BSD,
PSF, Unlicense, BlueOak). A built web app does not contain the notices of its packages yet: a
release that ships `dist/` needs a generated notices file. The desktop packages have one
(`web/licenses.txt`), and `PACKAGE_LICENSES.txt` for the components in the table above.

## Vocal separation (optional, installed by the user)

`scripts/setup_vocals.py` installs these on the user's machine. Mixsmith's repository contains
neither. Checked at the source on 2026-12-23.

| Component | License | Checked in |
| --- | --- | --- |
| python-audio-separator 0.49.1 | MIT | `LICENSE` in its repository, and the package |
| Mel-Band RoFormer Vocal, by Kimberley Jensen (`MelBandRoformer.ckpt`, SHA-256 `87201f4d…7559e`) | MIT | The [model card](https://huggingface.co/KimberleyJSN/melbandroformer) by its author, revision `ac9b0614`. It says nothing about the training data. |
| Its configuration (`vocals_mel_band_roformer.yaml`) | MIT | A file of the python-audio-separator project |
| PyTorch | BSD-3-Clause and others, all permissive; CUDA libraries on Linux have NVIDIA's own terms | Package metadata |
| `soxr`, `certifi` | LGPL-2.1-or-later, MPL-2.0 | As above |

`diffq`, which audio-separator lists as a dependency, is CC-BY-NC. The model does not need it,
and the lock file leaves it out. Demucs models would need it, and their weights have their own
terms: review both before adding one. Every other model needs its own check, too.

## Not included

- Model weights. Ollama models have their own terms, and Mixsmith never downloads one. The
  vocal separation model is downloaded only by its setup script, after asking.
- Codex CLI and Ollama. They are separate programs that the user installs.
- DAW project readers from others. The readers for REAPER, DAWproject, and Ableton Live are
  Mixsmith's own code. The DAWproject schema is published by Bitwig under MIT.
- Music. The demo song and all test audio are generated.

## Keeping this up to date

`backend/requirements*.lock` and `frontend/package-lock.json` pin exact versions with hashes.
After `make lock` or an npm update, run `make licenses` and look at the lines marked `!`.
