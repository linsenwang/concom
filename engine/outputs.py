"""Desktop output primitives. The runner owns layers and gesture arbitration."""

from __future__ import annotations

import math
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from pynput.keyboard import Key
from pynput.mouse import Button

from config_models import (
    AnalogScrollAction,
    CapsWriterAction,
    CommandAction,
    KeyAction,
    MouseClickAction,
)
from config_models import MouseMoveAction as MouseMoveConfig
from config_models import ScrollAction as ScrollConfig

# ---------------------------------------------------------------------------
# Platform helpers
# ---------------------------------------------------------------------------

try:
    import Quartz

    _QUARTZ = True
except (ImportError, OSError):
    _QUARTZ = False


def _get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Get the union of all active displays. Falls back to the main display."""
    if not _QUARTZ:
        return 0, 0, 1920, 1080

    max_displays = 32
    error, display_ids, count = Quartz.CGGetActiveDisplayList(max_displays, None, None)
    if error != 0 or count == 0:
        main = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        return (
            int(main.origin.x),
            int(main.origin.y),
            int(main.origin.x + main.size.width),
            int(main.origin.y + main.size.height),
        )

    min_x = float("inf")
    min_y = float("inf")
    max_x = float("-inf")
    max_y = float("-inf")
    for display_id in display_ids:
        bounds = Quartz.CGDisplayBounds(display_id)
        min_x = min(min_x, bounds.origin.x)
        min_y = min(min_y, bounds.origin.y)
        max_x = max(max_x, bounds.origin.x + bounds.size.width)
        max_y = max(max_y, bounds.origin.y + bounds.size.height)

    return int(min_x), int(min_y), int(max_x), int(max_y)


class ScreenBounds:
    """Lazy, refreshable screen bounds cache."""

    def __init__(self) -> None:
        self._bounds: tuple[int, int, int, int] | None = None
        self._last_update = 0.0

    def get(self, ttl: float = 5.0) -> tuple[int, int, int, int]:
        now = time.perf_counter()
        if self._bounds is None or now - self._last_update > ttl:
            self._bounds = _get_virtual_screen_bounds()
            self._last_update = now
        return self._bounds


SCREEN_BOUNDS = ScreenBounds()


# ---------------------------------------------------------------------------
# Key / Button resolution caches
# ---------------------------------------------------------------------------

_KEY_CACHE: dict[str, Key | str] = {}
_BUTTON_CACHE: dict[str, Button] = {}


def resolve_key(name: str) -> Key | str:
    if name not in _KEY_CACHE:
        key = Key.__members__.get(name)
        _KEY_CACHE[name] = key if key is not None else name
    return _KEY_CACHE[name]


def resolve_mouse_button(name: str) -> Button:
    if name not in _BUTTON_CACHE:
        btn = getattr(Button, name, None)
        _BUTTON_CACHE[name] = btn if btn is not None else Button.left
    return _BUTTON_CACHE[name]


# ---------------------------------------------------------------------------
# Action runtime base class
# ---------------------------------------------------------------------------


class RuntimeAction:
    _input_name = ""

    def deactivate(self, mouse: Any) -> None:
        """Release only outputs owned by this action when it loses its binding."""

    def update(
        self,
        state: dict[str, Any],
        last_state: dict[str, Any] | None,
        mouse: Any,
        keyboard: Any,
        current_time: float,
    ) -> None:
        raise NotImplementedError

    def trigger_once(self, mouse: Any, keyboard: Any) -> None:
        """Fire the action immediately, ignoring button state (used by the wheel)."""


# ---------------------------------------------------------------------------
# Concrete runtime actions
# ---------------------------------------------------------------------------


class NoRuntimeAction(RuntimeAction):
    def __init__(self, config):
        pass

    def update(self, state, last_state, mouse, keyboard, current_time):
        pass


# Mouse movement is expressed in pixels per MOTION_TICK, the poll interval the
# sensitivity values in the profiles were tuned against.  Multiplying the step
# by the measured tick keeps the pointer speed independent of the loop's actual
# rate, so the poll interval can be raised for smoother motion without the
# cursor getting faster or slower.
MOTION_TICK = 0.005

# A longer gap than this (system hiccup, breakpoint) counts as a single tick so
# a stalled loop cannot fling the cursor across the screen.
MAX_MOTION_DT = 0.05


class MouseMoveRuntimeAction(RuntimeAction):
    def __init__(self, config: MouseMoveConfig):
        self.config = config
        self._last_time: float | None = None
        self._carry_x = 0.0
        self._carry_y = 0.0

    def deactivate(self, mouse):
        self._last_time = None
        self._carry_x = self._carry_y = 0

    @property
    def moving(self) -> bool:
        return self._last_time is not None

    def _tick_scale(self, current_time: float) -> float:
        """How many MOTION_TICKs of movement this update is worth."""
        if self._last_time is None or current_time - self._last_time > MAX_MOTION_DT:
            dt = MOTION_TICK
        else:
            dt = min(max(current_time - self._last_time, 0.0), MAX_MOTION_DT)
        self._last_time = current_time
        return dt / MOTION_TICK

    def update(self, state, last_state, mouse, keyboard, current_time):
        lx = state.get(self.config.x_axis, 0.0)
        ly = state.get(self.config.y_axis, 0.0)

        if abs(lx) < self.config.deadzone:
            lx = 0.0
        if abs(ly) < self.config.deadzone:
            ly = 0.0

        if lx == 0.0 and ly == 0.0:
            self._last_time = None
            return
        scale = self._tick_scale(current_time)

        # Carry the sub-pixel remainder between updates: without it a slow
        # stick deflection rounds down to zero and the cursor never starts
        # moving until the stick is pushed most of the way out.
        target_x = (lx**3) * self.config.sensitivity * scale + self._carry_x
        target_y = -(ly**3) * self.config.sensitivity * scale + self._carry_y
        step_x = math.floor(target_x)
        step_y = math.floor(target_y)
        self._carry_x = target_x - step_x
        self._carry_y = target_y - step_y

        if step_x == step_y == 0:
            return
        x, y = mouse.position
        bounds = SCREEN_BOUNDS.get()
        new_x = min(max(bounds[0], x + step_x), bounds[2] - 1)
        new_y = min(max(bounds[1], y + step_y), bounds[3] - 1)
        # At a screen edge the unconsumed step must be dropped, otherwise the
        # remainder piles up and the cursor jumps once it can move again.
        if new_x != x + step_x:
            self._carry_x = 0.0
        if new_y != y + step_y:
            self._carry_y = 0.0
        if (new_x, new_y) != (x, y):
            mouse.position = (new_x, new_y)


class ButtonAction(RuntimeAction):
    """A press belongs to the layer that saw its rising edge."""

    def update(self, state, last_state, mouse, keyboard, current_time):
        if not state["buttons"].get(self._input_name):
            self.deactivate(mouse)
        elif not last_state or not last_state["buttons"].get(self._input_name):
            self.press(mouse, keyboard)

    def press(self, mouse, keyboard):
        self.trigger_once(mouse, keyboard)


class MouseClickRuntimeAction(ButtonAction):
    def __init__(self, config: MouseClickAction):
        self.config = config
        self.button = resolve_mouse_button(config.button)
        self.pressed = False

    def deactivate(self, mouse):
        if self.pressed:
            mouse.release(self.button)
            self.pressed = False

    def trigger_once(self, mouse, keyboard):
        mouse.click(self.button)

    def press(self, mouse, keyboard):
        self.pressed = True
        mouse.press(self.button)


class ScrollRuntimeAction(RuntimeAction):
    """Both physical buttons and trigger axes use the same repeat clock."""

    def __init__(self, config: ScrollConfig | AnalogScrollAction):
        self.config = config
        self.next_scroll_time = None

    def deactivate(self, mouse):
        self.next_scroll_time = None

    def is_down(self, state):
        return state["buttons"].get(self._input_name, False)

    def update(self, state, last_state, mouse, keyboard, current_time):
        if not self.is_down(state):
            self.deactivate(mouse)
            return
        first = self.next_scroll_time is None
        if first or current_time >= self.next_scroll_time:
            mouse.scroll(0, self.config.direction * self.config.speed)
            delay = self.config.initial_delay if first else self.config.repeat_rate
            self.next_scroll_time = current_time + delay


class AnalogScrollRuntimeAction(ScrollRuntimeAction):
    def is_down(self, state):
        value = state.get(self.config.axis, 0.0)
        threshold = self.config.threshold
        return value >= threshold if threshold >= 0 else value <= threshold


class KeyRuntimeAction(ButtonAction):
    def __init__(self, config: KeyAction):
        self.config = config
        self.key = resolve_key(config.key)
        self.modifiers = [resolve_key(m) for m in config.modifiers]

    def trigger_once(self, mouse, keyboard):
        if self.modifiers:
            with keyboard.pressed(*self.modifiers):
                keyboard.tap(self.key)
        else:
            keyboard.tap(self.key)


# A single worker preserves start/stop order even across layers and reconnects.
_speech = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capswriter")


class CapsWriterRuntimeAction(ButtonAction):
    def __init__(self, config: CapsWriterAction):
        self.config = config
        self.recording = False

    def deactivate(self, mouse):
        if self.recording:
            self._call_hammerspoon("CapsWriterGamepadStop")
            self.recording = False

    def _call_hammerspoon(self, func_name: str) -> None:
        _speech.submit(self._send, func_name)

    @staticmethod
    def _send(func_name: str) -> None:
        script = f'tell application "Hammerspoon" to execute lua code "{func_name}()"'
        try:
            subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                timeout=2,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as e:
            print(f"[CapsWriter] Hammerspoon call failed ({func_name}): {e}")

    def press(self, mouse, keyboard):
        self._call_hammerspoon("CapsWriterGamepadStart")
        self.recording = True


class CommandRuntimeAction(ButtonAction):
    """Runs a shell command, e.g. 'open -a "Google Chrome"'."""

    def __init__(self, config: CommandAction):
        self.config = config

    def trigger_once(self, mouse, keyboard):
        if not self.config.command:
            return
        try:
            subprocess.Popen(self.config.command, shell=True)
        except (OSError, ValueError) as e:
            print(f"[Command] 执行失败 · {e}")
