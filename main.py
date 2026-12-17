"""Command-line entry point. Keep checks and Bluetooth commands headless."""

from __future__ import annotations

import argparse
import signal
import sys

from engine.options import SessionOptions, parse_timeout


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
            print(f"✓ {p.name} · {len(p.layers)} 层 · {1 / p.settings.poll_interval:g} Hz")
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
    parser.add_argument(
        "--idle-timeout", type=parse_timeout, metavar="SECONDS", help="空闲断开秒数，0 禁用"
    )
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
    from engine.service import IDLE_EXIT_CODE, run_service
    from runtime_lock import exclusive

    try:
        with exclusive("engine") as acquired:
            if not acquired:
                print("手柄控制已在运行。")
                raise SystemExit(IDLE_EXIT_CODE)
            run_service(args.controller, SessionOptions(args.idle_timeout, args.idle_action))
    except KeyboardInterrupt:
        print("已停止手柄控制。")


if __name__ == "__main__":
    main()
