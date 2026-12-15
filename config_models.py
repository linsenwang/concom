"""Data models for the unified controller profile format."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

PROFILE_VERSION = 2


# ---------------------------------------------------------------------------
# Hardware mapping
# ---------------------------------------------------------------------------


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
    if value is None:
        return None

    if isinstance(value, dict):
        kind = value.get("type") or value.get("kind")
        if kind == "button":
            return ButtonMapping(index=int(value["index"]))
        if kind == "axis":
            return AxisMapping(index=int(value["index"]))
        if kind == "hat":
            return HatMapping(index=int(value["index"]))
        if kind == "direction":
            return DirectionMapping(value["source"], int(value["index"]), int(value["sign"]))
        if kind == "axes":
            return DpadAxesMapping(
                x_axis=int(value["x_axis"]),
                y_axis=int(value["y_axis"]),
            )
        return None

    if isinstance(value, (list, tuple)) and len(value) >= 2:
        kind = value[0]
        if kind == "button":
            return ButtonMapping(index=int(value[1]))
        if kind == "axis":
            return AxisMapping(index=int(value[1]))
        if kind == "hat":
            return HatMapping(index=int(value[1]))
        return None

    if isinstance(value, HardwareInput):
        return value

    return None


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


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


@dataclass
class NoAction:
    kind: str = "none"


@dataclass
class MouseClickAction:
    kind: str = "mouse_click"
    button: str = "left"  # left, right, middle


@dataclass
class MouseMoveAction:
    kind: str = "mouse_move"
    x_axis: str = "lx"
    y_axis: str = "ly"
    sensitivity: float = 24.0
    deadzone: float = 0.15


@dataclass
class ScrollAction:
    kind: str = "scroll"
    direction: int = -1  # positive or negative speed
    speed: int = 15
    initial_delay: float = 0.3
    repeat_rate: float = 0.05


@dataclass
class AnalogScrollAction:
    kind: str = "analog_scroll"
    axis: str = "lt"
    threshold: float = 0.01
    direction: int = -1
    speed: int = 15
    initial_delay: float = 0.3
    repeat_rate: float = 0.05


@dataclass
class KeyAction:
    kind: str = "key"
    key: str = ""
    modifiers: list[str] = field(default_factory=list)


@dataclass
class ModifierAction:
    kind: str = "modifier"
    target_layer: str = "layer_1"


@dataclass
class CapsWriterAction:
    kind: str = "caps_writer"


@dataclass
class CommandAction:
    kind: str = "command"
    command: str = ""


def segment_width(value: Any) -> float:
    """Coerce a petal's share to a usable float; 0 means "never picked"."""
    try:
        width = float(value)
    except (TypeError, ValueError):
        return 1.0
    if not 0.0 <= width < float("inf"):  # rejects NaN, inf and negatives
        return 1.0
    return width


@dataclass
class WheelSegment:
    """One petal of a wheel menu: a label, a nested action dict, and its share.

    ``width`` is a relative share: a petal takes ``width / sum(widths)`` of the
    circle, so 2.0 is twice as wide as 1.0 and 0.5 half as wide.
    """

    label: str = ""
    action: dict[str, Any] = field(default_factory=dict)
    width: float = 1.0

    def __post_init__(self) -> None:
        self.width = segment_width(self.width)


@dataclass
class WheelAction:
    """Hold the bound button to show a radial menu, aim and return to centre to fire."""

    kind: str = "wheel"
    segments: list[WheelSegment] = field(default_factory=list)
    pointer_x: str = "lx"
    pointer_y: str = "ly"
    deadzone: float = 0.45


Action = (
    NoAction
    | MouseClickAction
    | MouseMoveAction
    | ScrollAction
    | AnalogScrollAction
    | KeyAction
    | ModifierAction
    | CapsWriterAction
    | CommandAction
    | WheelAction
)


ACTION_DISPATCH: dict[str, type] = {
    "none": NoAction,
    "mouse_click": MouseClickAction,
    "mouse_move": MouseMoveAction,
    "scroll": ScrollAction,
    "analog_scroll": AnalogScrollAction,
    "key": KeyAction,
    "modifier": ModifierAction,
    "caps_writer": CapsWriterAction,
    "command": CommandAction,
    "wheel": WheelAction,
}


def wheel_segments_from_value(value: Any) -> list[WheelSegment]:
    """Normalise a wheel's petals from JSON (list of {label, action} dicts)."""
    segments: list[WheelSegment] = []
    if not isinstance(value, (list, tuple)):
        return segments
    for item in value:
        if isinstance(item, WheelSegment):
            segments.append(item)
            continue
        if not isinstance(item, dict):
            continue
        action = item.get("action")
        segments.append(
            WheelSegment(
                label=str(item.get("label", "")),
                action=action if isinstance(action, dict) else {},
                width=item.get("width", 1.0),
            )
        )
    return segments


def action_from_dict(d: dict[str, Any] | None) -> Action:
    if not d:
        return NoAction()
    kind = d.get("kind") or d.get("type") or "none"
    if kind == "wheel":
        return WheelAction(
            segments=wheel_segments_from_value(d.get("segments", [])),
            pointer_x=str(d.get("pointer_x", "lx")),
            pointer_y=str(d.get("pointer_y", "ly")),
            deadzone=float(d.get("deadzone", 0.45)),
        )
    cls = ACTION_DISPATCH.get(kind, NoAction)
    # Remove discriminator fields used in old formats if any
    data = {k: v for k, v in d.items() if k not in ("kind", "type")}
    try:
        return cls(**data)
    except TypeError:
        return NoAction()


def action_to_dict(action: Action) -> dict[str, Any]:
    d = asdict(action)
    d["kind"] = d.pop("kind", action.kind)
    if action.kind == "wheel":
        # Only spell out shares that differ from the default, so a hand-written
        # profile keeps its shape after a round-trip through the configurator.
        for segment in d.get("segments", []):
            if segment.get("width") == 1.0:
                segment.pop("width", None)
    return d


# ---------------------------------------------------------------------------
# Layer & Profile
# ---------------------------------------------------------------------------


@dataclass
class Layer:
    name: str = "default"
    actions: dict[str, Action] = field(default_factory=dict)


@dataclass
class ProfileSettings:
    mouse_sensitivity: float = 24.0
    mouse_deadzone: float = 0.15
    scroll_initial_delay: float = 0.3
    scroll_repeat_rate: float = 0.05
    # Input poll period in seconds. Raising the rate only makes the pointer
    # smoother; it does not change how fast it travels.  500 Hz (0.002) costs
    # roughly a point of CPU more than 250 Hz, and that is worth paying: at
    # 4 ms the cursor visibly stutters even though the loop's timing is just as
    # regular.  Lower it to trade smoothness for CPU.
    poll_interval: float = 0.002
    idle_timeout: float = 600.0
    idle_action: str = "standby"  # standby waits for reconnection, exit stops PM2

    def validate(self) -> None:
        check_number("空闲秒数", self.idle_timeout, 0)
        check_number("轮询间隔（秒）", self.poll_interval, 0.001, 0.05)
        if self.idle_action not in ("standby", "exit"):
            raise ValueError("超时动作应为 standby 或 exit")
        check_number("鼠标灵敏度", self.mouse_sensitivity, 0)
        check_number("鼠标死区", self.mouse_deadzone, 0, 1)
        check_number("首次延迟", self.scroll_initial_delay, 0)
        check_number("滚轮间隔", self.scroll_repeat_rate, 0.001)


@dataclass
class Profile:
    version: int = PROFILE_VERSION
    name: str = ""
    hardware: HardwareMapping = field(default_factory=HardwareMapping)
    settings: ProfileSettings = field(default_factory=ProfileSettings)
    layers: dict[str, Layer] = field(default_factory=lambda: {"default": Layer()})

    def get_default_layer(self) -> Layer:
        return self.layers.setdefault("default", Layer(name="default"))

    def get_or_create_layer(self, name: str) -> Layer:
        if name not in self.layers:
            self.layers[name] = Layer(name=name)
        return self.layers[name]

    def get_action(self, layer_name: str, input_name: str) -> Action:
        layer = self.layers.get(layer_name)
        if layer is None:
            return NoAction()
        return layer.actions.get(input_name, NoAction())

    def set_action(self, layer_name: str, input_name: str, action: Action) -> None:
        layer = self.get_or_create_layer(layer_name)
        layer.actions[input_name] = action


def check_number(label: str, value: float, minimum: float, maximum: float = math.inf) -> None:
    if (
        type(value) not in (float, int)
        or not minimum <= value <= maximum
        or (isinstance(value, float) and not math.isfinite(value))
    ):
        limits = f"{minimum:g} 到 {maximum:g}" if math.isfinite(maximum) else f"至少 {minimum:g}"
        raise ValueError(f"{label}应为{limits} 的数字")


MODIFIER_NAMES = {"cmd", "alt", "ctrl", "shift"}
MODIFIER_NAMES.update({k + suffix for k in MODIFIER_NAMES for suffix in ("_r", "_l")})
KEY_NAMES = (
    MODIFIER_NAMES
    | {
        "alt_gr",
        "backspace",
        "caps_lock",
        "delete",
        "down",
        "end",
        "enter",
        "esc",
        "home",
        "left",
        "page_down",
        "page_up",
        "right",
        "space",
        "tab",
        "up",
        "media_play_pause",
        "media_volume_mute",
        "media_volume_down",
        "media_volume_up",
        "media_previous",
        "media_next",
        "media_eject",
    }
    | {f"f{i}" for i in range(1, 21)}
)


def validate_action(action: Action) -> None:
    if isinstance(action, MouseMoveAction):
        check_number("灵敏度", action.sensitivity, 0)
        check_number("死区", action.deadzone, 0, 1)
        if (action.x_axis, action.y_axis) not in (("lx", "ly"), ("rx", "ry"), ("dx", "dy")):
            raise ValueError("鼠标移动轴无效")
    if isinstance(action, (ScrollAction, AnalogScrollAction)):
        check_number("速度", action.speed, 0)
        if action.direction not in (-1, 1):
            raise ValueError("滚动方向应为 -1 或 1")
        check_number("首次延迟", action.initial_delay, 0)
        check_number("重复间隔", action.repeat_rate, 0.001)
    if isinstance(action, AnalogScrollAction):
        if action.axis not in ("lt", "rt", "lx", "ly", "rx", "ry"):
            raise ValueError("模拟滚轮轴无效")
        check_number("阈值", action.threshold, -1, 1)
        if action.threshold == 0:
            raise ValueError("阈值为 0 会持续滚动，请设为非零值")
    if isinstance(action, KeyAction):
        if not isinstance(action.key, str) or not action.key.strip():
            raise ValueError("请填写键名")
        if len(action.key) != 1 and action.key not in KEY_NAMES:
            raise ValueError(f"未知键名「{action.key}」，请填写单个字符或有效的按键名称")
        if not isinstance(action.modifiers, list) or any(
            not isinstance(key, str) or key not in MODIFIER_NAMES for key in action.modifiers
        ):
            raise ValueError("修饰键无效")
    if isinstance(action, MouseClickAction) and action.button not in ("left", "right", "middle"):
        raise ValueError("鼠标按键应为 left、right 或 middle")
    if isinstance(action, CommandAction) and (
        not isinstance(action.command, str) or not action.command.strip()
    ):
        raise ValueError("请填写命令")
    if isinstance(action, ModifierAction) and (
        not isinstance(action.target_layer, str) or not action.target_layer.strip()
    ):
        raise ValueError("请填写目标层")
    if isinstance(action, WheelAction):
        check_number("转轮死区", action.deadzone, 0.01, 1)
        if (action.pointer_x, action.pointer_y) not in (("lx", "ly"), ("rx", "ry"), ("dx", "dy")):
            raise ValueError("转轮瞄准轴无效")
        if not action.segments or not any(seg.width > 0 for seg in action.segments):
            raise ValueError("请至少保留一个占比大于 0 的分支")
        for index, seg in enumerate(action.segments, 1):
            try:
                kind = seg.action.get("kind", seg.action.get("type", "none"))
                if kind not in ("key", "mouse_click", "command", "none"):
                    raise ValueError("分支仅支持按键、点击、命令或留空")
                nested = action_from_dict(seg.action)
                if nested.kind != kind:
                    raise ValueError("分支动作字段无效")
                validate_action(nested)
            except ValueError as exc:
                raise ValueError(f"第 {index} 项 · {exc}") from exc
