# Vocal separation

Splits a track into **vocals** and **instrumental**, on your computer. It is optional and part of
the full version (`scripts/dev.py --full`).

## Install

```bash
python3 scripts/setup_vocals.py
```

`python3 scripts/dev.py --full` runs this too, without asking. The script shows
the sizes and asks before it downloads. On a Mac, plan for about 2.5 GB (an estimate): 0.9 GB for
the model and the rest for PyTorch. On Linux it is about 7 GB, because PyTorch brings its CUDA
libraries. It needs Python 3.12 or 3.13; on 3.14 the library installs but cannot load the model.

To uninstall, delete `backend/.venv-separator` and `DATA_DIR/models/separation`.

### With Docker

`docker-compose.full.yml` includes it: see the [README](../README.md#another-way-docker). The
development and production stacks leave it out. To add it there:

1. Turn it on in `.env` and rebuild. This adds about 1.6 GB to the backend image:

   ```bash
   echo "WITH_VOCALS=true" >> .env
   docker compose up --build -d
   ```

2. Download the model once (about 0.9 GB, checked against its hash). It is kept in `backend/data`, so rebuilding does not download it again:

   ```bash
   docker compose exec backend python -m separator.download_model
   ```

3. In the studio, select a track and press the microphone button.

Give Docker at least 6 GB of memory (Docker Desktop: **Settings → Resources**): a 16-second test already used up to 3.6 GB, and long songs need more. Containers use the processor only, so a whole song takes many minutes. On an Apple Silicon Mac, the [install without Docker](#install) can use the graphics chip.

For the production stack, use `docker compose -f docker-compose.prod.yml` in both steps. Its model is kept in the data volume. To remove vocal separation, set `WITH_VOCALS=false`, rebuild, and delete `models/separation` in the data folder.

`WITH_VOCALS=true` builds the environment into the backend image, with a Python of its own and
PyTorch for the processor only (about 1.6 GB, from `separator/requirements-docker.lock`). `python -m separator.download_model`
puts the model in the data folder. In a container with two processor cores, 16 seconds of audio
took up to one minute, and the container used 3 to 3.6 GB at its peak.

## Use

Select a track in the timeline and press the microphone button. When the job is done:

- There are two new tracks, `Vocals (<name>)` and `Instrumental (<name>)`, with the gain, pan,
  mute, solo, start, output bus, and sends of the source. They do not get its effects.
- The source is muted, so the mix does not get louder. Its file is never changed.
- All of this is one entry in History. Restore the entry before it to undo everything.

The two tracks always add up to the source, because the instrumental is the source minus the
vocals. That does not make the split perfect: what the model misses in one part is heard in the
other. Listen to both, solo, before you use them.

Jobs run one at a time, and you can keep mixing. Files can be up to 20 minutes long. How long
it takes depends on the machine: with a graphics chip (Apple Silicon, or NVIDIA on Linux) the
model uses it, and without one a song takes many minutes.

## Memory

One run used 2.6 GB at its peak on Linux without a graphics chip (a 16-second file; longer
files add to that). It has **not** been measured on an 8 GB Mac yet. Close the local assistant's model and
other large apps first if memory is tight. If it runs out, the job fails with a message and the
session stays as it was.

## How it works

`app/services/separations.py` runs the job, `app/audio/separation.py` the audio part, and
`backend/separator/worker.py` the model, through
[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator).

- **Its own environment.** audio-separator needs `beartype<0.19` and the backend's FastMCP needs
  a newer one, so they cannot share one. It also means that the model's memory is returned when
  the job ends, and that Stop takes effect at once.
- **Offline.** The worker refuses network connections. Only the setup downloads, from
  fixed addresses, and it checks every file against a SHA-256 in `separator/model.json`.
- **Levels.** audio-separator turns down anything that peaks too high. The worker gives it
  headroom and takes only the vocals; Mixsmith computes the instrumental at the source's own
  sample rate.
- **Left out.** `separator/overrides.txt` removes packages for other model families, one of
  which (`diffq`) is not free for commercial use. Another model from a different family would
  need them again.

To change the version, edit `separator/requirements.in` and run `make lock-separator`. The
automated tests use a stand-in for the model, so also separate a real file by hand.
