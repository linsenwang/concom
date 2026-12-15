"""Capture one physical input and plan an edit without changing any action layer."""

from __future__ import annotations

from config_models import AxisMapping, ButtonMapping, DirectionMapping, HardwareMapping

STICKS = {"LEFT_STICK": "LS", "RIGHT_STICK": "RS"}
STICK_AXES = {"lx", "ly", "rx", "ry"}


def input_key(key: str, hardware: HardwareMapping) -> str:
    if key in ("UP", "DOWN", "LEFT", "RIGHT") and not hardware.get(key):
        return "DPAD_" + key
    if key in ("LT", "RT") and not hardware.get(key):
        return key.lower()
    return STICKS.get(key, key)


def display_name(key: str) -> str:
    return {"LS": "L3", "RS": "R3", "UP": "↑", "DOWN": "↓", "LEFT": "←", "RIGHT": "→"}.get(
        key.removeprefix("DPAD_"), key.upper()
    )


def describe(hw) -> str:
    if isinstance(hw, ButtonMapping):
        return f"实体键 {hw.index}"
    if isinstance(hw, AxisMapping):
        return f"扳机轴 {hw.index}"
    if isinstance(hw, DirectionMapping):
        if hw.source == "axis":
            return f"方向轴 {hw.index} {'+' if hw.sign > 0 else '−'}"
        labels = ("←", "→") if hw.source == "hat_x" else ("↓", "↑")
        return f"十字键 {hw.index} {labels[hw.sign > 0]}"
    return "未绑定"


def capture_event(event, instance, hardware: HardwareMapping, target: str):
    """Listen only to the selected SDL instance. Ignore drift, releases and diagonals."""
    import pygame

    if getattr(event, "instance_id", None) != instance:
        return None
    if event.type == pygame.JOYBUTTONDOWN:
        return ButtonMapping(index=event.button)
    if event.type == pygame.JOYHATMOTION:
        x, y = event.value
        if abs(x) + abs(y) == 1:
            return DirectionMapping("hat_x" if x else "hat_y", event.hat, x or y)
    if event.type == pygame.JOYAXISMOTION and abs(event.value) >= 0.8:
        axis = AxisMapping(index=event.axis)
        if any(hardware.get(k) == axis for k in STICK_AXES):
            return None
        inputs = hardware.individual_inputs()
        if any(
            isinstance(hw, DirectionMapping) and hw.source == "axis" and hw.index == event.axis
            for hw in inputs.values()
        ):
            return DirectionMapping("axis", event.axis, 1 if event.value > 0 else -1)
        if event.value > 0 and (axis in inputs.values() or target.lower() in ("lt", "rt")):
            return axis
    return None


def plan_binding(hardware: HardwareMapping, target: str, candidate):
    """Return proposed mapping and a conflict prompt. Swaps preserve both logical actions."""
    inputs = hardware.individual_inputs()
    old = inputs.get(target)
    if old == candidate:
        return hardware, ""
    owners = [key for key, hw in inputs.items() if hw == candidate and key != target]
    if len(owners) > 1 or STICK_AXES.intersection(owners):
        raise ValueError("此输入被多个按键或摇杆占用，请使用完整映射。")
    # Keep compact hardware formats intact for edits unrelated to the d-pad.
    if not isinstance(old, DirectionMapping) and not isinstance(candidate, DirectionMapping):
        inputs = hardware.inputs.copy()
    prompt = ""
    if owners:
        owner = owners[0]
        source, destination = display_name(owner), display_name(target)
        if old is None:
            inputs.pop(owner)
            prompt = f"{describe(candidate)} 已绑定到 {source}。要改绑到 {destination} 并让 {source} 暂时空出来吗？"
        else:
            inputs[owner] = old
            prompt = f"{describe(candidate)} 已绑定到 {source}。要交换 {source} 和 {destination} 的实体按键吗？"
    inputs[target] = candidate
    return HardwareMapping(name=hardware.name, inputs=inputs), prompt
