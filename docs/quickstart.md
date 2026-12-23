# Quickstart: from import to a finished master

This takes about ten minutes with the demo song. Nothing here needs an AI model.

## 1. Start

You need Python 3.12+ and Node 22.22+.

```bash
python3 scripts/dev.py --demo
```

The first run installs the locked dependencies into `backend/.venv` and
`frontend/node_modules`. Later runs start at once. When it says "Mixsmith is running", open
http://localhost:5173. Ctrl+C stops both servers. If a port is taken, pass `--api-port` and
`--web-port`.

`--demo` adds "Demo song", a short multitrack song that Mixsmith synthesizes on your machine.
It is the same every time and free to use.

## 2. Or import your own music

On the home page, choose **Import project**. There are three ways in: one finished stereo file, stems,
or a REAPER, DAWproject, or Ableton Live project. You see what will be kept, changed, and lost
before anything is created. See [importing.md](importing.md).

## 3. Mix

Open the project. Drag the panel separators to arrange the studio. In the mixer, change gain,
pan, mute, and solo while the song plays: you hear those at once. Effects are applied when you
render: choose **Analyze mix** to render and measure the mix, then pick that render instead of
the live mix in the player at the bottom.

Every change becomes a version in **History**. Give one a name, compare two, or go back to an
earlier one. See [version-history.md](version-history.md).

## 4. Master

Open **Master**, choose **Create a master**, then **Render master**. Switch between
**Original** and **Mastered** while it plays. "Match loudness" is on, so the louder one does
not win just because it is louder. See [mastering-engine.md](mastering-engine.md).

## 5. Export

In the **Export** tab choose WAV, FLAC, or MP3. Mixsmith writes the file, reads it back, and
shows what it measured. Files land in the project's `exports/` folder.

## 6. Optional: the assistant

Install [Ollama](https://ollama.com) and a model for an assistant that runs on your machine
([local-models.md](local-models.md)), or allow your installed Codex CLI in Settings (cloud).
The assistant sees measurements and settings, never audio, and every change it makes can be
compared and undone. See [assistants.md](assistants.md).
