"""Controller Companion · one warm SDL session across disconnects and sleep."""

from __future__ import annotations

import argparse
import math
import os
import signal
import sys
import time
from pathlib import Path

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "hide"
os.environ["SDL_NO_SIGNAL_HANDLERS"] = "1"
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")

# PM2 stop_exit_codes also covers a requested idle exit.
IDLE_EXIT_CODE = 75
DEBUG_INPUT = os.getenv("CC_DEBUG_INPUT", "").lower() in ("1", "true", "yes", "on")
DISCOVERY_INTERVAL = 0.15
QUIET_INTERVAL = 0.01
RELOAD_INTERVAL = 0.75


def _timeout(raw: str) -> float:
    seconds = float(raw)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("请输入非负秒数")
    return seconds


def _idle_timeout_seconds(default: float = 600) -> float:
    raw = os.getenv("CC_IDLE_TIMEOUT")
    if raw is not None:
        try:
            return _timeout(raw)
        except ValueError:
            print(f"[配置] CC_IDLE_TIMEOUT={raw!r} 无效，沿用手柄设置。")
    return default


def _has_input_activity(state: dict, deadzone: float = 0.15) -> bool:
    return bool(state) and (
        any(state.get("buttons", {}).values())
        or state.get("lt", 0) >= 0.01
        or state.get("rt", 0) >= 0.01
        or max(
            abs(state.get("lx", 0)),
            abs(state.get("ly", 0)),
            abs(state.get("rx", 0)),
            abs(state.get("ry", 0)),
        )
        > deadzone
    )


def _pace(next_tick: float, poll_interval: float) -> float:
    """Use absolute deadlines. Skip missed ticks instead of replaying them."""
    next_tick += poll_interval
    now = time.perf_counter()
    if next_tick <= now:
        return now
    time.sleep(next_tick - now)
    return next_tick


def _active_profile(devices, preferred: str | None, waiting_file: Path | None = None):
    """Find a mapped device. An unknown first device must not block another one."""
    from bluetooth import canonical_name
    from profile_manager import load_profile

    print("等待手柄连接…" if not preferred else f"等待「{preferred}」连接…", flush=True)
    warnings = {}
    waiting = None
    while True:
        devices.pump()
        # The Bluetooth hook can recover a missed SDL hotplug. Only advertise
        # an empty device list, never a profile mismatch or an active session.
        empty = not devices.connected and not preferred
        if waiting_file is not None and waiting != empty:
            if empty:
                waiting_file.write_text(str(os.getpid()))
            else:
                waiting_file.unlink(missing_ok=True)
            waiting = empty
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
        time.sleep(DISCOVERY_INTERVAL)


def _idle_action(settings, args) -> str:
    return args.idle_action or settings.idle_action


def _idle_timeout(settings, args) -> float:
    return (
        args.idle_timeout
        if args.idle_timeout is not None
        else _idle_timeout_seconds(settings.idle_timeout)
    )


def _run_session(devices, instance, name, profile, mouse, keyboard, args) -> bool:
    """Return True only for an explicit exit after the idle timeout."""
    from Action import ProfileRunner
    from bluetooth import canonical_name, set_connection
    from GenericController import GenericController
    from profile_manager import file_stamp, profile_path, read_profile
    from runtime_lock import output_paused

    joy = devices.connected[instance]
    path = profile_path(profile.name)
    stamp = file_stamp(path)
    controller = GenericController(profile.hardware, joy)
    runner = ProfileRunner(profile)
    settings = profile.settings
    timeout = _idle_timeout(settings, args)
    last_input = next_tick = time.perf_counter()
    next_check = next_tick
    next_print = 0
    next_lock_check = 0
    parked = False
    suspended = False
    print(
        f"已激活「{name}」 · {1/settings.poll_interval:g} Hz · "
        + (f"空闲 {timeout:g} 秒后省电" if timeout else "不自动断开"),
        flush=True,
    )

    try:
        while True:
            devices.pump()
            if instance not in devices.connected:
                print(f"「{name}」已离线")
                return False
            state = controller.read()
            now = time.perf_counter()
            active = _has_input_activity(state, runner.activity_deadzone)
            if active:
                last_input = now
                if parked:
                    print("检测到输入，恢复控制。")
                    parked = False
            # Recheck immediately on a new press. A shortcut must not leak
            # into the editor between two periodic checks.
            new_press = (
                active
                and not suspended
                and (runner.last_state is None or state["buttons"] != runner.last_state["buttons"])
            )
            if now >= next_lock_check or new_press:
                next_lock_check = now + 0.25
                paused = output_paused()
                if paused and not suspended:
                    runner.close()
                    suspended = True
                    print("手柄测试中，暂停输出。")
                if suspended and not paused and not active:
                    runner = ProfileRunner(profile)
                    suspended = False
                    next_check = now
                    print("测试结束，恢复控制。")
            # Never swap bindings mid-drag, during a gesture or on a held button.
            if not suspended and not active and now >= next_check:
                next_check = now + RELOAD_INTERVAL
                try:
                    current = file_stamp(path)
                    if current != stamp:
                        stamp = current
                        new = read_profile(path)
                        if not any(new.hardware.inputs.values()):
                            raise ValueError("映射为空")
                        reader = GenericController(new.hardware, joy)
                        replacement = ProfileRunner(new)
                        runner.close()
                        controller, runner = reader, replacement
                        profile = new
                        settings = new.settings
                        timeout = _idle_timeout(settings, args)
                        parked = False
                        last_input = next_tick = time.perf_counter()
                        print(f"[配置] 已应用 {path.name}")
                        continue
                except (ValueError, OSError) as exc:
                    print(f"[配置] 保留当前设置 · {exc}")

            # Skip identical neutral samples, but always deliver release edges.
            if not suspended and (active or runner.last_state != state):
                runner.update(state, mouse, keyboard)

            if DEBUG_INPUT and active and now > next_print:
                pressed = [k for k, v in state["buttons"].items() if v]
                print(
                    f"L ({state['lx']:.2f}, {state['ly']:.2f})  "
                    f"R ({state['rx']:.2f}, {state['ry']:.2f})  "
                    f"LT {state['lt']:.2f}  RT {state['rt']:.2f}  {pressed}"
                )
                next_print = now + 0.1

            quiet_for = now - last_input
            if timeout and not parked and quiet_for >= timeout:
                print(f"空闲已满 {timeout:g} 秒，尝试断开「{name}」")
                same_model = sum(
                    canonical_name(other.get_name()) == canonical_name(name)
                    for other in devices.connected.values()
                )
                if same_model == 1:
                    set_connection(name, connect=False)
                else:
                    print("[蓝牙] 有多个同型号手柄，跳过断开。")
                if _idle_action(settings, args) == "exit":
                    print("空闲省电，停止服务。")
                    return True
                # A wired pad, a missing blueutil or delayed removal must not
                # start a tight disconnect/reopen loop. Resume on input instead.
                parked = True
                print("已进入待机，重新连接或操作手柄可恢复。")

            interval = settings.poll_interval
            if suspended:
                interval = max(interval, 0.03)
            elif quiet_for >= 1:
                interval = max(interval, QUIET_INTERVAL)
            next_tick = _pace(next_tick, interval)
    finally:
        runner.close()


def _run_daemon(args) -> None:
    # Headless SDL still pumps joysticks, but leaves the Cocoa run loop and
    # window focus to AppKit.
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame

    from GenericController import Devices

    devices = Devices()
    # Load output backends once, including while waiting for the first pad.
    from pynput.keyboard import Controller as KeyboardController
    from pynput.mouse import Controller as MouseController

    mouse, keyboard = MouseController(), KeyboardController()
    waiting_file = Path(__file__).with_name(".concom-waiting.lock")
    while True:
        try:
            instance, name, profile = _active_profile(devices, args.controller, waiting_file)
            if _run_session(devices, instance, name, profile, mouse, keyboard, args):
                raise SystemExit(IDLE_EXIT_CODE)
        except pygame.error as exc:
            print(f"[SDL] {exc}，重新检测手柄…")
            time.sleep(DISCOVERY_INTERVAL)


def _check() -> int:
    """Read-only check. Does not initialise SDL or import input automation."""
    from importlib.util import find_spec
    from shutil import which

    from profile_manager import PROFILE_DIR, read_profile

    print(f"Python {sys.version.split()[0]} · {sys.executable}")
    failed = False
    for module in ("pygame", "pynput", "tkinter", "AppKit", "Quartz"):
        present = find_spec(module) is not None
        print(f"{module} · {'可用' if present else '未找到'}")
        failed |= not present and module in ("pygame", "pynput")
    print(f"blueutil · {which('blueutil') or '未安装，无法控制蓝牙'}")
    for path in sorted(PROFILE_DIR.glob("profile_*.json")):
        try:
            p = read_profile(path)
            if not any(p.hardware.inputs.values()):
                raise ValueError(f"{path.name} · 未映射")
            print(f"✓ {p.name} · {len(p.layers)} 层 · {1/p.settings.poll_interval:g} Hz")
        except (ValueError, OSError) as exc:
            failed = True
            print(f"✗ {exc}")
    return int(failed)


def main() -> None:
    parser = argparse.ArgumentParser(description="Controller Companion · 手柄控制")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--map", action="store_true", help="映射手柄硬件")
    modes.add_argument("--config", action="store_true", help="编辑配置，支持离线使用")
    modes.add_argument("--check", action="store_true", help="检查依赖与配置文件")
    modes.add_argument("--connect", metavar="NAME", help="连接已配对的蓝牙手柄后退出")
    parser.add_argument("--controller", metavar="NAME", help="只监听此手柄，或打开指定配置")
    parser.add_argument("--idle-timeout", type=_timeout, metavar="SECONDS", help="空闲断开秒数，0 禁用")
    parser.add_argument("--idle-action", choices=("standby", "exit"), help="超时后等待重连或退出")
    args = parser.parse_args()

    if args.check:
        raise SystemExit(_check())
    if args.connect:
        from bluetooth import set_connection

        raise SystemExit(0 if set_connection(args.connect, connect=True) else 1)
    if args.map:
        from run_mapping_tool import run_mapping_tool
        from runtime_lock import exclusive, suspend_output

        with exclusive("mapping") as acquired:
            if acquired:
                with suspend_output():
                    run_mapping_tool()
            else:
                print("手柄映射已在运行。")
        return
    if args.config:
        from config_gui import run_config_gui

        run_config_gui(args.controller)
        return

    signal.signal(signal.SIGTERM, signal.default_int_handler)
    from runtime_lock import exclusive

    try:
        with exclusive("engine") as acquired:
            if not acquired:
                print("手柄控制已在运行。")
                raise SystemExit(IDLE_EXIT_CODE)
            _run_daemon(args)
    except KeyboardInterrupt:
        print("已停止手柄控制。")
    finally:
        if "pygame" in sys.modules:
            sys.modules["pygame"].quit()


if __name__ == "__main__":
    main()
