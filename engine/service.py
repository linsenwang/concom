"""Discover mapped controllers and supervise one warm SDL process."""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bluetooth import canonical_name
from engine.options import SessionOptions
from engine.wakeup import native_wakeup
from profile_manager import PROFILE_DIR, load_profile

# Also listed in ecosystem.config.js under stop_exit_codes.
IDLE_EXIT_CODE = 75
DISCOVERY_INTERVAL = 0.15
WAITING_FILE = PROFILE_DIR / ".concom-waiting.lock"


def _mark_waiting(path: Path, empty: bool) -> None:
    """Only the engine lock owner publishes this PID for Hammerspoon."""
    try:
        if empty:
            path.write_text(str(os.getpid()), encoding="ascii")
        else:
            path.unlink(missing_ok=True)
    except OSError as exc:
        print(f"[SDL] 无法更新等待标记 · {exc}")


def discover(devices, preferred: str | None, waiting_file: Path | None = None, wake=None):
    """Find a mapped device. An unknown first device must not block another one."""
    print("等待手柄连接…" if not preferred else f"等待「{preferred}」连接…", flush=True)
    warnings = {}
    waiting = None
    while True:
        devices.pump()
        # The Bluetooth hook can recover a missed SDL hotplug. Only advertise
        # an empty device list, never a profile mismatch or an active session.
        empty = not devices.connected and not preferred
        if waiting_file is not None and waiting != empty:
            _mark_waiting(waiting_file, empty)
            waiting = empty
        if warnings:
            warnings = {
                key: message for key, message in warnings.items() if key in devices.connected
            }
        for instance, joy in devices.connected.items():
            name = joy.get_name()
            if preferred and canonical_name(name) != canonical_name(preferred):
                continue
            try:
                profile = load_profile(name)
                if any(profile.hardware.inputs.values()):
                    return instance, name, profile
                message = f"「{name}」还没有硬件映射，请运行 python main.py --map"
            except (OSError, ValueError) as exc:
                message = str(exc)
            if warnings.get(instance) != message:
                print(f"[配置] {message}")
                warnings[instance] = message
        if wake and wake.available:
            wake.wait(DISCOVERY_INTERVAL)
        else:
            time.sleep(DISCOVERY_INTERVAL)


def run_service(preferred: str | None, options: SessionOptions) -> None:
    from engine.sdl import Devices, pygame

    try:
        devices = Devices()
        # Load backends just once, even if the first controller arrives much later.
        from pynput.keyboard import Controller as KeyboardController
        from pynput.mouse import Controller as MouseController

        from engine.session import ControllerSession

        mouse, keyboard = MouseController(), KeyboardController()
        with (
            native_wakeup() as wake,
            ThreadPoolExecutor(max_workers=1, thread_name_prefix="bluetooth") as background,
        ):
            while True:
                try:
                    instance, name, profile = discover(devices, preferred, WAITING_FILE, wake)
                    session = ControllerSession(
                        devices,
                        instance,
                        name,
                        profile,
                        mouse,
                        keyboard,
                        options,
                        wake=wake,
                        background=background,
                    )
                    if session.run():
                        raise SystemExit(IDLE_EXIT_CODE)
                except pygame.error as exc:
                    print(f"[SDL] {exc}，重新检测手柄…")
                    time.sleep(DISCOVERY_INTERVAL)
    finally:
        _mark_waiting(WAITING_FILE, False)
        pygame.quit()
