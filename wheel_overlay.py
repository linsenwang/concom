"""Radial (wheel) menu overlay drawn with AppKit.

The overlay is a borderless, transparent, click-through window that floats above
every other window *without* activating the app, so shortcuts fired from the
wheel (Cmd+W, ...) still reach the frontmost application.

AppKit is optional: when it is unavailable the overlay degrades to a no-op and
callers fall back to console output.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from functools import lru_cache

try:
    import AppKit as ns
    import objc
    from AppKit import (
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSAttributedString,
        NSBackingStoreBuffered,
        NSBezierPath,
        NSColor,
        NSDate,
        NSEvent,
        NSFont,
        NSFontAttributeName,
        NSForegroundColorAttributeName,
        NSMakeRect,
        NSPointInRect,
        NSRunLoop,
        NSScreen,
        NSScreenSaverWindowLevel,
        NSView,
        NSWindow,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowCollectionBehaviorIgnoresCycle,
        NSWindowCollectionBehaviorStationary,
        NSWindowStyleMaskBorderless,
    )

    APPKIT_AVAILABLE = True
    IMPORT_ERROR: Exception | None = None
except (ImportError, OSError, AttributeError) as exc:  # pragma: no cover - platform dependent
    APPKIT_AVAILABLE = False
    IMPORT_ERROR = exc


def action_symbol(action: dict) -> tuple[str, str]:
    """SF Symbol and compact action hint. Never display a raw shell command."""
    kind = action.get("kind", action.get("type"))
    if kind == "key":
        key = action.get("key", "")
        glyphs = {
            "cmd": "⌘",
            "shift": "⇧",
            "alt": "⌥",
            "ctrl": "⌃",
            "left": "←",
            "right": "→",
            "up": "↑",
            "down": "↓",
            "enter": "↩",
            "tab": "⇥",
            "space": "空格",
            "esc": "⎋",
        }
        keys = [*action.get("modifiers", []), key]
        hint = " ".join(glyphs.get(k, k.upper()) for k in keys)
        symbols = {
            "enter": "return",
            "left": "arrow.left",
            "right": "arrow.right",
            "up": "arrow.up",
            "down": "arrow.down",
            "tab": "arrow.right.to.line",
            "space": "space",
            "media_volume_mute": "speaker.slash",
            "media_play_pause": "playpause",
        }
        if "cmd" in keys:
            symbols.update(
                w="xmark.rectangle",
                t="plus.square",
                c="doc.on.doc",
                v="doc.on.clipboard",
                f="magnifyingglass",
                r="arrow.clockwise",
                z="arrow.uturn.backward",
                s="square.and.arrow.down",
            )
        return symbols.get(key, "keyboard"), hint
    if kind == "command":
        command = action.get("command", "").lower()
        for token, symbol in (
            ("muted", "speaker.slash"),
            ("volume", "speaker.wave.2"),
            ("screencapture", "camera"),
            ('keystroke "q"', "lock"),
            ("keystroke", "keyboard"),
            ("http", "link"),
            ("chrome", "globe"),
            ("safari", "safari"),
            ("open ", "arrow.up.forward.app"),
        ):
            if token in command:
                return symbol, "运行命令"
        return "terminal", "运行命令"
    if kind == "mouse_click":
        return "computermouse", {"left": "左键", "right": "右键", "middle": "中键"}.get(
            action.get("button", "left"), ""
        )
    return "minus.circle", "未设置"


def wheel_spans(weights: Sequence[float] | None, count: int) -> list[float]:
    """Angle in degrees for every petal; weights are relative shares.

    Missing, malformed or all-zero weights fall back to an even split, so a
    wheel still works when only some petals carry a custom share.  A share of
    exactly 0 leaves a petal unreachable, which is how you retire a petal.
    """
    if count <= 0:
        return []

    raw: list[float] = []
    for index in range(count):
        try:
            value = float(weights[index])  # type: ignore[index]
        except (TypeError, ValueError, IndexError):
            value = 1.0
        raw.append(value if 0.0 <= value < float("inf") else 1.0)

    total = sum(raw)
    if total <= 0.0:
        raw = [1.0] * count
        total = float(count)
    if all(value == raw[0] for value in raw):
        # Even split: divide exactly like an unweighted wheel does, so a wheel
        # whose shares are all default keeps the old geometry to the last bit.
        return [360.0 / count] * count
    return [value / total * 360.0 for value in raw]


def _petal_starts(spans: Sequence[float]) -> list[float]:
    """Start angle of every petal, in degrees clockwise from the top.

    Petal 0 is centred on top and the rest follow in order, which keeps the
    layout identical to an evenly divided wheel when all shares are equal.
    """
    # fsum keeps every edge exactly rounded instead of drifting by an ulp as
    # the spans are added up one at a time.
    return [-spans[0] / 2.0 + math.fsum(spans[:index]) for index in range(len(spans))]


@lru_cache(maxsize=64)
def _layout(count: int, weights: tuple) -> tuple[tuple[float, float], ...]:
    spans = wheel_spans(weights, count)
    return tuple((start, start + span) for start, span in zip(_petal_starts(spans), spans))


def wedge_angles(index: int, count: int, weights: Sequence[float] | None = None) -> tuple[float, float]:
    """Return the (start, end) of a wedge, in degrees clockwise from the top."""
    if count <= 0:
        return 0.0, 0.0
    return _layout(count, tuple(weights or ()))[index % count]


def direction_to_index(
    dx: float,
    dy: float,
    count: int,
    deadzone: float,
    weights: Sequence[float] | None = None,
) -> int:
    """Map a stick vector (x right, y up) to a wedge index, -1 when centred."""
    if count <= 0:
        return -1
    if (dx == 0 and dy == 0) or math.hypot(dx, dy) < deadzone:
        return -1
    angle = math.degrees(math.atan2(dx, dy)) % 360.0  # 0 = up, clockwise
    for index, (start, end) in enumerate(_layout(count, tuple(weights or ()))):
        if end > start and (angle - start) % 360.0 < end - start:
            return index
    return -1


if APPKIT_AVAILABLE:

    def _color(rgb: int, alpha: float = 1):
        return NSColor.colorWithSRGBRed_green_blue_alpha_(
            (rgb >> 16) / 255, ((rgb >> 8) & 255) / 255, (rgb & 255) / 255, alpha
        )

    def _dark_mode(view):
        names = [ns.NSAppearanceNameAqua, ns.NSAppearanceNameDarkAqua]
        return view.effectiveAppearance().bestMatchFromAppearancesWithNames_(names) == names[1]

    def _glass_backdrop(side, radius):
        # Mask the material itself. Clipping only the foreground leaves a
        # blurred square around a round window on macOS.
        effect = ns.NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, side, side))
        effect.setBlendingMode_(ns.NSVisualEffectBlendingModeBehindWindow)
        effect.setMaterial_(ns.NSVisualEffectMaterialPopover)
        effect.setState_(ns.NSVisualEffectStateActive)
        mask = ns.NSImage.alloc().initWithSize_((side, side))
        mask.lockFocus()
        try:
            NSColor.whiteColor().set()
            _circle(side / 2, side / 2, radius).fill()
        finally:
            mask.unlockFocus()
        effect.setMaskImage_(mask)
        return effect

    def _circle(cx, cy, r):
        return NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))

    def _paint(path, top, bottom, edge):
        gradient = ns.NSGradient.alloc().initWithStartingColor_endingColor_(top, bottom)
        gradient.drawInBezierPath_angle_(path, -90)
        edge.set()
        path.setLineWidth_(0.8)
        path.stroke()

    def _text(text, x, y, size, width, color, bold=False):
        if not text or width <= 5:
            return
        font = NSFont.systemFontOfSize_weight_(size, 0.20 if bold else 0.0)
        attrs = {NSFontAttributeName: font, NSForegroundColorAttributeName: color}

        def line(value):
            return NSAttributedString.alloc().initWithString_attributes_(value, attrs)

        value = line(text)
        if value.size().width > width:
            left, right = 0, len(text)
            while left < right:
                mid = (left + right + 1) // 2
                if line(text[:mid] + "…").size().width <= width:
                    left = mid
                else:
                    right = mid - 1
            value = line(text[:left] + "…")
        bounds = value.size()
        value.drawAtPoint_((round(x - bounds.width / 2), round(y - bounds.height / 2)))

    @lru_cache(maxsize=128)
    def _icon(symbol, rgb):
        if not hasattr(ns.NSImage, "imageWithSystemSymbolName_accessibilityDescription_"):
            return None
        image = ns.NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, None)
        if image is None:
            return None
        config = ns.NSImageSymbolConfiguration.configurationWithPointSize_weight_(22, 0.02)
        if not hasattr(ns.NSImageSymbolConfiguration, "configurationWithPaletteColors_"):
            return None
        palette = ns.NSImageSymbolConfiguration.configurationWithPaletteColors_([_color(rgb)])
        return image.imageWithSymbolConfiguration_(
            config.configurationByApplyingConfiguration_(palette)
        )

    def _draw_wheel(
        cx, cy, radius, inner, labels, selected, weights, actions, *, dark=False, preview=False
    ):
        ink = 0xF5F5F7 if dark else 0x202024
        accent = 0xB2DCFF if dark else 0x0066CC
        secondary = _color(ink, 0.78 if dark else 0.65)
        hairline = _color(ink, 0.15)
        rim = _color(0xFFFFFF, 0.24 if dark else 0.86)
        disc = _circle(cx, cy, radius)
        if preview:
            # The offline bitmap has no window behind it to sample.
            top, bottom = (0x454548, 0x252527) if dark else (0xFDFDFE, 0xE9ECF1)
            _paint(disc, _color(top), _color(bottom), rim)
        else:
            _paint(
                disc,
                _color(0xFFFFFF, 0.07 if dark else 0.30),
                _color(0x000000, 0.07 if dark else 0.025),
                rim,
            )

        layout = _layout(len(labels), tuple(weights))
        split = sum(end > start for start, end in layout) > 1
        for i, (start, end) in enumerate(layout):
            span = end - start
            if span <= 0:
                continue
            if split:
                angle = math.radians(start)
                line = NSBezierPath.bezierPath()
                line.moveToPoint_(
                    (cx + math.sin(angle) * (inner + 10), cy + math.cos(angle) * (inner + 10))
                )
                line.lineToPoint_(
                    (cx + math.sin(angle) * (radius - 14), cy + math.cos(angle) * (radius - 14))
                )
                line.setLineWidth_(0.65)
                hairline.set()
                line.stroke()

            picked = selected == i
            mid = math.radians((start + end) / 2)
            tx = cx + math.sin(mid) * (radius + inner) / 2
            ty = cy + math.cos(mid) * (radius + inner) / 2
            width = min(radius - inner - 18, math.radians(span) * (radius + inner) / 2 - 18)
            if width < 16:
                continue
            if picked:
                # One soft, rounded selection. No colour blocks beneath inactive items.
                w = min(width + 8, 94)
                pill = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(tx - w / 2, ty - 38, w, 76), 23, 23
                )
                _paint(
                    pill,
                    _color(0xFFFFFF, 0.16 if dark else 0.84),
                    _color(0xFFFFFF, 0.10 if dark else 0.55),
                    rim,
                )
            color = accent if picked else ink
            icon = _icon(actions[i][0], color) if width >= 42 else None
            if icon:
                size = icon.size()
                icon.drawAtPoint_fromRect_operation_fraction_(
                    (round(tx - size.width / 2), round(ty + 12 - size.height / 2)),
                    ns.NSZeroRect,
                    ns.NSCompositingOperationSourceOver,
                    1,
                )
            _text(
                labels[i],
                tx,
                ty - (16 if icon else 0),
                14 if width >= 70 else 12,
                min(width, 86),
                _color(color),
                picked,
            )

        hub = _circle(cx, cy, inner)
        _paint(
            hub,
            _color(0xFFFFFF, 0.09 if dark else 0.52),
            _color(0xFFFFFF, 0.045 if dark else 0.22),
            rim,
        )
        if 0 <= selected < len(labels):
            hint = actions[selected][1]
            title = labels[selected] if hint == "运行命令" else hint
            subtitle = "回中执行" if hint != "未设置" else "空白项"
        else:
            title, subtitle = "快捷菜单", "拨动选择"
        _text(title, cx, cy + 10, 16, inner * 1.72, _color(ink), True)
        _text(subtitle, cx, cy - 13, 12, inner * 1.60, secondary)

    class _WheelView(NSView):
        def isOpaque(self):
            return False

        def acceptsFirstResponder(self):
            return False

        def drawRect_(self, rect):
            size = self.bounds().size
            if hasattr(self, "content"):
                _draw_wheel(size.width / 2, size.height / 2, *self.content, dark=_dark_mode(self))


class RadialWheelOverlay:
    """A reusable wheel overlay window; create once, then show/hide."""

    def __init__(
        self,
        radius: float = 190.0,
        inner_radius: float = 68.0,
        weights: Sequence[float] | None = None,
        actions: Sequence[dict] | None = None,
    ) -> None:
        self._actions = tuple(action_symbol(action) for action in (actions or ()))
        self._radius = radius
        self._inner_radius = inner_radius
        self._weights: tuple[float, ...] = tuple(weights) if weights is not None else ()
        self._window = None
        self._view = None
        self._visible = False
        self._last_key: tuple | None = None

    @property
    def available(self) -> bool:
        return APPKIT_AVAILABLE

    # -- window plumbing ---------------------------------------------------

    def _screen_frame(self):
        """Frame of the screen holding the mouse pointer (falls back to main)."""
        point = NSEvent.mouseLocation()
        for screen in NSScreen.screens():
            frame = screen.frame()
            if NSPointInRect(point, frame):
                return frame
        return NSScreen.mainScreen().frame()

    def _ensure_window(self):
        if self._window is not None:
            return self._window

        # Accessory apps never become frontmost, so the app under the pointer
        # keeps focus and receives the shortcuts the wheel fires.
        app = NSApplication.sharedApplication()
        app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

        side = 2.0 * (self._radius + 20.0)
        frame = self._screen_frame()
        rect = NSMakeRect(
            frame.origin.x + (frame.size.width - side) / 2.0,
            frame.origin.y + (frame.size.height - side) / 2.0,
            side,
            side,
        )
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False
        )
        window.setOpaque_(False)
        window.setBackgroundColor_(NSColor.clearColor())
        window.setHasShadow_(True)
        window.setIgnoresMouseEvents_(True)
        window.setLevel_(NSScreenSaverWindowLevel)
        window.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorIgnoresCycle
        )
        window.setReleasedWhenClosed_(False)

        view = _WheelView.alloc().initWithFrame_(NSMakeRect(0, 0, side, side))
        background = _glass_backdrop(side, self._radius)
        window.setContentView_(background)
        background.addSubview_(view)

        self._window = window
        self._view = view
        return window

    def _pump_run_loop(self, seconds: float = 0.0) -> None:
        """Service whatever AppKit has pending, without waiting for more.

        This runs on the controller's polling thread, so blocking here *is*
        input latency: a 10 ms pump measured ~11 ms and froze pointer control
        for that long on every repaint, 20 ms when the wheel opened.  A
        zero-length pump drains the pending work and returns immediately; the
        repaint itself is forced synchronously by ``displayIfNeeded``, so
        nothing is left deferred.
        """
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))

    # -- public API --------------------------------------------------------

    def show(self, labels: Sequence[str], selected: int) -> None:
        if not self.available:
            return
        key = (tuple(labels), selected)
        if key == self._last_key:
            return
        with objc.autorelease_pool():
            window = self._ensure_window()
            if not self._visible:
                frame = self._screen_frame()
                side = window.frame().size.width
                window.setFrameOrigin_(
                    (
                        frame.origin.x + (frame.size.width - side) / 2,
                        frame.origin.y + (frame.size.height - side) / 2,
                    )
                )
            self._last_key = key
            actions = self._actions if len(self._actions) == len(labels) else (("", ""),) * len(labels)
            self._view.content = (
                self._radius,
                self._inner_radius,
                labels,
                selected,
                self._weights,
                actions,
            )
            self._view.setNeedsDisplay_(True)
            window.displayIfNeeded()
            if not self._visible:
                window.orderFrontRegardless()
                self._visible = True
            self._pump_run_loop()

    def hide(self) -> None:
        if self._visible:
            self._window.orderOut_(None)
            self._visible = False
            self._pump_run_loop()
        self._last_key = None

    def close(self) -> None:
        self.hide()
        if self._window is not None:
            self._window.close()
            self._window = self._view = None


def preview_png(segments, selected: int, size: int, *, dark=False) -> bytes:
    """Render the same artwork off screen, without opening a window or firing actions."""
    if not APPKIT_AVAILABLE:
        return b""
    with objc.autorelease_pool():
        bitmap = ns.NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None, size, size, 8, 4, True, False, ns.NSDeviceRGBColorSpace, 0, 0
        )
        ctx = ns.NSGraphicsContext
        ctx.saveGraphicsState()
        try:
            ctx.setCurrentContext_(ctx.graphicsContextWithBitmapImageRep_(bitmap))
            transform = ns.NSAffineTransform.transform()
            transform.scaleBy_(size / 400)
            transform.concat()
            _draw_wheel(
                200,
                200,
                190,
                68,
                [s.label or s.action.get("kind", "") for s in segments],
                selected,
                [s.width for s in segments],
                [action_symbol(s.action) for s in segments],
                preview=True,
                dark=dark,
            )
        finally:
            ctx.restoreGraphicsState()
        return bytes(bitmap.representationUsingType_properties_(ns.NSBitmapImageFileTypePNG, {}))
