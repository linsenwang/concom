"""Offline-first profile editor. SDL and Tk share the main thread."""

from __future__ import annotations

import tkinter as tk
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
from tkinter import messagebox, ttk

from bluetooth import canonical_name
from button_binding import (
    capture_event,
    describe,
    display_name,
    input_key,
    plan_binding,
)
from config_models import ModifierAction
from editor import pad, theme
from editor.form import ActionForm
from editor.pad import CONTROLS, HEIGHT, WIDTH
from editor.theme import DARK, FONT, LIGHT, combo
from editor.values import (
    ACTIONS,
    POLICIES,
    action_for_kind,
    edited_settings,
    wheel_action_to_spec,
    wheel_spec_to_action,
)
from profile_manager import (
    file_stamp,
    list_profiles,
    load_profile,
    profile_path,
    save_profile,
)
from runtime_lock import suspend_output

__all__ = ["ConfigApp", "run_config_gui", "wheel_action_to_spec", "wheel_spec_to_action"]


class ConfigApp:
    def __init__(self, profile, *, auto_select=False):
        self.root = tk.Tk()
        self.root.title("Controller Companion  ·  手柄配置")
        self.colors = DARK if theme.is_dark(self.root) else LIGHT
        self.root.configure(bg=self.colors.paper)
        self.root.after(750, self._watch_appearance)
        self.root.minsize(1090, 730)
        self.auto_select = False
        self.devices = self.reader = self.instance = None
        self.live = set()
        self.preview = False
        self.preview_index = -1
        self.preview_timer = None
        self.connecting = None
        self.mapper = None
        self.capture_timer = None
        self.binding_history = []
        self._guard = ExitStack()
        self.testing = False
        self._pad_aiming = False
        theme.apply_style(self.colors)
        self._build()
        self._load(profile)
        self.auto_select = auto_select
        self.root.protocol("WM_DELETE_WINDOW", self._close)
        self.root.bind("<Escape>", lambda _: self._cancel_capture())
        self.root.bind("<FocusIn>", lambda e: self._testing(True))
        self.root.bind("<FocusOut>", lambda e: self.root.after_idle(self._check_focus))
        self.root.bind("<Unmap>", lambda e: self._testing(False) if e.widget == self.root else None)
        for shortcut in ("<Command-s>", "<Control-s>"):
            self.root.bind(shortcut, lambda _e: self._save())
        self.root.after(120, self._poll)

    def _label(self, parent, text, *, size=13, color=None, bold=False):
        return tk.Label(
            parent,
            text=text,
            fg=color or self.colors.ink,
            bg=parent["bg"],
            font=(FONT, size, "bold" if bold else "normal"),
            anchor="w",
        )

    def _card(self, parent):
        return tk.Frame(parent, bg=self.colors.panel, padx=18, pady=14)

    def _watch_appearance(self):
        colors = DARK if theme.is_dark(self.root) else LIGHT
        if colors != self.colors:
            self._recolor(colors)
        self.root.after(750, self._watch_appearance)

    def _recolor(self, colors):
        theme.recolor(self.root, self.colors, colors)
        self.colors = self.form.colors = colors
        if self.preview:
            self._render_preview()
        else:
            self._draw_pad()

    def _build(self):
        header = self._card(self.root)
        header.pack(fill="x")
        self._label(header, "手柄配置", size=20, bold=True).pack(side="left", padx=(2, 22))
        self.name_var = tk.StringVar()
        self.profiles = combo(header, self.name_var, [], self._switch_profile, width=30)
        self.profiles.pack(side="left")
        self.status = self._label(header, "正在检测…", color=self.colors.secondary)
        self.status.pack(side="left", padx=14)
        ttk.Button(
            header, text="保存配置", command=self._save, style="Primary.TButton", default="active"
        ).pack(side="right")
        self.connect_btn = ttk.Button(header, text="连接蓝牙", command=self._connect)
        self.connect_btn.pack(side="right", padx=10)
        self.feedback = self._label(header, "", color=self.colors.secondary)
        self.feedback.pack(side="right", padx=4)

        body = tk.Frame(self.root, bg=self.colors.paper)
        body.pack(fill="both", expand=True, padx=18, pady=16)
        left = tk.Frame(body, bg=self.colors.paper)
        left.pack(side="left", fill="y", padx=(0, 16))
        self.canvas = tk.Canvas(
            left,
            width=WIDTH,
            height=HEIGHT,
            bg=self.colors.surface,
            highlightthickness=0,
            cursor="hand2",
        )
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<Motion>", self._hover)
        self.canvas.bind("<Leave>", lambda e: self._preview_select(-1))
        binding = tk.Frame(left, bg=self.colors.surface, padx=14, pady=8)
        binding.pack(fill="x")
        self.learn_btn = ttk.Button(binding, text="绑定实体键", command=self._learn)
        self.learn_btn.pack(side="right")
        self.undo_binding_btn = ttk.Button(binding, text="撤销绑定", command=self._undo_binding)
        self.undo_binding_btn.pack(side="right", padx=(4, 6))
        self.binding_text = self._label(binding, "", size=13, bold=True)
        self.binding_text.pack(side="left", fill="x", expand=True)
        settings = self._card(left)
        settings.pack(fill="both", expand=True, pady=(14, 0))
        self._label(settings, "连接与省电", size=16, bold=True).grid(
            row=0, column=0, sticky="w", pady=(0, 6)
        )
        self.map_btn = ttk.Button(settings, text="完整映射", command=self._map)
        self.map_btn.grid(row=0, column=1, sticky="e")
        settings.columnconfigure(1, weight=1)
        self.timeout, self.policy, self.rate = (tk.StringVar() for _ in range(3))
        for i, (title, widget) in enumerate(
            (
                ("空闲时间（秒）", ttk.Entry(settings, textvariable=self.timeout, width=16)),
                ("超时动作", combo(settings, self.policy, POLICIES)),
                (
                    "操控频率（Hz）",
                    combo(settings, self.rate, (125, 200, 250, 500, 1000), editable=True),
                ),
            ),
            1,
        ):
            self._label(settings, title).grid(row=i, column=0, sticky="w", padx=(0, 40), pady=5)
            widget.grid(row=i, column=1, sticky="ew")
        self._label(
            settings,
            "填 0 可关闭超时。静止时自动降频，操作时恢复。",
            color=self.colors.secondary,
            size=12,
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))

        right = self._card(body)
        right.pack(side="left", fill="both", expand=True)
        bar = tk.Frame(right, bg=self.colors.panel)
        bar.pack(fill="x")
        self._label(bar, "按键动作", size=16, bold=True).pack(side="left")
        self.layer_var = tk.StringVar()
        self.layers = combo(bar, self.layer_var, [], self._switch_layer)
        self.layers.pack(side="right")
        self._label(bar, "当前层", color=self.colors.secondary).pack(side="right", padx=8)
        row = tk.Frame(right, bg=self.colors.panel)
        row.pack(fill="x", pady=12)
        self.input_var, self.kind_var = tk.StringVar(), tk.StringVar()
        self.inputs = combo(row, self.input_var, CONTROLS, self._switch_input)
        self.inputs.pack(side="left")
        self._label(row, "  →  ", color=self.colors.secondary).pack(side="left")
        self.kind_combo = combo(row, self.kind_var, ACTIONS.values(), self._change_kind)
        self.kind_combo.pack(side="left", fill="x", expand=True)
        ttk.Separator(right).pack(fill="x")
        self.panel = tk.Frame(right, bg=self.colors.panel)
        self.panel.pack(fill="both", expand=True, pady=(12, 0))
        self.restore_btn = ttk.Button(right, text="撤销动作修改", command=self._restore)
        self.restore_btn.pack(side="left", pady=(8, 0))
        self._label(right, "保存后自动生效", color=self.colors.secondary, size=12).pack(
            side="right", pady=(8, 0)
        )

    def _load(self, profile):
        self.binding_history.clear()
        self.profile = profile
        self.original = deepcopy(profile)
        self.stamp = file_stamp(profile_path(profile.name))
        self.reader = self.instance = None
        self.live.clear()
        self.name_var.set(profile.name)
        self.profiles["values"] = list_profiles()
        self.layer = "default"
        self.layer_var.set(self.layer)
        self._update_layers()
        self.key = next(
            (k for k, v in profile.layers[self.layer].actions.items() if v.kind == "wheel"), "A"
        )
        self.input_var.set(self.key)
        self.timeout.set(f"{profile.settings.idle_timeout:g}")
        self.policy.set(next(k for k, v in POLICIES.items() if v == profile.settings.idle_action))
        self.rate.set(f"{1 / profile.settings.poll_interval:.10g}")
        self._edit()
        self.dirty = False
        self.feedback.configure(text="")
        if not getattr(self, "_watched", False):
            for var in (self.timeout, self.policy, self.rate):
                var.trace_add("write", self._changed)
            self._watched = True

    def _update_layers(self):
        self.layers["values"] = list(self.profile.layers)
        self.inputs["values"] = list(
            dict.fromkeys([*CONTROLS, *self.profile.layers[self.layer].actions])
        )

    def _changed(self, *_):
        self.auto_select = False
        self.dirty = True
        self.feedback.configure(text="未保存", fg=self.colors.secondary)

    def _field_changed(self, *_):
        if self.capture_timer:
            self._cancel_capture()
        self.form_dirty = True
        self._changed()
        if self.preview:
            self._schedule_preview()

    def _switch_profile(self):
        name = self.name_var.get()
        self.name_var.set(self.profile.name)
        self.auto_select = False
        if name != self.profile.name and self._can_leave():
            try:
                self._load(load_profile(name))
            except (ValueError, OSError) as exc:
                messagebox.showerror("打开失败", str(exc))

    def _switch_layer(self):
        if not self._commit():
            self.layer_var.set(self.layer)
            return
        self.layer = self.layer_var.get()
        self._update_layers()
        self._edit()

    def _switch_input(self):
        if not self._commit():
            self.input_var.set(self.key)
            return
        self.key = self.input_var.get()
        self.auto_select = False
        self._edit()

    def _change_kind(self):
        kind = next(k for k, v in ACTIONS.items() if v == self.kind_var.get())
        self._edit(action_for_kind(self.profile, self.layer, self.key, kind))
        self._field_changed()

    def _edit(self, action=None):
        self._cancel_capture()
        self.preview = False
        self._draw_pad()
        for child in self.panel.winfo_children():
            child.destroy()
        action = action or self.profile.get_action(self.layer, self.key)
        self.form_dirty = False
        choices = (
            ["none", "mouse_move"]
            if self.key in ("LEFT_STICK", "RIGHT_STICK")
            else [
                k
                for k in ACTIONS
                if k != "mouse_move" and (k != "analog_scroll" or self.key in ("LT", "RT"))
            ]
        )
        self.kind_combo["values"] = [ACTIONS[k] for k in choices]
        self.kind_var.set(ACTIONS[action.kind])
        self.form = ActionForm(
            self.panel, action, self.colors, self._label, self._field_changed, self._toggle
        )

    def _commit(self):
        if not self.form_dirty:
            return True
        try:
            action = self.form.collect()
        except ValueError as exc:
            messagebox.showerror("请检查按键设置", str(exc))
            return False
        if isinstance(action, ModifierAction):
            self.profile.get_or_create_layer(action.target_layer)
            self._update_layers()
        self.profile.set_action(self.layer, self.key, action)
        self.form_dirty = False
        return True

    def _restore(self):
        old = self.original.layers.get(self.layer)
        actions = self.profile.layers[self.layer].actions
        if old and self.key in old.actions:
            actions[self.key] = deepcopy(old.actions[self.key])
        else:
            actions.pop(self.key, None)
        self._edit()
        self._changed()

    def _save(self):
        self._cancel_capture()
        if not self._commit():
            return False
        try:
            settings = edited_settings(
                self.profile.settings, self.rate.get(), self.timeout.get(), self.policy.get()
            )
            path = profile_path(self.profile.name)
            if file_stamp(path) != self.stamp and not messagebox.askyesno(
                "文件已更改", "磁盘上的配置已被修改。确定用当前内容覆盖它吗？"
            ):
                return False
            save_profile(replace(self.profile, settings=settings))
            self.profile.settings = settings
            self.stamp = file_stamp(path)
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法保存", str(exc))
            return False
        self.original = deepcopy(self.profile)
        self.dirty = False
        self.binding_history.clear()
        self._binding_status()
        self.feedback.configure(text="已保存", fg=self.colors.success)
        return True

    def _can_leave(self):
        if not self.dirty:
            return True
        choice = messagebox.askyesnocancel("未保存的修改", "要保存当前手柄的修改吗？")
        return self._save() if choice else choice is not None

    def _close(self):
        if self._can_leave():
            self.root.destroy()

    def _draw_pad(self):
        pad.draw_pad(self.canvas, self.colors, self.live, self.key)

    def _click(self, event):
        if self.preview:
            self._toggle()
            return
        key = pad.hit_test(event.x, event.y)
        if key is None:
            return
        self._cancel_capture()
        if key != self.key:
            self.input_var.set(key)
            self._switch_input()
            if key != self.key:
                return
        if self.reader:
            self._learn()

    def _binding_status(self, notice=""):
        hw = self.profile.hardware
        target = input_key(self.key, hw)
        name = display_name(target)
        if self.key in ("LEFT_STICK", "RIGHT_STICK"):
            name += " 按下"
        source = describe(hw.individual_inputs().get(target))
        ready = self.reader is not None
        if self.capture_timer:
            text = f"{name}   ·   请按一下实体键  (Esc 取消)"
            color = self.colors.accent
        else:
            suffix = notice or ("" if ready else "连接后可改绑")
            text = "   ·   ".join(filter(None, (name, source, suffix)))
            color = self.colors.ink if not notice else self.colors.secondary
        self.binding_text.configure(text=text, fg=color)
        self.learn_btn.configure(
            text="取消录入" if self.capture_timer else "绑定实体键",
            state="normal" if ready else "disabled",
        )
        self.undo_binding_btn.configure(state="normal" if self.binding_history else "disabled")

    def _cancel_capture(self, notice=""):
        if self.capture_timer:
            self.root.after_cancel(self.capture_timer)
            self.capture_timer = None
        self._binding_status(notice)

    def _learn(self):
        if self.capture_timer or self.reader is None:
            self._cancel_capture()
            return
        if self.preview:
            self._toggle()
        self.canvas.focus_set()
        self._testing(True)
        self.auto_select = False
        # Discard events queued before the click. Only the next fresh press counts.
        self.devices.pump()
        if self.instance not in self.devices.connected:
            self._cancel_capture("手柄已断开")
            return
        self.capture_timer = self.root.after(12000, lambda: self._cancel_capture("等待超时"))
        self._binding_status()

    def _set_hardware(self, hardware):
        self.profile.hardware = hardware
        if self.instance is not None:
            from GenericController import GenericController

            self.reader = GenericController(hardware, self.devices.connected[self.instance])
        self._changed()
        self._binding_status()
        if not self.preview:
            self._draw_pad()

    def _undo_binding(self):
        self._cancel_capture()
        if self.binding_history:
            self._set_hardware(self.binding_history.pop())

    def _consume_binding(self, events):
        hardware = self.profile.hardware
        target = input_key(self.key, hardware)
        for event in events:
            candidate = capture_event(event, self.instance, hardware, target)
            if candidate is None:
                continue
            self._cancel_capture()
            try:
                updated, prompt = plan_binding(hardware, target, candidate)
            except ValueError as exc:
                messagebox.showerror("无法绑定", str(exc))
                return
            if updated == hardware:
                self._binding_status("已是当前按键")
                return
            if prompt and not messagebox.askyesno("实体键已占用", prompt, parent=self.root):
                self._binding_status("保留原绑定")
                return
            self.binding_history.append(hardware)
            self._set_hardware(updated)
            self._binding_status("已改绑，待保存")
            return

    def _toggle(self):
        self._cancel_capture()
        self.preview = not self.preview
        self.preview_index = -1
        self.form.toggle_preview.configure(text="返回手柄" if self.preview else "预览菜单")
        if self.preview:
            self._render_preview()
        else:
            self._draw_pad()

    def _hover(self, event):
        if self.preview and self.preview_action:
            from wheel_geometry import direction_to_index

            segments = self.preview_action.segments
            x, y = event.x - WIDTH / 2, HEIGHT / 2 - event.y
            self._preview_select(
                direction_to_index(x, y, len(segments), 60, [s.width for s in segments])
            )

    def _preview_select(self, index):
        if self.preview and index != self.preview_index:
            self.preview_index = index
            self._schedule_preview()

    def _schedule_preview(self):
        if self.preview_timer:
            self.root.after_cancel(self.preview_timer)
        self.preview_timer = self.root.after(35, self._render_preview)

    def _render_preview(self):
        self.preview_timer = None
        if not self.preview:
            return
        from wheel_overlay import preview_png

        self.canvas.delete("all")
        self.preview_action = None
        try:
            self.preview_action = self.form.collect()
            image = preview_png(
                self.preview_action.segments, self.preview_index, HEIGHT, dark=self.colors == DARK
            )
            if not image:
                raise ValueError("菜单预览需要 macOS 和 AppKit")
            self.preview_image = tk.PhotoImage(data=image)
            self.canvas.create_image(WIDTH / 2, HEIGHT / 2, image=self.preview_image)
        except ValueError as exc:
            self.canvas.create_text(
                WIDTH / 2, HEIGHT / 2, text=str(exc), width=460, fill=self.colors.ink
            )

    def _check_focus(self):
        self._testing(self.root.winfo_viewable() and bool(self.root.tk.call("focus")))

    def _testing(self, focused):
        if self.testing == focused:
            return
        self.testing = focused
        if focused:
            self._guard.enter_context(suspend_output())
        else:
            self._cancel_capture()
            self._guard.close()

    def _aim_preview(self, state):
        from wheel_geometry import direction_to_index

        action = self.preview_action
        if not action:
            return
        index = direction_to_index(
            state[action.pointer_x],
            state[action.pointer_y],
            len(action.segments),
            action.deadzone,
            [s.width for s in action.segments],
        )
        if index >= 0 or self._pad_aiming:
            self._preview_select(index)
        self._pad_aiming = index >= 0

    def _launch(self, *args):
        import subprocess
        import sys
        from pathlib import Path

        return subprocess.Popen([sys.executable, str(Path(__file__).with_name("main.py")), *args])

    def _map(self):
        if not self._can_leave():
            return
        self.auto_select = False
        if self.dirty:
            self._load(deepcopy(self.original))
        self.mapper = self._launch("--map")
        self.map_btn.configure(state="disabled")

    def _connect(self):
        self.auto_select = False
        self.connect_btn.configure(state="disabled")
        self.connecting = self._launch("--connect", self.profile.name)
        self.status.configure(text="正在连接…")

    def _check_helpers(self):
        if self.mapper is not None and self.mapper.poll() is not None:
            self.map_btn.configure(state="normal")
            self.mapper = None
            self.profiles["values"] = list_profiles()
            if not self.dirty and self.profile.name in self.profiles["values"]:
                self._load(load_profile(self.profile.name))
        if self.connecting is not None and self.connecting.poll() is not None:
            self.connect_btn.configure(state="normal")
            if self.connecting.returncode:
                self.feedback.configure(text="连接失败", fg=self.colors.error)
            self.connecting = None

    def _select_device(self, connected):
        from GenericController import GenericController

        if self.auto_select and connected:
            self.auto_select = False
            for joy in connected.values():
                name = joy.get_name()
                if profile_path(name).exists():
                    self._load(load_profile(name))
                    break
        instance = next(
            (
                k
                for k, joy in connected.items()
                if canonical_name(joy.get_name()) == canonical_name(self.profile.name)
            ),
            None,
        )
        if instance != self.instance:
            self.instance = instance
            self.reader = (
                GenericController(self.profile.hardware, connected[instance])
                if instance is not None
                else None
            )
            self._cancel_capture()

    def _poll(self):
        from engine.sdl import Devices, pygame

        try:
            self._check_helpers()
            if self.devices is None:
                self.devices = Devices()
            events = self.devices.pump()
            self._select_device(self.devices.connected)
            if self.capture_timer and self.reader:
                self._consume_binding(events)
            if not self.connecting:
                indicator = "● 测试中" if self.testing else "● 已连接"
                self.status.configure(
                    text=indicator if self.reader else "○ 离线编辑",
                    fg=self.colors.success if self.reader else self.colors.secondary,
                )
            live = set()
            if self.reader:
                state = self.reader.read()
                if self.preview and self.testing:
                    self._aim_preview(state)
                live = pad.live_controls(state)
            if self.live != live:
                self.live = live
                if not self.preview:
                    self._draw_pad()
        except (pygame.error, ValueError, OSError) as exc:
            self.reader = self.instance = None
            self._cancel_capture()
            self.status.configure(text="○ 离线编辑", fg=self.colors.secondary)
            print(f"[检测] {exc}")
        self.root.after(33 if self.reader else 500, self._poll)

    def run(self):
        try:
            self.root.mainloop()
        finally:
            self._guard.close()
            if self.devices:
                import pygame

                pygame.quit()


def run_config_gui(controller_name=None):
    names = list_profiles()
    if not controller_name and not names:
        messagebox.showinfo(
            "没有可用配置", "请先运行 python main.py --map 完成硬件映射，或用 --check 检查配置。"
        )
        return
    try:
        profile = load_profile(controller_name or names[0])
        if not any(profile.hardware.inputs.values()):
            raise ValueError("请先运行 python main.py --map 完成硬件映射")
    except (ValueError, OSError) as exc:
        messagebox.showerror("打开失败", str(exc))
        return
    ConfigApp(profile, auto_select=not controller_name).run()


if __name__ == "__main__":
    run_config_gui()
