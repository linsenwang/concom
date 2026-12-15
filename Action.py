"""Runtime actions and profile runner for the controller companion."""

from __future__ import annotations

import math
import subprocess
import time
from typing import Any

from pynput.keyboard import Key
from pynput.mouse import Button

from config_models import (
    DPAD_AXIS_INPUTS,
    AnalogScrollAction,
    CapsWriterAction,
    CommandAction,
    KeyAction,
    ModifierAction,
    MouseClickAction,
    Profile,
    WheelAction,
    action_from_dict,
)
from config_models import Action as ActionConfig
from config_models import MouseMoveAction as MouseMoveConfig
from config_models import ScrollAction as ScrollConfig
from wheel_overlay import RadialWheelOverlay, direction_to_index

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


class MouseClickRuntimeAction(RuntimeAction):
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

    def update(self, state, last_state, mouse, keyboard, current_time):
        input_name = self._input_name
        is_pressed = state["buttons"].get(input_name, False)
        was_pressed = last_state["buttons"].get(input_name, False) if last_state else False
        if is_pressed and not was_pressed:
            self.pressed = True
            mouse.press(self.button)
        elif not is_pressed:
            self.deactivate(mouse)


class RepeatingScrollAction(RuntimeAction):
    """Shared timing logic for scroll actions."""

    def __init__(self):
        self.pressed = False
        self.next_scroll_time = 0.0

    def deactivate(self, mouse):
        self.pressed = False

    def _update_scroll(
        self,
        is_active: bool,
        speed: int,
        initial_delay: float,
        repeat_rate: float,
        current_time: float,
        mouse: Any,
    ) -> None:
        if is_active:
            if not self.pressed:
                mouse.scroll(0, speed)
                self.pressed = True
                self.next_scroll_time = current_time + initial_delay
            elif current_time >= self.next_scroll_time:
                mouse.scroll(0, speed)
                self.next_scroll_time = current_time + repeat_rate
        else:
            self.pressed = False


class ScrollRuntimeAction(RepeatingScrollAction):
    def __init__(self, config: ScrollConfig):
        super().__init__()
        self.config = config

    def update(self, state, last_state, mouse, keyboard, current_time):
        input_name = self._input_name
        is_down = state["buttons"].get(input_name, False)
        self._update_scroll(
            is_down,
            self.config.direction * self.config.speed,
            self.config.initial_delay,
            self.config.repeat_rate,
            current_time,
            mouse,
        )


class AnalogScrollRuntimeAction(RepeatingScrollAction):
    def __init__(self, config: AnalogScrollAction):
        super().__init__()
        self.config = config

    def update(self, state, last_state, mouse, keyboard, current_time):
        value = state.get(self.config.axis, 0.0)
        threshold = self.config.threshold
        is_down = value >= threshold if threshold >= 0 else value <= threshold
        self._update_scroll(
            is_down,
            self.config.direction * self.config.speed,
            self.config.initial_delay,
            self.config.repeat_rate,
            current_time,
            mouse,
        )


class KeyRuntimeAction(RuntimeAction):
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

    def update(self, state, last_state, mouse, keyboard, current_time):
        input_name = self._input_name
        is_pressed = state["buttons"].get(input_name, False)
        was_pressed = last_state["buttons"].get(input_name, False) if last_state else False
        if is_pressed and not was_pressed:
            self.trigger_once(mouse, keyboard)


class ModifierRuntimeAction(RuntimeAction):
    """No-op at action level; layer switching is handled by ProfileRunner."""

    def __init__(self, config: ModifierAction):
        self.config = config

    def update(self, state, last_state, mouse, keyboard, current_time):
        pass


class CapsWriterRuntimeAction(RuntimeAction):
    def __init__(self, config: CapsWriterAction):
        self.config = config
        self.recording = False

    def deactivate(self, mouse):
        if self.recording:
            self._call_hammerspoon("CapsWriterGamepadStop")
            self.recording = False

    def _call_hammerspoon(self, func_name: str) -> None:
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

    def update(self, state, last_state, mouse, keyboard, current_time):
        input_name = self._input_name
        is_pressed = state["buttons"].get(input_name, False)
        was_pressed = last_state["buttons"].get(input_name, False) if last_state else False

        if is_pressed and not was_pressed:
            self._call_hammerspoon("CapsWriterGamepadStart")
            self.recording = True
        elif not is_pressed:
            self.deactivate(mouse)


class CommandRuntimeAction(RuntimeAction):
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

    def update(self, state, last_state, mouse, keyboard, current_time):
        input_name = self._input_name
        is_pressed = state["buttons"].get(input_name, False)
        was_pressed = last_state["buttons"].get(input_name, False) if last_state else False
        if is_pressed and not was_pressed:
            self.trigger_once(mouse, keyboard)


class WheelRuntimeAction(RuntimeAction):
    """Hold the bound button to show a wheel, aim with a stick, let the stick go.

    Commit: let the aiming stick fall back inside the deadzone after having
    pointed somewhere.  Cancel: let go of the bound button first.
    The stick used for aiming is relieved of its normal duty (mouse movement)
    for as long as the wheel is open, see ProfileRunner.update.
    """

    def __init__(self, config: WheelAction):
        self.config = config
        self.segments: list[tuple[str, RuntimeAction]] = [
            (
                segment.label or segment.action.get("kind", "?"),
                build_runtime_action(action_from_dict(segment.action)),
            )
            for segment in config.segments
        ]
        # Petal shares: a petal's slice of the circle is width / sum(widths).
        self.weights: list[float] = [segment.width for segment in config.segments]
        self.overlay = RadialWheelOverlay(
            weights=self.weights,
            actions=[segment.action for segment in config.segments],
        )
        self.visible = False
        self.selected = -1
        self._aimed = False
        self._await_recenter = False
        self._warned = False

    @property
    def labels(self) -> list[str]:
        return [label for label, _ in self.segments]

    @property
    def pointer_axes(self) -> tuple[str, str]:
        return (self.config.pointer_x, self.config.pointer_y)

    @property
    def grabbing_pointer(self) -> bool:
        """True while the aiming stick must not drag the mouse.

        Stays true after a cancel until the stick falls back to centre, so a
        cancelled gesture cannot fling the cursor across the screen.
        """
        return self.visible or self._await_recenter

    def _open(self) -> None:
        if not self.segments:
            return
        self.visible = True
        self.selected = -2  # force first draw, even for a centred stick
        self._aimed = False
        if not self.overlay.available and not self._warned:
            self._warned = True
            print("[转轮] 无法创建悬浮窗，改为在终端提示选中项。")

    def _hide(self) -> None:
        self.visible = False
        self.selected = -1
        if self.overlay.available:
            self.overlay.hide()

    def _point_at(self, state: dict[str, Any]) -> int:
        return direction_to_index(
            state.get(self.config.pointer_x, 0.0),
            state.get(self.config.pointer_y, 0.0),
            len(self.segments),
            self.config.deadzone,
            self.weights,
        )

    def _aim(self, state: dict[str, Any], mouse: Any, keyboard: Any) -> None:
        index = self._point_at(state)
        # Once aimed, require a definite return towards centre. Small variations
        # at the selection threshold must not accidentally execute a shortcut.
        if index < 0 and self._aimed and self._deflected(state):
            return
        if index >= 0:
            self._aimed = True
        elif self._aimed:
            # Stick released back to centre: commit whatever was highlighted.
            self._fire(mouse, keyboard)
            return

        if index == self.selected:
            return
        self.selected = index
        if self.overlay.available:
            self.overlay.show(self.labels, index)
        elif index >= 0:
            print(f"[转轮] 选中: {self.segments[index][0]}")

    def _fire(self, mouse: Any, keyboard: Any) -> None:
        index = self.selected
        self._hide()
        if 0 <= index < len(self.segments):
            label, runtime = self.segments[index]
            print(f"[转轮] 执行: {label}")
            runtime.trigger_once(mouse, keyboard)

    def hide(self) -> None:
        """Drop the overlay without firing anything."""
        self._hide()
        self._aimed = False
        self._await_recenter = False

    def cancel(self, state):
        self.hide()
        self._await_recenter = self._deflected(state)

    def _deflected(self, state):
        x, y = self.pointer_axes
        return math.hypot(state.get(x, 0), state.get(y, 0)) > min(0.15, self.config.deadzone * 0.7)

    def update(self, state, last_state, mouse, keyboard, current_time):
        down = state["buttons"].get(self._input_name, False)
        was_down = bool(last_state and last_state["buttons"].get(self._input_name))
        if not down:
            self._await_recenter = (self.visible or self._await_recenter) and self._deflected(state)
            if self.visible:
                self._hide()
            return
        if self._await_recenter and not self._deflected(state):
            self._await_recenter = False
        if not was_down:
            self._await_recenter = False
            self._open()
        if self.visible:
            self._aim(state, mouse, keyboard)


ACTION_RUNTIME_MAP = {
    "none": NoRuntimeAction,
    "mouse_click": MouseClickRuntimeAction,
    "mouse_move": MouseMoveRuntimeAction,
    "scroll": ScrollRuntimeAction,
    "analog_scroll": AnalogScrollRuntimeAction,
    "key": KeyRuntimeAction,
    "modifier": ModifierRuntimeAction,
    "caps_writer": CapsWriterRuntimeAction,
    "command": CommandRuntimeAction,
    "wheel": WheelRuntimeAction,
}


def build_runtime_action(config: ActionConfig) -> RuntimeAction:
    cls = ACTION_RUNTIME_MAP.get(config.kind, NoRuntimeAction)
    return cls(config)


# ---------------------------------------------------------------------------
# Profile runner
# ---------------------------------------------------------------------------


class ProfileRunner:
    """Runs a Profile: determines active layer and executes its actions."""

    def __init__(self, profile: Profile):
        self.profile = profile
        self._layers = {}
        self._modifiers = {}
        self._wheels = {}
        self._wheel: WheelRuntimeAction | None = None
        self._active_layer = "default"
        self._mouse = None
        self.activity_deadzone = 1.0
        for name, layer in profile.layers.items():
            actions, modifiers, wheels = [], [], []
            for key, config in layer.actions.items():
                if isinstance(config, ModifierAction):
                    modifiers.append((key, config.target_layer))
                    continue
                if config.kind == "none":
                    continue
                action = build_runtime_action(config)
                action._input_name = key
                if isinstance(action, WheelRuntimeAction):
                    wheels.append(action)
                else:
                    actions.append(action)
                if config.kind == "mouse_move":
                    self.activity_deadzone = min(self.activity_deadzone, config.deadzone)
            self._layers[name] = actions
            self._modifiers[name] = modifiers
            self._wheels[name] = wheels
        if self.activity_deadzone == 1.0:
            self.activity_deadzone = profile.settings.mouse_deadzone
        self.last_state: dict[str, Any] | None = None

    def _resolve_layer(self, buttons):
        name = "default"
        visited = set()
        while name not in visited:
            visited.add(name)
            for key, target in self._modifiers.get(name, ()):
                if buttons.get(key) and target in self._layers:
                    name = target
                    break
            else:
                break
        return name

    def update(self, state: dict[str, Any], mouse: Any, keyboard: Any) -> None:
        now = time.perf_counter()
        self._mouse = mouse
        buttons = state["buttons"]
        layer = self._resolve_layer(buttons)
        if self._active_layer != layer:
            for action in self._layers.get(self._active_layer, ()):
                action.deactivate(mouse)
            if self._wheel and self._wheel.visible:
                self._wheel.cancel(state)
            self._active_layer = layer

        # Claim the pointer on the very first frame, regardless of JSON order.
        # One open menu owns it until cancellation/commit and recentering.
        wheel = self._wheel
        if wheel is None:
            for candidate in self._wheels.get(layer, ()):
                if buttons.get(candidate._input_name) and not (
                    self.last_state and self.last_state["buttons"].get(candidate._input_name)
                ):
                    wheel = candidate
                    break
        axes = ()
        if wheel is not None:
            wheel.update(state, self.last_state, mouse, keyboard, now)
            self._wheel = wheel if wheel.grabbing_pointer else None
            axes = wheel.pointer_axes

        for action in self._layers.get(layer, ()):
            if axes:
                if "dx" in axes and action._input_name.removeprefix("DPAD_") in (
                    *DPAD_AXIS_INPUTS["dx"],
                    *DPAD_AXIS_INPUTS["dy"],
                ):
                    action.deactivate(mouse)
                    continue
                if isinstance(action, MouseMoveRuntimeAction) and action.config.x_axis in axes:
                    action.deactivate(mouse)
                    continue
            action.update(state, self.last_state, mouse, keyboard, now)
        self.last_state = state

    def close(self) -> None:
        """End drags, voice capture and overlays on every session exit."""
        for action in self._layers.get(self._active_layer, ()):
            action.deactivate(self._mouse)
        for wheels in self._wheels.values():
            for wheel in wheels:
                wheel.hide()
                wheel.overlay.close()
        self._wheel = None
        self.last_state = None


# ---------------------------------------------------------------------------
# Legacy action stubs (preserved so ACTION_CONFIG.py can still be imported
# and migrated to the new v2 profile format by profile_manager).
# ---------------------------------------------------------------------------


class _LegacyAction:
    def update(self, state, last_state, mouse, keyboard):
        pass


class MouseMoveAction(_LegacyAction):
    def __init__(self, x_axis, y_axis, sensitivity, deadzone):
        self.x_axis = x_axis
        self.y_axis = y_axis
        self.sensitivity = sensitivity
        self.deadzone = deadzone


class ClickAction(_LegacyAction):
    def __init__(self, controller_button, mouse_button):
        self.controller_button = controller_button
        self.mouse_button = mouse_button


class ScrollAction(_LegacyAction):
    def __init__(self, controller_button, scroll_speed, initial_delay, repeat_rate):
        self.controller_button = controller_button
        self.scroll_speed = scroll_speed
        self.initial_delay = initial_delay
        self.repeat_rate = repeat_rate


class AnalogAsButtonScrollAction(_LegacyAction):
    def __init__(self, axis_name, threshold, scroll_speed, initial_delay, repeat_rate):
        self.axis_name = axis_name
        self.threshold = threshold
        self.scroll_speed = scroll_speed
        self.initial_delay = initial_delay
        self.repeat_rate = repeat_rate


class KeyboardAction(_LegacyAction):
    def __init__(self, controller_button, key, modifier=None):
        self.controller_button = controller_button
        self.key = key
        self.modifier = modifier


class ComboKeyAction(_LegacyAction):
    def __init__(self, mod_btn, trigger_btn, key, modifier=None):
        self.mod_btn = mod_btn
        self.trigger_btn = trigger_btn
        self.key = key
        self.modifier = modifier


class UDPCapsWriterAction(_LegacyAction):
    def __init__(self, controller_button):
        self.controller_button = controller_button
