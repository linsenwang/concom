"""Load, save, and migrate unified controller profiles."""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from ACTION_CONFIG import default_layers
from bluetooth import ALIASES, canonical_name
from config_models import HardwareMapping, Profile
from profiles.codec import (
    hardware_from_old_map,
    profile_from_dict,
    profile_to_dict,
    validate_profile,
)


def build_default_profile(hardware: HardwareMapping) -> Profile:
    return Profile(name=hardware.name, hardware=hardware, layers=default_layers())


def sanitize_filename(name: str) -> str:
    s = re.sub(r"[^\w\s-]", "", name).strip()
    s = re.sub(r"[-\s]+", "_", s)
    return f"profile_{s}.json"


PROFILE_DIR = Path(__file__).resolve().parent


def profile_path(controller_name: str, mapping_dir=PROFILE_DIR) -> Path:
    """Prefer a dedicated profile. Use a known model alias before a legacy map."""
    path = Path(mapping_dir) / sanitize_filename(controller_name)
    if not path.exists():
        for names in ALIASES:
            if canonical_name(controller_name) == names[0].casefold():
                for name in names:
                    alias = path.with_name(sanitize_filename(name))
                    if alias.exists():
                        return alias
    return path


def file_stamp(path: Path) -> tuple[int, int, int] | None:
    try:
        stat = path.stat()
        return stat.st_ino, stat.st_mtime_ns, stat.st_size
    except FileNotFoundError:
        return None


def read_profile(path: Path) -> Profile:
    """Read without migrating or writing. Also used to validate hot reloads."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        profile = profile_from_dict(data)
        if sanitize_filename(profile.name) != path.name:
            raise ValueError("手柄名与配置文件名不一致")
        validate_profile(profile)
        return profile
    except (TypeError, KeyError, AttributeError, OverflowError, ValueError) as exc:
        raise ValueError(f"{path.name} · {exc}") from exc


def load_profile(controller_name: str, mapping_dir=PROFILE_DIR) -> Profile:
    path = profile_path(controller_name, mapping_dir)
    if path.exists():
        return read_profile(path)
    old_path = path.with_name(path.name.replace("profile_", "map_", 1))
    if old_path.exists():
        hardware = hardware_from_old_map(json.loads(old_path.read_text(encoding="utf-8")))
        # Some old maps contain the name of the controller they were copied from.
        # Never let one of these overwrite another controller's profile.
        hardware.name = controller_name
        profile = build_default_profile(hardware)
        save_profile(profile, mapping_dir)
        print(f"已从旧映射 {old_path.name} 导入默认动作。")
        return profile
    return Profile(name=controller_name)


def save_profile(profile: Profile, mapping_dir=PROFILE_DIR) -> str:
    """Publish a complete file in one rename. A failed save keeps the old file."""
    validate_profile(profile)
    path = Path(mapping_dir) / sanitize_filename(profile.name)
    payload = json.dumps(profile_to_dict(profile), indent=4, ensure_ascii=False, allow_nan=False)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(payload + "\n")
        if path.exists():
            tmp_path.chmod(path.stat().st_mode & 0o777)
        os.replace(tmp_path, path)
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
    return str(path)


def list_profiles(mapping_dir=PROFILE_DIR) -> list[str]:
    names = []
    for path in sorted(Path(mapping_dir).glob("profile_*.json")):
        try:
            names.append(read_profile(path).name)
        except (OSError, ValueError) as exc:
            print(f"[配置] {exc}")
    return names
