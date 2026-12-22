"""Mastering profiles: the built-in ones plus the user's own, saved on this machine.

Custom profiles live in DATA_DIR/mastering_profiles.json, outside any project, so every
project can use them. They hold settings only, never audio or project details.
"""

import json
import threading

from app.audio.mastering import PROFILES, MasteringProfile
from app.core.config import settings

FILE_NAME = "mastering_profiles.json"
MAX_CUSTOM_PROFILES = 100

_lock = threading.Lock()


class ProfileError(ValueError):
    """The profile cannot be saved or deleted under that name."""


def load_custom() -> dict[str, MasteringProfile]:
    try:
        data = json.loads((settings.data_dir / FILE_NAME).read_text("utf-8"))
        profiles = [MasteringProfile.model_validate(item) for item in data["profiles"]]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ProfileError(
            f"{FILE_NAME} in the data folder is damaged. Fix or remove the file: {exc}"
        ) from exc
    return {profile.name: profile for profile in profiles}


def get(name: str) -> MasteringProfile | None:
    return PROFILES.get(name) or load_custom().get(name)


def _write(profiles: dict[str, MasteringProfile]) -> None:
    path = settings.data_dir / FILE_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    data = {"version": 1, "profiles": [p.model_dump(mode="json") for p in profiles.values()]}
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def save(profile: MasteringProfile) -> MasteringProfile:
    if profile.name in PROFILES:
        raise ProfileError(f"{profile.name!r} is a built-in profile. Choose another name.")
    with _lock:
        profiles = load_custom()
        if profile.name not in profiles and len(profiles) >= MAX_CUSTOM_PROFILES:
            raise ProfileError(f"At most {MAX_CUSTOM_PROFILES} custom profiles can be saved")
        profiles[profile.name] = profile
        _write(profiles)
    return profile


def delete(name: str) -> bool:
    with _lock:
        profiles = load_custom()
        if profiles.pop(name, None) is None:
            return False
        _write(profiles)
    return True
