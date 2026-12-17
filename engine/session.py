"""One mapped controller, from activation to removal or an idle exit."""

from __future__ import annotations

import os
import time
from threading import Event

import bluetooth
import profile_manager
import runtime_lock
from Action import ProfileRunner
from engine.options import SessionOptions
from GenericController import GenericController

DEBUG_INPUT = os.getenv("CC_DEBUG_INPUT", "").lower() in ("1", "true", "yes", "on")
QUIET_INTERVAL = 0.01
# Always sample periodically, even with HID wakeups. SDL and HID can deliver
# the same report in either order, so briefly resample just after a wake.
HID_BACKUP_INTERVAL = 0.04
SETTLE_TIME = 0.006
RELOAD_INTERVAL = 0.75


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


class ControllerSession:
    """Keep one SDL instance and release its outputs before leaving a layer or session."""

    def __init__(
        self,
        devices,
        instance,
        name,
        profile,
        mouse,
        keyboard,
        options: SessionOptions,
        *,
        wake=None,
        background=None,
    ):
        self.wake = wake
        self.background = background
        self.disconnect_cancel = None
        self.settle_until = 0.0
        self.devices = devices
        self.instance = instance
        self.name = name
        self.joy = devices.connected[instance]
        self.mouse = mouse
        self.keyboard = keyboard
        self.options = options
        self.path = profile_manager.profile_path(profile.name)
        self.stamp = profile_manager.file_stamp(self.path)
        self.reader = GenericController(profile.hardware, self.joy)
        self.runner = ProfileRunner(profile)
        self.profile = profile
        self.timeout = options.timeout_for(profile.settings)
        self.parked = False
        self.suspended = False
        self.next_lock_check = self.next_reload = self.next_print = 0.0
        self.last_input = time.perf_counter()

    def _check_editor(self, now, state, active):
        # A new press must not leak into the editor between two lock checks.
        last = self.runner.last_state
        new_press = (
            active and not self.suspended and (last is None or state["buttons"] != last["buttons"])
        )
        if now < self.next_lock_check and not new_press:
            return
        self.next_lock_check = now + 0.25
        paused = runtime_lock.output_paused()
        if paused and not self.suspended:
            self.runner.close()
            self.suspended = True
            print("手柄测试中，暂停输出。")
        elif self.suspended and not paused and not active:
            self.runner = ProfileRunner(self.profile)
            self.suspended = False
            self.next_reload = now
            print("测试结束，恢复控制。")

    def _reload(self, now) -> bool:
        """Only called at rest. Prepare both replacements before dropping the old pair."""
        changed = self.wake and self.wake.profile_changed
        if not changed and now < self.next_reload:
            return False
        if self.wake and (changed or self.wake.profile_fd is None):
            self.wake.watch_profile(self.path)
        self.next_reload = now + (
            5.0 if self.wake and self.wake.profile_fd is not None else RELOAD_INTERVAL
        )
        try:
            current = profile_manager.file_stamp(self.path)
            if current == self.stamp:
                return False
            self.stamp = current
            profile = profile_manager.read_profile(self.path)
            if not any(profile.hardware.inputs.values()):
                raise ValueError("映射为空")

            reader = GenericController(profile.hardware, self.joy)
            runner = ProfileRunner(profile)
            timeout = self.options.timeout_for(profile.settings)
        except (ValueError, OSError) as exc:
            print(f"[配置] 保留当前设置 · {exc}")
            return False

        self._cancel_disconnect()
        self.runner.close()
        self.reader, self.runner = reader, runner
        self.profile, self.timeout = profile, timeout
        self.parked = False
        self.last_input = time.perf_counter()
        print(f"[配置] 已应用 {self.path.name}")
        return True

    def _cancel_disconnect(self):
        if self.disconnect_cancel is not None:
            self.disconnect_cancel.set()
            self.disconnect_cancel = None

    def _idle(self) -> bool:
        """Disconnect at most once per idle period, including failed disconnects."""
        print(f"空闲已满 {self.timeout:g} 秒，尝试断开「{self.name}」")
        model = bluetooth.canonical_name(self.name)
        matches = sum(
            bluetooth.canonical_name(joy.get_name()) == model
            for joy in self.devices.connected.values()
        )
        exiting = (self.options.idle_action or self.profile.settings.idle_action) == "exit"
        if matches != 1:
            print("[蓝牙] 有多个同型号手柄，跳过断开。")
        elif self.background and not exiting:
            self.disconnect_cancel = Event()
            self.background.submit(
                bluetooth.set_connection, self.name, connect=False, cancelled=self.disconnect_cancel
            )
        else:
            # Explicit exit must finish the disconnect before the process goes away.
            bluetooth.set_connection(self.name, connect=False)
        if exiting:
            print("空闲省电，停止服务。")
            return True
        self.parked = True
        print("已进入待机，重新连接或操作手柄可恢复。")
        return False

    def _debug(self, state, now):
        pressed = [k for k, v in state["buttons"].items() if v]
        print(
            f"L ({state['lx']:.2f}, {state['ly']:.2f})  "
            f"R ({state['rx']:.2f}, {state['ry']:.2f})  "
            f"LT {state['lt']:.2f}  RT {state['rt']:.2f}  {pressed}"
        )
        self.next_print = now + 0.1

    def _wait(self, next_tick, now, quiet_for):
        interval = self.profile.settings.poll_interval
        if self.suspended:
            return _pace(next_tick, max(interval, 0.03))
        if self.runner.moving:
            return _pace(next_tick, interval)

        wake = self.wake
        if wake and wake.available:
            if now < self.settle_until:
                return _pace(next_tick, min(interval, 0.002))
            if wake.tracking:
                deadline = min(
                    now + HID_BACKUP_INTERVAL, self.runner.next_scroll_time, self.next_lock_check
                )
                if self.timeout and not self.parked:
                    deadline = min(deadline, self.last_input + self.timeout)
                if wake.wait(deadline - time.perf_counter()):
                    self.settle_until = time.perf_counter() + SETTLE_TIME
                return time.perf_counter()
            if wake.wait(0):
                self.settle_until = time.perf_counter() + SETTLE_TIME
                return time.perf_counter()

        if quiet_for >= 1:
            interval = max(interval, QUIET_INTERVAL)
        return _pace(next_tick, interval)

    def _dispatch(self, state, now):
        active = _has_input_activity(state, self.runner.activity_deadzone)
        if active:
            self.last_input = now
            if self.parked:
                self._cancel_disconnect()
                self.parked = False
                print("检测到输入，恢复控制。")

        self._check_editor(now, state, active)
        # Identical samples only require output during motion or at a scroll deadline.
        if not self.suspended and (
            self.runner.last_state != state
            or self.runner.moving
            or now >= self.runner.next_scroll_time
        ):
            self.runner.update(state, self.mouse, self.keyboard)
        if DEBUG_INPUT and active and now > self.next_print:
            self._debug(state, now)
        return active

    def run(self) -> bool:
        """True requests a deliberate service exit. False returns to discovery."""
        next_tick = self.last_input
        print(
            f"已激活「{self.name}」 · {1 / self.profile.settings.poll_interval:g} Hz · "
            + (f"空闲 {self.timeout:g} 秒后省电" if self.timeout else "不自动断开"),
            flush=True,
        )
        try:
            if self.wake:
                self.wake.watch_profile(self.path)
            while True:
                events = self.devices.pump()
                if self.instance not in self.devices.connected:
                    print(f"「{self.name}」已离线")
                    return False
                if not self.suspended:
                    for sample in self.reader.intermediate_presses(events, self.instance):
                        self._dispatch(sample, time.perf_counter())
                state = self.reader.read()
                now = time.perf_counter()
                active = self._dispatch(state, now)
                if not self.suspended and not active and self._reload(now):
                    next_tick = self.last_input
                    continue

                quiet_for = now - self.last_input
                if self.timeout and not self.parked and quiet_for >= self.timeout and self._idle():
                    return True
                next_tick = self._wait(next_tick, now, quiet_for)
        finally:
            self._cancel_disconnect()
            self.runner.close()
            if self.wake:
                self.wake.watch_profile(None)
