#!/usr/bin/env python3
"""Build the desktop app for the system that runs this: a .dmg on macOS, a .exe on Windows.

    python3 desktop/build.py                 everything, with vocal separation
    python3 desktop/build.py --no-vocals     without it, much smaller
    python3 desktop/build.py --folder-only   stop before the .dmg or .exe (also on Linux)

The result is in dist/desktop. The package holds a whole Python with the locked dependencies,
the backend, the built web app, and the vocal model, so it needs no internet and nothing else.

Needs Node 22.22+ and uv, plus the Xcode command line tools on macOS or Inno Setup 6+ on
Windows. This file uses only the standard library.

The package contains Pedalboard (GPLv3). Read docs/dependency-licenses.md before you give it
to anyone.
"""

import argparse
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HERE = ROOT / "desktop"
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
WORK = ROOT / "build" / "desktop"
OUTPUT = ROOT / "dist" / "desktop"
# Vocal separation does not work on 3.14 or newer yet.
PYTHON = "3.13"
MAC, WINDOWS = sys.platform == "darwin", os.name == "nt"
# Parts of a Python installation that only developers use.
UNUSED = ("test", "idlelib", "ensurepip", "turtledemo")

sys.path.insert(0, str(BACKEND / "separator"))
import download_model  # noqa: E402


def say(message: str) -> None:
    print(f"\n== {message}", flush=True)


def run(command: "list[str | Path]", cwd: Path = ROOT) -> None:
    subprocess.run([str(part) for part in command], cwd=cwd, check=True)


def tool(name: str, hint: str) -> str:
    found = shutil.which(name)
    if found is None:
        sys.exit(f"{name} is missing. {hint}")
    return found


def version() -> str:
    text = (BACKEND / "app" / "__init__.py").read_text("utf-8")
    match = re.search(r'__version__ = "([^"]+)"', text)
    assert match
    return match[1]


# Parts


def build_web(target: Path) -> None:
    npm = tool("npm", "Install Node 22.22 or newer: https://nodejs.org/")
    run([npm, "ci", "--no-audit", "--no-fund"], FRONTEND)
    run([npm, "run", "build"], FRONTEND)
    shutil.copytree(FRONTEND / "dist", target)
    (target / "licenses.txt").write_text(web_licenses(), "utf-8")


def web_licenses() -> str:
    """The license texts of the npm packages that are compiled into the web app."""
    packages = json.loads((FRONTEND / "package-lock.json").read_text("utf-8"))["packages"]
    parts = []
    for path, entry in sorted(packages.items()):
        folder = FRONTEND / path
        if not path or entry.get("dev") or not folder.is_dir():
            continue
        name = path.rpartition("node_modules/")[2]
        texts = [
            file.read_text("utf-8", errors="replace").strip()
            for file in sorted(folder.iterdir())
            if file.is_file() and re.match(r"(licen[cs]e|notice|copying)", file.name, re.I)
        ]
        title = f"{name} {entry['version']} ({entry.get('license', 'license not declared')})"
        parts.append("\n\n".join([f"{'=' * 80}\n{title}", *texts]))
    return "\n\n\n".join(parts) + "\n"


def site_packages(python: Path) -> Path:
    return python / ("Lib" if WINDOWS else f"lib/python{PYTHON}") / "site-packages"


def interpreter(python: Path) -> Path:
    return python / ("python.exe" if WINDOWS else "bin/python3")


def build_python(uv: str, original: Path, target: Path, lock: Path, *options: str) -> None:
    """A whole Python that can be moved, unlike a virtual environment, with a lock file in it."""
    shutil.copytree(original, target, symlinks=True)
    library = site_packages(target).parent
    (library / "EXTERNALLY-MANAGED").unlink(missing_ok=True)
    install = [uv, "pip", "install", "--python", interpreter(target), "--link-mode", "copy"]
    run([*install, "--require-hashes", *options, "-r", lock])
    for name in UNUSED:
        shutil.rmtree(library / name, ignore_errors=True)
    shutil.rmtree(target / "include", ignore_errors=True)
    shutil.rmtree(site_packages(target) / "torch" / "include", ignore_errors=True)
    # Commands such as `uvicorn` hold the path of this computer and would not work elsewhere.
    if WINDOWS:
        shutil.rmtree(target / "Scripts", ignore_errors=True)
    else:
        for file in (target / "bin").iterdir():
            if not file.name.startswith("python") or file.name.endswith("-config"):
                file.unlink()


def build_backend(target: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.lock", "requirements.in", "overrides.txt")
    for name in ("app", "alembic", "skills", "separator"):
        shutil.copytree(BACKEND / name, target / name, ignore=ignore)
    shutil.copy2(BACKEND / "alembic.ini", target)


def add_model(target: Path) -> None:
    """The model, kept in build/ between builds because it is large."""
    cache = WORK.parent / "models"
    for file in download_model.missing_files(cache):
        download_model.download(file, cache)
    target.mkdir()
    for file in download_model.MODEL["files"]:
        shutil.copy2(cache / file["name"], target)
    # The worker writes this list if it is missing, and an installed app must not change.
    code = "import json, worker; print(json.dumps({name: {} for name in worker.OTHER_MODELS}))"
    done = subprocess.run(
        [sys.executable, "-B", "-c", code],
        cwd=BACKEND / "separator",
        check=True,
        capture_output=True,
        text=True,
    )
    (target / "download_checks.json").write_text(done.stdout, "utf-8")


def compile_all(bundle: Path) -> None:
    """Compile ahead, without checking dates later, so that nothing is written after signing.

    Some packages ship templates or tests that are not valid Python, so errors are not fatal.
    """
    python = interpreter(bundle / "python")
    options = ["-q", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash"]
    # Without -s, every file would name the folder of the computer that built it.
    subprocess.run([python, "-m", "compileall", *options, "-s", bundle, bundle], check=False)


def build_folder(target: Path, vocals: bool) -> None:
    uv = tool("uv", "Install it: https://docs.astral.sh/uv/getting-started/installation/")
    target.mkdir(parents=True)
    say("Web app")
    build_web(target / "web")
    with tempfile.TemporaryDirectory(prefix="mixsmith-python-") as folder:
        say(f"Python {PYTHON}")
        run([uv, "python", "install", PYTHON, "--install-dir", folder, "--no-bin", "--no-config"])
        original = next(
            path
            for path in Path(folder).iterdir()
            if path.is_dir() and not path.is_symlink() and path.name.startswith("cpython-")
        )
        say("Backend")
        build_python(uv, original, target / "python", BACKEND / "requirements.lock")
        build_backend(target / "backend")
        # Makes `app` importable from any working directory, also in isolated mode.
        up = "../../../backend" if WINDOWS else "../../../../backend"
        (site_packages(target / "python") / "mixsmith.pth").write_text(f"{up}\n", "utf-8")
        if vocals:
            say("Vocal separation")
            lock, options = "requirements.lock", ["--no-deps"]
            if not MAC and not WINDOWS:  # The normal lock brings 7 GB of CUDA on Linux.
                lock = "requirements-docker.lock"
                options += ["--extra-index-url", "https://download.pytorch.org/whl/cpu"]
                options += ["--index-strategy", "unsafe-best-match"]  # The hashes decide.
            separator = target / "separator-python"
            build_python(uv, original, separator, BACKEND / "separator" / lock, *options)
            add_model(target / "models")
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, target)
    shutil.copy2(HERE / "PACKAGE_LICENSES.txt", target)
    shutil.copy2(HERE / "icon.ico", target)
    say("Compiling")
    compile_all(target)


# Packages


def build_mac(bundle: Path) -> Path:
    app = WORK / "image" / "Mixsmith.app"
    contents = app / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    shutil.move(bundle, contents / "Resources")
    shutil.copy2(HERE / "icon.icns", contents / "Resources" / "icon.icns")
    info = {
        "CFBundleIdentifier": "io.github.degerahmet.mixsmith",
        "CFBundleName": "Mixsmith",
        "CFBundleDisplayName": "Mixsmith",
        "CFBundleExecutable": "Mixsmith",
        "CFBundleIconFile": "icon",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": version(),
        "CFBundleVersion": version(),
        "LSMinimumSystemVersion": "14.0",
        "LSApplicationCategoryType": "public.app-category.music",
        "NSHighResolutionCapable": True,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(info))
    library = f'-DLIBPYTHON="libpython{PYTHON}.dylib"'
    program = contents / "MacOS" / "Mixsmith"
    clang = ["clang", "-O2", "-Wall", "-arch", "arm64", "-mmacosx-version-min=14.0", library]
    run([*clang, HERE / "launcher.c", "-o", program])
    # "-" is a signature without an identity. Apple Silicon needs one, but it does not tell
    # macOS who made the app: that takes a paid Apple Developer ID and notarization.
    run(["codesign", "--force", "--sign", "-", app])
    run(["codesign", "--verify", "--strict", app])
    (WORK / "image" / "Applications").symlink_to("/Applications")
    image = OUTPUT / f"Mixsmith-{version()}-macOS-AppleSilicon.dmg"
    create = ["hdiutil", "create", "-volname", "Mixsmith", "-srcfolder", WORK / "image"]
    run([*create, "-fs", "HFS+", "-format", "UDZO", "-ov", image])
    return image


def find_inno_setup() -> str:
    folders = [
        Path(os.environ.get(name, "C:/Program Files (x86)")) / f"Inno Setup {major}"
        for name in ("ProgramFiles(x86)", "ProgramFiles")
        for major in (7, 6)
    ]
    path = os.pathsep.join([os.environ.get("PATH", ""), *map(str, folders)])
    found = shutil.which("ISCC", path=path)
    if found is None:
        sys.exit("Inno Setup 6 or newer is missing: https://jrsoftware.org/isdl.php")
    return found


def build_windows(bundle: Path) -> Path:
    defines = {"Version": version(), "Bundle": bundle, "Output": OUTPUT}
    options = [f"/D{name}={value}" for name, value in defines.items()]
    run([find_inno_setup(), "/Qp", *options, HERE / "installer.iss"])
    return OUTPUT / f"Mixsmith-{version()}-Windows-Setup.exe"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the desktop app for this system.")
    parser.add_argument("--no-vocals", action="store_true", help="leave vocal separation out")
    parser.add_argument("--folder-only", action="store_true", help="make no .dmg or .exe")
    options = parser.parse_args()
    if not (MAC or WINDOWS or options.folder_only):
        sys.exit("There is no package for this system. Use --folder-only, or scripts/dev.py.")
    if WINDOWS and not options.folder_only:
        find_inno_setup()  # Before the long part.

    shutil.rmtree(WORK, ignore_errors=True)
    bundle = WORK / "Mixsmith"
    build_folder(bundle, vocals=not options.no_vocals)
    if options.folder_only:
        say(f"Done: {bundle}")
        return
    say("Package")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    result = build_mac(bundle) if MAC else build_windows(bundle)
    say(f"Done: {result} ({result.stat().st_size // 10**6} MB)")


if __name__ == "__main__":
    main()
