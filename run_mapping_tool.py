"""Interactive hardware mapping. Only an explicit final save changes the profile."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from config_models import HardwareMapping, hardware_input_from_value
from editor.mapping import KEYS, TASKS, MappingSession, combine_mapping
from profile_manager import build_default_profile, load_profile, save_profile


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


def run_mapping_tool():
    from engine.sdl import Devices, pygame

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
    session = MappingSession()

    def refresh():
        instance, entries = session.instance, session.entries
        ready = instance is not None
        n = len(entries)
        done = session.done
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
                prompt.configure(text=f"{n + 1} / {len(KEYS)}    {TASKS[KEYS[n]]}")
                note.configure(text="松开后再进行下一步。跳过的按键将不再映射。")

    def commit():
        if not save.instate(["!disabled"]):
            return
        try:
            name = devices.connected[session.instance].get_name()
            path = save_mapped_profile(combine_mapping(name, session.entries))
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法保存", str(exc))
            return
        print(f"已保存硬件映射 · {path}")
        root.destroy()

    def step(add):
        if add:
            session.skip()
        else:
            session.undo()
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
        events = devices.pump()
        if session.consume(devices.connected, events):
            refresh()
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
