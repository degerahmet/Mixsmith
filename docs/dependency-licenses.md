# Dependency licenses

Reviewed on 2026-12-22 from what the installed packages declare (`make licenses`). This is an
engineering inventory, not legal advice.

**Decided by the copyright holder on 2026-12-23: Mixsmith stays under PolyForm Noncommercial
1.0.0, commercial use is not allowed, and for now only source code is shared.** Do not
distribute Docker images, installers, or desktop builds: they would contain Pedalboard, and
the conflict below is avoided for them, not solved.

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
release that ships `dist/` needs a generated notices file.

## Not included

- Model weights. Ollama models have their own terms, and Mixsmith never downloads one.
- Codex CLI and Ollama. They are separate programs that the user installs.
- DAW project readers from others. The readers for REAPER, DAWproject, and Ableton Live are
  Mixsmith's own code. The DAWproject schema is published by Bitwig under MIT.
- Music. The demo song and all test audio are generated.

## Keeping this up to date

`backend/requirements*.lock` and `frontend/package-lock.json` pin exact versions with hashes.
After `make lock` or an npm update, run `make licenses` and look at the lines marked `!`.
