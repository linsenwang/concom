"""Guided hardware capture, with no Tk event-loop dependencies."""

from __future__ import annotations

from dataclasses import dataclass, field

TASKS = {
    "A": "按下 A 键",
    "B": "按下 B 键",
    "X": "按下 X 键",
    "Y": "按下 Y 键",
    "LB": "按下左肩键 L1",
    "RB": "按下右肩键 R1",
    "MENU": "按下菜单键 Menu / Back",
    "HOME": "按下主页键 Home / Start",
    "LS": "按下左摇杆 L3",
    "RS": "按下右摇杆 R3",
    "lt": "按到底左扳机 L2",
    "rt": "按到底右扳机 R2",
    "lx": "将左摇杆推到最右",
    "ly": "将左摇杆推到最下",
    "rx": "将右摇杆推到最右",
    "ry": "将右摇杆推到最下",
    "DPAD_UP": "按十字键上",
    "DPAD_DOWN": "按十字键下",
    "DPAD_LEFT": "按十字键左",
    "DPAD_RIGHT": "按十字键右",
}
DIRECTIONS = {"DPAD_UP": (0, 1), "DPAD_DOWN": (0, -1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}


KEYS = tuple(TASKS)


def combine_mapping(name: str, entries: list) -> dict:
    if len(entries) != len(KEYS):
        raise ValueError("请先录完或跳过剩余按键")
    result = {"name": name}
    result.update({k: v for k, v in zip(TASKS, entries) if k not in DIRECTIONS and v})
    dpad = entries[-4:]
    if all(not item or item[0] == "button" for item in dpad):
        result.update({k: v for k, v in zip(DIRECTIONS, dpad) if v})
    elif all(item and item[0] == "hat" for item in dpad) and len(set(dpad)) == 1:
        result["dpad"] = dpad[0]
    elif (
        all(item and item[0] == "axis" for item in dpad)
        and dpad[0] == dpad[1]
        and dpad[2] == dpad[3]
        and dpad[0] != dpad[2]
    ):
        result["dpad"] = {"type": "axes", "x_axis": dpad[2][1], "y_axis": dpad[0][1]}
    else:
        raise ValueError("十字键方向不一致，请返回重录四个方向。")
    return result


def detect(key, event, entries):
    from engine.sdl import pygame

    if event.type == pygame.JOYBUTTONDOWN and key not in ("lx", "ly", "rx", "ry"):
        candidate = ("button", event.button)
        return candidate if candidate not in entries else None
    if event.type == pygame.JOYHATMOTION and DIRECTIONS.get(key) == event.value:
        return ("hat", event.hat)
    if event.type == pygame.JOYAXISMOTION and (key.islower() or key in DIRECTIONS):
        sign = -1 if key in ("DPAD_UP", "DPAD_LEFT") else 1
        if sign * event.value < 0.8:
            return None
        candidate = ("axis", event.axis)
        # Opposite directions on one axis share an index. Repeated events at
        # full deflection must not fill the next step.
        if candidate not in entries or (
            key in ("DPAD_DOWN", "DPAD_RIGHT") and entries[-1] == candidate
        ):
            return candidate
    return None


@dataclass
class MappingSession:
    """Bind to one SDL instance. Its removal discards the incomplete recording."""

    instance: int | None = None
    entries: list = field(default_factory=list)

    @property
    def done(self):
        return len(self.entries) == len(KEYS)

    def skip(self):
        if self.instance is not None and not self.done:
            self.entries.append(None)

    def undo(self):
        if self.entries:
            self.entries.pop()

    def consume(self, connected, events) -> bool:
        """Return whether the UI needs refreshing. Accept at most one input per batch."""
        from engine.sdl import pygame

        changed = False
        if self.instance is not None and self.instance not in connected:
            self.instance = None
            self.entries.clear()
            changed = True
        for event in events:
            if event.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED):
                changed = True
            if self.instance is None:
                if event.type == pygame.JOYBUTTONDOWN and event.instance_id in connected:
                    self.instance = event.instance_id
                    return True
            elif getattr(event, "instance_id", None) == self.instance and not self.done:
                candidate = detect(KEYS[len(self.entries)], event, self.entries)
                if candidate:
                    self.entries.append(candidate)
                    return True
        return changed
