"""Physical inputs and the legacy compact d-pad representation."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ButtonMapping:
    kind: str = "button"
    index: int = 0


@dataclass
class AxisMapping:
    kind: str = "axis"
    index: int = 0


@dataclass
class HatMapping:
    kind: str = "hat"
    index: int = 0


@dataclass
class DpadAxesMapping:
    kind: str = "axes"
    x_axis: int = 0
    y_axis: int = 0


@dataclass
class DirectionMapping:
    """A single side of a physical axis or hat, usable as a button."""

    source: str
    index: int
    sign: int
    kind: str = "direction"

    def __post_init__(self):
        if self.source not in ("axis", "hat_x", "hat_y") or self.sign not in (-1, 1):
            raise ValueError("无效的方向映射")


HardwareInput = ButtonMapping | AxisMapping | HatMapping | DpadAxesMapping | DirectionMapping


HARDWARE_DISPATCH = {
    "button": ButtonMapping,
    "axis": AxisMapping,
    "hat": HatMapping,
    "axes": DpadAxesMapping,
    "direction": DirectionMapping,
}


def hardware_input_from_value(value: Any) -> HardwareInput | None:
    """Parse old list/dict formats and new dataclass dicts into a hardware input."""
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        if value[0] not in ("button", "axis", "hat"):
            return None
        value = {"kind": value[0], "index": value[1]}

    if isinstance(value, dict):
        kind = value.get("type") or value.get("kind")
        if kind == "direction":
            return DirectionMapping(value["source"], int(value["index"]), int(value["sign"]))
        if kind == "axes":
            return DpadAxesMapping(x_axis=int(value["x_axis"]), y_axis=int(value["y_axis"]))
        if kind in ("button", "axis", "hat"):
            return HARDWARE_DISPATCH[kind](index=int(value["index"]))
        return None

    return value if isinstance(value, HardwareInput) else None


def hardware_input_to_value(hw: HardwareInput | None) -> Any | None:
    if hw is None:
        return None
    if isinstance(hw, DirectionMapping):
        return asdict(hw)
    return (
        [hw.kind, hw.index]
        if hw.kind != "axes"
        else {
            "type": "axes",
            "x_axis": hw.x_axis,
            "y_axis": hw.y_axis,
        }
    )


# The d-pad reaches the runtime both as four buttons (UP/DOWN/LEFT/RIGHT) and
# as a pair of axes ("dx"/"dy"), so a wheel menu can be aimed with it.  Each
# axis is derived from the two buttons listed here, which is why a wheel aimed
# with the d-pad has to mute those buttons' own bindings while it is open.
DPAD_AXIS_INPUTS: dict[str, tuple[str, str]] = {
    "dx": ("RIGHT", "LEFT"),
    "dy": ("UP", "DOWN"),
}


@dataclass
class HardwareMapping:
    name: str = ""
    # Logical input name -> hardware input
    inputs: dict[str, HardwareInput | None] = field(default_factory=dict)

    def individual_inputs(self) -> dict[str, HardwareInput | None]:
        """Expand the legacy shared d-pad without modifying the saved profile."""
        inputs = self.inputs.copy()
        pad = inputs.pop("dpad", None)
        for axis, directions in DPAD_AXIS_INPUTS.items():
            for sign, direction in zip((1, -1), directions):
                if isinstance(pad, DpadAxesMapping):
                    hw = (
                        DirectionMapping("axis", pad.x_axis, sign)
                        if axis == "dx"
                        else DirectionMapping("axis", pad.y_axis, -sign)
                    )
                elif isinstance(pad, HatMapping):
                    hw = DirectionMapping("hat_x" if axis == "dx" else "hat_y", pad.index, sign)
                else:
                    continue
                inputs.setdefault("DPAD_" + direction, hw)
        return inputs

    def get(self, name: str) -> HardwareInput | None:
        return self.inputs.get(name)

    def set(self, name: str, value: HardwareInput | None) -> None:
        self.inputs[name] = value
