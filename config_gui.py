"""Offline-first profile editor. SDL and Tk share the main thread."""

from __future__ import annotations

import math
import os
import tkinter as tk
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict, dataclass
from tkinter import messagebox, ttk

from bluetooth import canonical_name
from button_binding import capture_event, describe, display_name, input_key, plan_binding
from config_models import (
    ACTION_DISPATCH,
    MODIFIER_NAMES,
    ModifierAction,
    WheelAction,
    WheelSegment,
    check_number,
    validate_action,
)
from profile_manager import file_stamp, list_profiles, load_profile, profile_path, save_profile
from runtime_lock import suspend_output


@dataclass(frozen=True)
class Colors:
    paper: str
    panel: str
    surface: str
    ink: str
    secondary: str
    pressed: str
    accent: str
    body: str
    outline: str
    key: str
    edge: str
    success: str
    error: str


LIGHT = Colors(
    "#f5f5f7",
    "#ffffff",
    "#eaecf0",
    "#1d1d1f",
    "#66666c",
    "#c9e4ff",
    "#006add",
    "#dfe1e6",
    "#d5d7df",
    "#fcfcfe",
    "#d0d2da",
    "#11725f",
    "#be4037",
)
DARK = Colors(
    "#1c1c1e",
    "#29292c",
    "#232326",
    "#f5f5f7",
    "#b4b4bb",
    "#174a7e",
    "#64b5ff",
    "#36363a",
    "#45454a",
    "#49494f",
    "#5b5b62",
    "#63d4a3",
    "#ff837a",
)
FONT = "PingFang SC"
WIDTH, HEIGHT = 540, 360
ACTIONS = {
    "none": "无动作",
    "mouse_click": "鼠标点击",
    "mouse_move": "鼠标移动",
    "scroll": "滚轮",
    "analog_scroll": "模拟滚轮",
    "key": "键盘快捷键",
    "command": "执行命令",
    "wheel": "快捷菜单",
    "modifier": "按住切层",
    "caps_writer": "语音对讲",
}
POLICIES = {"断开并等待重连": "standby", "断开并退出": "exit"}
POINTERS = {"左摇杆": ("lx", "ly"), "右摇杆": ("rx", "ry"), "十字键": ("dx", "dy")}
MODIFIERS = ["cmd", "alt", "ctrl", "shift"]
# Logical input -> centre x/y, radius (or half width for pills), display name.
CONTROLS = {
    "LT": (112, 45, 35, "LT"),
    "RT": (428, 45, 35, "RT"),
    "LB": (112, 83, 45, "LB"),
    "RB": (428, 83, 45, "RB"),
    "UP": (113, 138, 15, "↑"),
    "DOWN": (113, 208, 15, "↓"),
    "LEFT": (78, 173, 15, "←"),
    "RIGHT": (148, 173, 15, "→"),
    "LEFT_STICK": (187, 246, 32, "左摇杆"),
    "RIGHT_STICK": (353, 246, 32, "右摇杆"),
    "LS": (187, 300, 26, "L3"),
    "RS": (353, 300, 26, "R3"),
    "MENU": (231, 170, 33, "MENU"),
    "HOME": (309, 170, 33, "HOME"),
    "A": (427, 216, 19, "A"),
    "B": (470, 173, 19, "B"),
    "X": (384, 173, 19, "X"),
    "Y": (427, 130, 19, "Y"),
}


def wheel_spec_to_action(spec: str) -> dict:
    spec = spec.strip()
    if not spec or spec == "none":
        return {"kind": "none"}
    if spec.startswith("run:"):
        return {"kind": "command", "command": spec[4:].strip()}
    if spec.startswith("click:"):
        return {"kind": "mouse_click", "button": spec[6:].strip()}
    if spec != "+" and spec.endswith("+") and not spec.endswith("++"):
        raise ValueError("请在 + 后填写按键")
    parts = [part.strip() for part in spec.split("+")]
    if spec.endswith("+"):
        parts = parts[:-2] + ["+"]
    if any(mod not in MODIFIER_NAMES for mod in parts[:-1]):
        raise ValueError("组合键请用 cmd、alt、ctrl 或 shift 加一个键名")
    return {"kind": "key", "key": parts[-1], "modifiers": parts[:-1]}


def wheel_action_to_spec(action: dict) -> str:
    kind = action.get("kind", action.get("type"))
    if kind == "key":
        return "+".join([*action.get("modifiers", []), action.get("key", "")])
    if kind == "command":
        return "run:" + action["command"]
    if kind == "mouse_click":
        return "click:" + action.get("button", "left")
    return ""


def _combo(parent, var, options, command=None, width=14, editable=False):
    widget = ttk.Combobox(
        parent,
        textvariable=var,
        values=list(options),
        width=width,
        state="normal" if editable else "readonly",
    )
    if command:
        widget.bind("<<ComboboxSelected>>", lambda e: command())
    return widget


def _number(raw: str, label: str, minimum: float, maximum=math.inf):
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"请在「{label}」填写数字") from None
    check_number(label, value, minimum, maximum)
    return value


class ConfigApp:
    def __init__(self, profile, *, auto_select=False):
        self.root = tk.Tk()
        self.root.title("Controller Companion  ·  手柄配置")
        self.colors = DARK if self._is_dark() else LIGHT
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
        self._style()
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

    def _is_dark(self):
        try:
            return self.root.tk.getboolean(
                self.root.tk.call("tk::unsupported::MacWindowStyle", "isdark", ".")
            )
        except tk.TclError:
            return False

    def _watch_appearance(self):
        colors = DARK if self._is_dark() else LIGHT
        if colors != self.colors:
            self._recolor(colors)
        self.root.after(750, self._watch_appearance)

    def _recolor(self, colors):
        # Aqua updates native fields itself. Repaint the custom surfaces in place
        # so a system appearance change never drops a draft or an active capture.
        previous = asdict(self.colors)
        self.colors = colors
        replacements = {old: getattr(colors, role) for role, old in previous.items()}

        def repaint(widget):
            if isinstance(widget, (tk.Tk, tk.Frame, tk.Label, tk.Canvas)):
                options = ("bg", "fg") if isinstance(widget, tk.Label) else ("bg",)
                for option in options:
                    color = replacements.get(widget[option])
                    if color:
                        widget.configure(**{option: color})
            for child in widget.winfo_children():
                repaint(child)

        repaint(self.root)
        if self.preview:
            self._render_preview()
        else:
            self._draw_pad()

    def _style(self):
        style = ttk.Style()
        if "aqua" in style.theme_names():
            style.theme_use("aqua")
            return
        style.theme_use("clam")
        style.configure(
            ".",
            font=(FONT, 13),
            foreground=self.colors.ink,
            background=self.colors.panel,
            fieldbackground=self.colors.panel,
            bordercolor="#dae1ec",
            padding=5,
        )
        style.configure("TButton", padding=(12, 6), borderwidth=1, relief="flat")
        style.map("TButton", background=[("active", self.colors.paper)])
        style.configure(
            "Primary.TButton",
            foreground=self.colors.panel,
            background=self.colors.accent,
            bordercolor=self.colors.accent,
        )
        style.map("Primary.TButton", background=[("active", "#184ba8")])
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", self.colors.panel)],
            foreground=[("readonly", self.colors.ink)],
            selectbackground=[("readonly", self.colors.panel)],
            selectforeground=[("readonly", self.colors.ink)],
        )
        style.configure("TCheckbutton", padding=(3, 5))

    def _build(self):
        header = self._card(self.root)
        header.pack(fill="x")
        self._label(header, "手柄配置", size=20, bold=True).pack(side="left", padx=(2, 22))
        self.name_var = tk.StringVar()
        self.profiles = _combo(header, self.name_var, [], self._switch_profile, width=30)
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
                ("超时动作", _combo(settings, self.policy, POLICIES)),
                (
                    "操控频率（Hz）",
                    _combo(settings, self.rate, (125, 200, 250, 500, 1000), editable=True),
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
        self.layers = _combo(bar, self.layer_var, [], self._switch_layer)
        self.layers.pack(side="right")
        self._label(bar, "当前层", color=self.colors.secondary).pack(side="right", padx=8)
        row = tk.Frame(right, bg=self.colors.panel)
        row.pack(fill="x", pady=12)
        self.input_var, self.kind_var = tk.StringVar(), tk.StringVar()
        self.inputs = _combo(row, self.input_var, CONTROLS, self._switch_input)
        self.inputs.pack(side="left")
        self._label(row, "  →  ", color=self.colors.secondary).pack(side="left")
        self.kind_combo = _combo(row, self.kind_var, ACTIONS.values(), self._change_kind)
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
        self.rate.set(f"{1/profile.settings.poll_interval:.10g}")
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
        previous = self.profile.get_action(self.layer, self.key)
        if previous.kind == kind:
            action = previous
        elif kind == "wheel":
            pointer = "十字键" if not self.profile.hardware.get("lx") else "左摇杆"
            x, y = POINTERS[pointer]
            action = WheelAction(
                pointer_x=x,
                pointer_y=y,
                segments=[
                    WheelSegment(label=label, action=wheel_spec_to_action(spec))
                    for label, spec in (
                        ("新建标签", "cmd+t"),
                        ("前进", "cmd+right"),
                        ("刷新", "cmd+r"),
                        ("后退", "cmd+left"),
                    )
                ],
            )
        elif kind == "modifier":
            action = ModifierAction(target_layer=f"layer_{self.key}")
        else:
            action = ACTION_DISPATCH[kind]()
            if kind == "mouse_move" and self.key == "RIGHT_STICK":
                action.x_axis, action.y_axis = "rx", "ry"
            if kind == "analog_scroll":
                action.axis = self.key.lower()
        self._edit(action)
        self._field_changed()

    def _edit(self, action=None):
        self._cancel_capture()
        self.preview = False
        self._draw_pad()
        for child in self.panel.winfo_children():
            child.destroy()
        action = action or self.profile.get_action(self.layer, self.key)
        self.form_dirty = False
        self.kind = action.kind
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
        self.kind_var.set(ACTIONS[self.kind])
        self.fields = {}
        self.mods = {}
        self.rows = []
        self.prototype = action
        if self.kind == "wheel":
            self._wheel_editor(action)
        elif self.kind == "key":
            self._field("按键", "key", action.key)
            self._label(self.panel, "修饰键", color=self.colors.secondary).pack(
                anchor="w", pady=(14, 4)
            )
            row = tk.Frame(self.panel, bg=self.colors.panel)
            row.pack(fill="x")
            for key in dict.fromkeys([*MODIFIERS, *action.modifiers]):
                var = tk.BooleanVar(value=key in action.modifiers)
                var.trace_add("write", self._field_changed)
                self.mods[key] = var
                ttk.Checkbutton(row, text=key, variable=var).pack(side="left")
            self._tip("填写单个字符或键名，例如 w、enter、tab、right、space。")
        elif self.kind == "mouse_click":
            self._field("鼠标按键", "button", action.button, ["left", "right", "middle"])
            self._tip("按住可拖拽，松开时释放。")
        elif self.kind == "mouse_move":
            self._field("灵敏度", "sensitivity", action.sensitivity)
            self._field("死区", "deadzone", action.deadzone)
            self._tip("死区范围为 0 到 1，摇杆漂移时可以调高。")
        elif self.kind in ("scroll", "analog_scroll"):
            if self.kind == "analog_scroll":
                self._field("阈值", "threshold", action.threshold)
            self._field(
                "滚动方向", "direction", "向上" if action.direction < 0 else "向下", ["向上", "向下"]
            )
            self._field("每次滚动量", "speed", action.speed)
            self._field("首次延迟（秒）", "initial_delay", action.initial_delay)
            self._field("重复间隔（秒）", "repeat_rate", action.repeat_rate)
        elif self.kind == "command":
            self._field("Shell 命令", "command", action.command)
            self._tip('例如 open -a "Safari"。只运行你信任的命令。')
        elif self.kind == "modifier":
            self._field("目标层", "target_layer", action.target_layer)
            self._tip("按住时只使用目标层的绑定。填写新名称后，切换按键或保存即可创建。")
        elif self.kind == "caps_writer":
            self._tip("按住开始录音，松开结束。需要 Hammerspoon 和 CapsWriter。")
        else:
            self._tip("这个按键在当前层未绑定动作。")

    def _tip(self, text):
        label = self._label(self.panel, text, size=12, color=self.colors.secondary)
        label.configure(wraplength=425, justify="left")
        label.pack(anchor="w", pady=(10, 4))

    def _field(self, title, key, value, choices=None):
        line = tk.Frame(self.panel, bg=self.colors.panel)
        line.pack(fill="x", pady=5)
        self._label(line, title).pack(side="left")
        var = tk.StringVar(value=value)
        var.trace_add("write", self._field_changed)
        self.fields[key] = var
        widget = _combo(line, var, choices) if choices else ttk.Entry(line, textvariable=var, width=28)
        widget.pack(side="right")

    def _wheel_editor(self, action):
        source = next(k for k, axes in POINTERS.items() if axes == (action.pointer_x, action.pointer_y))
        self._field("方向控制", "pointer", source, POINTERS)
        self._field("摇杆死区", "deadzone", action.deadzone)
        line = tk.Frame(self.panel, bg=self.colors.panel)
        line.pack(fill="x", pady=(8, 4))
        self._label(line, "从正上方开始，顺时针排列", color=self.colors.secondary, size=12).pack(
            side="left"
        )
        self.toggle_preview = ttk.Button(line, text="预览菜单", command=self._toggle)
        self.toggle_preview.pack(side="right")
        self.row_area = tk.Frame(self.panel, bg=self.colors.panel)
        self.row_area.pack(fill="x")
        for segment in action.segments:
            self._add_row(segment)
        self._render_rows()
        self._tip("动作示例   cmd+w   ·   run:open -a Safari   ·   click:left")
        self._tip("回中执行，先松菜单键取消。占比设为 0 可隐藏该项。")

    def _add_row(self, segment=None):
        segment = segment or WheelSegment()
        row = [
            tk.StringVar(value=v)
            for v in (segment.label, wheel_action_to_spec(segment.action), f"{segment.width:g}")
        ]
        for var in row:
            var.trace_add("write", self._field_changed)
        self.rows.append(row)

    def _row_op(self, index, op):
        if op == "add":
            self._add_row()
        elif op == "del":
            del self.rows[index]
        else:
            target = (index - 1) % len(self.rows)
            self.rows[index], self.rows[target] = self.rows[target], self.rows[index]
        self._render_rows()
        self._field_changed()

    def _render_rows(self):
        parent = self.row_area
        for w in parent.winfo_children():
            w.destroy()
        parent.columnconfigure(2, weight=1)
        for col, text in enumerate(("", "名称", "动作", "占比")):
            self._label(parent, text, size=12, color=self.colors.secondary).grid(
                row=0, column=col, sticky="w"
            )
        for i, row in enumerate(self.rows):
            self._label(parent, str(i + 1), color=self.colors.secondary).grid(
                row=i + 1, column=0, padx=(0, 5)
            )
            for j, (var, width) in enumerate(zip(row, (9, 12, 4))):
                ttk.Entry(parent, textvariable=var, width=width).grid(
                    row=i + 1, column=j + 1, padx=(0, 4), pady=2, sticky="ew"
                )
            for col, (text, op) in enumerate((("↑", "up"), ("−", "del")), 4):
                button = tk.Label(
                    parent,
                    text=text,
                    font=(FONT, 16),
                    width=2,
                    bg=self.colors.panel,
                    fg=self.colors.secondary,
                    cursor="hand2",
                )
                button.grid(row=i + 1, column=col)
                if len(self.rows) > 1:
                    button.bind("<Button-1>", lambda e, k=i, o=op: self._row_op(k, o))
        if len(self.rows) < 8:
            ttk.Button(parent, text="＋ 添加一项", command=lambda: self._row_op(0, "add")).grid(
                row=len(self.rows) + 1, column=0, columnspan=4, sticky="w", pady=(6, 0)
            )

    def _collect(self):
        data = {k: v.get().strip() for k, v in self.fields.items()}
        action = deepcopy(self.prototype)
        for key, value in data.items():
            if key == "pointer":
                action.pointer_x, action.pointer_y = POINTERS[value]
            elif key == "direction":
                action.direction = -1 if value == "向上" else 1
            elif key == "speed":
                action.speed = int(value)
            elif key in ("sensitivity", "deadzone", "threshold", "repeat_rate", "initial_delay"):
                setattr(action, key, float(value))
            else:
                setattr(action, key, value)
        if self.kind == "key":
            action.modifiers = [k for k, var in self.mods.items() if var.get()]
        if self.kind == "wheel":
            action.segments = []
            for index, (label, spec, width) in enumerate(self.rows, 1):
                nested = wheel_spec_to_action(spec.get())
                weight = _number(width.get(), f"第 {index} 项占比", 0)
                action.segments.append(
                    WheelSegment(label=label.get().strip(), action=nested, width=weight)
                )
        validate_action(action)
        return action

    def _commit(self):
        if not self.form_dirty:
            return True
        try:
            action = self._collect()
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
            rate = _number(self.rate.get(), "操控频率", 20, 1000)
            timeout = _number(self.timeout.get(), "空闲秒数", 0)
            settings = self.profile.settings
            if self.rate.get() != f"{1/settings.poll_interval:.10g}":
                settings.poll_interval = 1 / rate
            settings.idle_timeout = timeout
            settings.idle_action = POLICIES[self.policy.get()]
            path = profile_path(self.profile.name)
            if file_stamp(path) != self.stamp and not messagebox.askyesno(
                "文件已更改", "磁盘上的配置已被修改。确定用当前内容覆盖它吗？"
            ):
                return False
            save_profile(self.profile)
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
        c = self.canvas
        c.delete("all")
        c.create_polygon(
            35,
            185,
            64,
            101,
            147,
            97,
            270,
            131,
            393,
            97,
            476,
            101,
            505,
            185,
            528,
            326,
            467,
            335,
            395,
            273,
            270,
            257,
            145,
            273,
            73,
            335,
            12,
            326,
            smooth=True,
            splinesteps=32,
            fill=self.colors.body,
            outline=self.colors.outline,
            width=1,
        )
        for key, (x, y, r, name) in CONTROLS.items():
            active = key in self.live
            selected = key == self.key
            fill = self.colors.pressed if active else self.colors.key
            edge = self.colors.accent if selected else self.colors.edge
            thickness = 2 if selected else 1
            if r in (15, 19, 32):
                c.create_oval(x - r, y - r, x + r, y + r, fill=fill, outline=edge, width=thickness)
            else:
                for pad, color in ((thickness, edge), (0, fill)):
                    c.create_line(
                        x - r + 14, y, x + r - 14, y, width=28 + pad * 2, capstyle=tk.ROUND, fill=color
                    )
            c.create_text(
                x,
                y,
                text=name,
                fill=self.colors.accent if selected else self.colors.ink,
                font=(FONT, 12 if r > 20 else 15, "bold"),
            )
        c.create_text(270, 42, text="点击按键改绑", fill=self.colors.secondary, font=(FONT, 13))
        c.create_text(
            270,
            338,
            text="连接后点击虚拟键，再按一下实体键",
            fill=self.colors.secondary,
            font=(FONT, 12),
        )

    def _click(self, event):
        if self.preview:
            self._toggle()
            return
        for key, (x, y, r, _) in CONTROLS.items():
            if abs(event.x - x) <= r and abs(event.y - y) <= (r if r in (15, 19, 32) else 15):
                self._cancel_capture()
                if key != self.key:
                    self.input_var.set(key)
                    self._switch_input()
                    if key != self.key:
                        return
                if self.reader:
                    self._learn()
                break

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
        self.toggle_preview.configure(text="返回手柄" if self.preview else "预览菜单")
        if self.preview:
            self._render_preview()
        else:
            self._draw_pad()

    def _hover(self, event):
        if self.preview and self.preview_action:
            from wheel_overlay import direction_to_index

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
            self.preview_action = self._collect()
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
        from wheel_overlay import direction_to_index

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

    def _poll(self):
        # A dummy SDL display allows joystick hotplug on the Tk main thread
        # without installing SDL's Cocoa window delegate over Tk's.
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")
        import pygame

        from GenericController import Devices, GenericController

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
        try:
            if self.devices is None:
                self.devices = Devices()
            events = self.devices.pump()
            connected = self.devices.connected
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
                live = {k for k, v in state["buttons"].items() if v}
                for axis, key in (("l", "LEFT_STICK"), ("r", "RIGHT_STICK")):
                    if max(abs(state[axis + "x"]), abs(state[axis + "y"])) > 0.2:
                        live.add(key)
                    if state[axis + "t"] > 0.1:
                        live.add(axis.upper() + "T")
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
