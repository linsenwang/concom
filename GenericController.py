"""Joystick input reader built around the unified hardware mapping."""

from __future__ import annotations

from typing import Any

import pygame

from config_models import (
    AxisMapping,
    ButtonMapping,
    DirectionMapping,
    HardwareMapping,
)


class Devices:
    """One SDL owner on the main thread. Device indices change, instance IDs don't."""

    def __init__(self) -> None:
        if not pygame.display.get_init():
            pygame.display.init()
        if not pygame.joystick.get_init():
            pygame.joystick.init()
        self.connected: dict[int, Any] = {}
        self._refresh()

    def _refresh(self) -> None:
        attached = {}
        for index in range(pygame.joystick.get_count()):
            try:
                joy = pygame.joystick.Joystick(index)
                attached[joy.get_instance_id()] = joy
            except pygame.error:
                # Removed between get_count and open. Retry on the next pump.
                continue
        self.connected = attached

    def pump(self) -> list:
        try:
            events = pygame.event.get()
            changed = any(e.type in (pygame.JOYDEVICEREMOVED, pygame.JOYDEVICEADDED) for e in events)
            if changed or len(self.connected) != pygame.joystick.get_count():
                self._refresh()
            return events
        except (SystemError, pygame.error, KeyError):
            # SDL can drop the removal event during rapid reconnects.
            pygame.event.clear()
            self._refresh()
            return []


class GenericController:
    """Translate one already-open joystick. Never switch hardware under a profile."""

    def __init__(self, hardware: HardwareMapping, joy: Any):
        if not hardware or not hardware.inputs:
            raise ValueError("必须提供有效的硬件映射")
        self.active_joy = joy
        self._num_buttons = joy.get_numbuttons()
        self._num_axes = joy.get_numaxes()
        self._num_hats = joy.get_numhats()
        self.trigger_initialized = {"lt": False, "rt": False}

        inputs = hardware.individual_inputs()
        self.button_map = {
            name: hw.index
            for name, hw in inputs.items()
            if isinstance(hw, ButtonMapping) and 0 <= hw.index < self._num_buttons
        }
        self.axis_map = {
            name: hw.index
            for name, hw in inputs.items()
            if isinstance(hw, AxisMapping) and 0 <= hw.index < self._num_axes
        }
        self.directions = {
            name: hw
            for name, hw in inputs.items()
            if isinstance(hw, DirectionMapping)
            and 0 <= hw.index < (self._num_axes if hw.source == "axis" else self._num_hats)
        }

    def read(self) -> dict[str, Any]:
        joy = self.active_joy
        buttons = {name: bool(joy.get_button(index)) for name, index in self.button_map.items()}

        for name, hw in self.directions.items():
            if hw.source == "axis":
                raw = joy.get_axis(hw.index)
            else:
                raw = joy.get_hat(hw.index)[0 if hw.source == "hat_x" else 1]
            buttons[name] = raw * hw.sign > 0.5

        axes = {}
        for axis_name, i in self.axis_map.items():
            value = joy.get_axis(i)
            if axis_name not in ("lx", "ly", "rx", "ry", "lt", "rt"):
                # A physical trigger can also be bound to a digital action.
                buttons[axis_name] = value > 0.5
                continue
            if axis_name in ("lt", "rt"):
                # Some Xbox drivers report a spurious half-press until the first event.
                if value == 0 and not self.trigger_initialized[axis_name]:
                    value = -1.0
                else:
                    self.trigger_initialized[axis_name] = True
                value = (value + 1.0) / 2.0
            if axis_name in ("ly", "ry"):
                value *= -1
            axes[axis_name] = value

        for trigger in ("lt", "rt"):
            name = trigger.upper()
            digital = buttons.get(trigger, False) or buttons.get(name, False)
            axes.setdefault(trigger, float(digital))
            buttons[name] = digital or axes[trigger] >= 0.5

        for direction in ("UP", "DOWN", "LEFT", "RIGHT"):
            buttons[direction] = buttons.get(direction, False) or buttons.get(
                "DPAD_" + direction, False
            )
        dx = float(buttons["RIGHT"]) - float(buttons["LEFT"])
        dy = float(buttons["UP"]) - float(buttons["DOWN"])

        return {
            "buttons": buttons,
            "lt": axes["lt"],
            "rt": axes["rt"],
            "lx": axes.get("lx", 0.0),
            "ly": axes.get("ly", 0.0),
            "rx": axes.get("rx", 0.0),
            "ry": axes.get("ry", 0.0),
            "dx": dx,
            "dy": dy,
        }
