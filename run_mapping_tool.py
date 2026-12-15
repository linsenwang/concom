"""Interactive hardware mapping. Only an explicit final save changes the profile."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import messagebox, ttk

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "hide"
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from config_models import HardwareMapping, hardware_input_from_value
from GenericController import Devices
from profile_manager import build_default_profile, load_profile, save_profile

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


def save_mapped_profile(mapping: dict) -> str:
    inputs = {k: hardware_input_from_value(v) for k, v in mapping.items() if k != "name" and v}
    if not inputs:
        raise ValueError("还没有记录任何按键")
    profile = load_profile(mapping["name"])
    hardware = HardwareMapping(name=profile.name, inputs=inputs)
    if not any(layer.actions for layer in profile.layers.values()) and not profile.hardware.inputs:
        profile = build_default_profile(hardware)
    profile.hardware = hardware
    return save_profile(profile)


def combine_mapping(name: str, entries: list) -> dict:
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


def run_mapping_tool():
    root = tk.Tk()
    root.title("手柄映射")
    root.geometry("540x300")
    root.resizable(False, False)
    panel = ttk.Frame(root, padding=24)
    panel.pack(fill="both", expand=True)
    title = ttk.Label(panel, text="检测手柄…", anchor="center")
    title.pack(fill="x", pady=8)
    progress = ttk.Progressbar(panel, maximum=len(TASKS))
    progress.pack(fill="x", pady=8)
    prompt = ttk.Label(panel, font=("PingFang SC", 20, "bold"), anchor="center")
    prompt.pack(fill="x", pady=12)
    note = ttk.Label(panel, anchor="center")
    note.pack(fill="x", pady=8)
    row = ttk.Frame(panel)
    row.pack(pady=10)
    devices = Devices()
    instance = None
    entries = []
    keys = tuple(TASKS)

    def refresh():
        ready = instance is not None
        n = len(entries)
        done = n == len(keys)
        progress["value"] = n
        back.configure(state="normal" if n else "disabled")
        skip.configure(state="normal" if ready and not done else "disabled")
        save.configure(state="normal" if done and any(entries) else "disabled")
        if not ready:
            title.configure(text="硬件映射")
            prompt.configure(text="按任意键选择手柄" if devices.connected else "等待手柄连接…")
            note.configure(text="关闭窗口或按 Esc 取消，不会修改配置。")
        else:
            title.configure(text=devices.connected[instance].get_name())
            if done:
                prompt.configure(text=f"已记录 {sum(map(bool, entries))} / {n} 项")
                note.configure(text="保存将替换这台手柄的硬件映射，保留原有动作和设置。")
            else:
                prompt.configure(text=f"{n + 1} / {len(keys)}    {TASKS[keys[n]]}")
                note.configure(text="松开后再进行下一步。跳过的按键将不再映射。")

    def commit():
        if not save.instate(["!disabled"]):
            return
        try:
            name = devices.connected[instance].get_name()
            path = save_mapped_profile(combine_mapping(name, entries))
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法保存", str(exc))
            return
        print(f"已保存硬件映射 · {path}")
        root.destroy()

    def step(add):
        if add and instance is not None and len(entries) < len(keys):
            entries.append(None)
        elif not add and entries:
            entries.pop()
        refresh()

    back = ttk.Button(row, text="上一步 ⌫", command=lambda: step(False))
    skip = ttk.Button(row, text="跳过 S", command=lambda: step(True))
    save = ttk.Button(row, text="保存映射", command=commit, default="active")
    for button in (back, skip, save):
        button.pack(side="left", padx=4)
    root.bind("<Escape>", lambda _: root.destroy())
    root.bind("<BackSpace>", lambda _: step(False))
    root.bind("<s>", lambda _: step(True))
    root.bind("<Return>", lambda _: commit())

    def poll():
        nonlocal instance
        events = devices.pump()
        if instance is not None and instance not in devices.connected:
            instance = None
            entries.clear()
            refresh()
        for event in events:
            if event.type in (pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED):
                refresh()
            if instance is None:
                if event.type == pygame.JOYBUTTONDOWN and event.instance_id in devices.connected:
                    instance = event.instance_id
                    refresh()
                    break
            elif getattr(event, "instance_id", None) == instance and len(entries) < len(keys):
                candidate = detect(keys[len(entries)], event, entries)
                if candidate:
                    entries.append(candidate)
                    refresh()
                    break
        root.after(12, poll)

    refresh()
    root.after(20, poll)
    try:
        root.mainloop()
    finally:
        pygame.quit()


if __name__ == "__main__":
    import sys

    from main import main

    sys.argv.append("--map")
    main()
