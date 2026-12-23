# Desktop app

One file to install Mixsmith without Python, Node, or a terminal: a `.dmg` for macOS and a `.exe`
for Windows. It holds everything, vocal separation and its model included, and works offline.

**There is no public download.** The packages contain Pedalboard, whose license (GPLv3)
conflicts with Mixsmith's as soon as someone else gets a copy. See
[dependency-licenses.md](dependency-licenses.md#pedalboard-is-gplv3-and-mixsmith-is-polyform-noncommercial).

| | |
| --- | --- |
| Mac | Apple chip (M1 or newer), macOS 14 or newer |
| Windows | 64-bit Windows 10 (1809) or 11, Intel or AMD |
| Not included | FFmpeg (only for unusual audio files), Ollama, and Codex CLI. Mixsmith finds them if you install them. |

## Install

The packages are not signed with a paid Apple or Microsoft certificate, so both systems warn
about an unknown developer the first time. Only continue with a file that you built or that you
got directly from someone you trust.

- **Mac:** open the `.dmg` and drag Mixsmith to Applications. Open it once and close the
  warning. Then go to **System Settings → Privacy & Security** and choose **Open Anyway**.
- **Windows:** open the `.exe`. If SmartScreen appears, choose **More info → Run anyway**. It
  installs for your user only and needs no administrator.

## Use

Mixsmith opens in your browser. A small window shows that it is running: keep it open while you
work. **Quit**, or closing that window, stops Mixsmith. Starting it twice opens the browser again.

Projects are in `Mixsmith Projects` in your home folder, the same place as
`scripts/dev.py --full`. Do not run both at the same time. To update, quit Mixsmith and install
the new version over the old one. Uninstalling leaves your projects alone.

If it does not start, look at `Mixsmith Projects/logs/mixsmith.log`. It can contain project names.

## Build

On the system that the package is for:

```bash
python3 desktop/build.py                # everything; the result is in dist/desktop
python3 desktop/build.py --no-vocals    # without vocal separation, much smaller
```

It needs Node 22.22+ and [uv](https://docs.astral.sh/uv/getting-started/installation/), plus the
Xcode command line tools on a Mac or [Inno Setup](https://jrsoftware.org/isdl.php) 6 or newer on
Windows. Keep about 10 GB free. `--folder-only` stops before the package and also works on Linux.

To test a build, start the app with `DATA_DIR` set to an empty folder, and run:

```bash
python3 desktop/check.py --data <that folder> --vocals
```

The `Desktop` workflow does all of this on macOS and Windows for pull requests that touch it. It
does not upload the packages, because artifacts of a public repository can be downloaded by others.

## How it works

- `desktop/build.py` puts a whole, movable Python with the locked dependencies next to the
  backend and the built web app. Vocal separation gets a second Python, for the reason given in
  [vocal-separation.md](vocal-separation.md#how-it-works). Nothing is frozen or repacked, so the
  MCP server for Codex and the vocal worker run as they do in a development setup.
- `backend/app/desktop.py` migrates the database, serves the web app and the API from
  `127.0.0.1:8420` (or the next free port), and shows the window. It answers only to requests
  for `127.0.0.1` and `localhost`.
- On macOS, `desktop/launcher.c` runs Python inside the app's own process, so that the Dock
  shows Mixsmith.
- An installed app never writes to its own folder. Everything goes to the data folder.
