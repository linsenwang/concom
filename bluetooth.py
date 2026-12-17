"""Resolve a single paired controller. Never fall back to a substring match."""

from __future__ import annotations

import json
import re
import subprocess
import time
from threading import Event

# The first name is the name used by the shipped SDL profile.
ALIASES = (
    ("Xbox Series X Controller", "Xbox Wireless Controller"),
    ("Nintendo Switch Pro Controller", "Pro Controller"),
)


def canonical_name(name: str) -> str:
    normalized = " ".join(name.replace("_", " ").split()).casefold()
    for aliases in ALIASES:
        if normalized in (n.casefold() for n in aliases):
            return aliases[0].casefold()
    return normalized


def _blueutil(*args: str, timeout: float = 3) -> str:
    result = subprocess.run(
        ["blueutil", *args], capture_output=True, text=True, timeout=timeout, check=False
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"blueutil 返回 {result.returncode}")
    return result.stdout.strip()


def _target(name: str, paired: bool) -> tuple[str, str]:
    devices = json.loads(_blueutil("--paired" if paired else "--connected", "--format", "json"))
    if not isinstance(devices, list):
        raise TypeError("蓝牙设备列表格式异常")
    matches = []
    for device in devices:
        if not isinstance(device, dict):
            continue
        actual = device.get("name")
        address = device.get("address")
        if not isinstance(actual, str) or not isinstance(address, str):
            continue
        if canonical_name(name) == canonical_name(actual) and re.fullmatch(
            r"(?:[a-fA-F0-9]{2}[:-]){5}[a-fA-F0-9]{2}", address
        ):
            matches.append((address, actual))
    if not name.strip() or len(matches) != 1:
        raise ValueError(f"与「{name}」匹配的蓝牙设备有 {len(matches)} 台，跳过操作")
    return matches[0]


def set_connection(name: str, *, connect: bool, cancelled: Event | None = None) -> bool:
    """Request and verify a change by address. This never pairs or forgets devices."""
    verb = "连接" if connect else "断开"
    desired = "1" if connect else "0"
    try:
        if cancelled and cancelled.is_set():
            return False
        address, actual = _target(name, paired=connect)
        # An input or a hotplug may have invalidated this idle request during lookup.
        if cancelled and cancelled.is_set():
            return False
        if not connect or _blueutil("--is-connected", address) != desired:
            _blueutil(
                "--connect" if connect else "--disconnect", address, timeout=8 if connect else 3
            )
        deadline = time.monotonic() + 2
        while True:
            if cancelled and cancelled.is_set():
                return False
            if _blueutil("--is-connected", address) == desired:
                print(f"[蓝牙] 已{verb}「{actual}」")
                return True
            if time.monotonic() >= deadline:
                raise RuntimeError("设备状态未改变")
            time.sleep(0.2)
    except FileNotFoundError:
        print("[蓝牙] 未安装 blueutil，无法控制蓝牙连接。")
    except (OSError, subprocess.TimeoutExpired, TypeError, ValueError, RuntimeError) as exc:
        print(f"[蓝牙] 无法{verb}「{name}」 • {exc}")
    return False
