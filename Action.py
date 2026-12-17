"""Compile profile layers and arbitrate the active wheel and pointer."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any

from config_models import (
    DPAD_AXIS_INPUTS,
    ModifierAction,
    Profile,
    WheelAction,
    action_from_dict,
)
from config_models import Action as ActionConfig
from engine.outputs import (
    AnalogScrollRuntimeAction,
    CapsWriterRuntimeAction,
    CommandRuntimeAction,
    KeyRuntimeAction,
    MouseClickRuntimeAction,
    MouseMoveRuntimeAction,
    NoRuntimeAction,
    RuntimeAction,
    ScrollRuntimeAction,
)
from wheel_geometry import direction_to_index
from wheel_overlay import RadialWheelOverlay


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


@dataclass
class RuntimeLayer:
    """The bindings of one layer, compiled once when loading the profile."""

    actions: list[RuntimeAction] = field(default_factory=list)
    modifiers: list[tuple[str, str]] = field(default_factory=list)
    wheels: list[WheelRuntimeAction] = field(default_factory=list)

    def bind(self, key: str, config: ActionConfig):
        if isinstance(config, ModifierAction):
            self.modifiers.append((key, config.target_layer))
        elif config.kind != "none":
            action = build_runtime_action(config)
            action._input_name = key
            if isinstance(action, WheelRuntimeAction):
                self.wheels.append(action)
            else:
                self.actions.append(action)

    def deactivate(self, mouse):
        for action in self.actions:
            action.deactivate(mouse)


class ProfileRunner:
    """Resolve layers and give a menu exclusive use of its pointer while aiming."""

    def __init__(self, profile: Profile):
        self.profile = profile
        self._layers = {"default": RuntimeLayer()}
        self._wheel: WheelRuntimeAction | None = None
        self._active_layer = "default"
        self._mouse = None
        self.moving = False
        self.next_scroll_time = math.inf
        self.activity_deadzone = 1.0
        for name, layer in profile.layers.items():
            compiled = RuntimeLayer()
            for key, config in layer.actions.items():
                compiled.bind(key, config)
                if config.kind == "mouse_move":
                    self.activity_deadzone = min(self.activity_deadzone, config.deadzone)
            self._layers[name] = compiled
        if self.activity_deadzone == 1.0:
            self.activity_deadzone = profile.settings.mouse_deadzone
        self.last_state: dict[str, Any] | None = None

    def _resolve_layer(self, buttons):
        name = "default"
        visited = set()
        while name not in visited:
            visited.add(name)
            for key, target in self._layers[name].modifiers:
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
            self._layers[self._active_layer].deactivate(mouse)
            if self._wheel and self._wheel.visible:
                self._wheel.cancel(state)
            self._active_layer = layer

        # Claim the pointer on the very first frame, regardless of JSON order.
        # One open menu owns it until cancellation/commit and recentering.
        wheel = self._wheel
        if wheel is None:
            for candidate in self._layers[layer].wheels:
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

        self.moving = False
        self.next_scroll_time = math.inf
        for action in self._layers[layer].actions:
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
            if isinstance(action, MouseMoveRuntimeAction) and action.moving:
                self.moving = True
            elif isinstance(action, ScrollRuntimeAction) and action.next_scroll_time is not None:
                self.next_scroll_time = min(self.next_scroll_time, action.next_scroll_time)
        self.last_state = state

    def close(self) -> None:
        """End drags, voice capture and overlays on every session exit."""
        self._layers[self._active_layer].deactivate(self._mouse)
        for layer in self._layers.values():
            for wheel in layer.wheels:
                wheel.hide()
                wheel.overlay.close()
        self._wheel = None
        self.moving = False
        self.next_scroll_time = math.inf
        self.last_state = None
