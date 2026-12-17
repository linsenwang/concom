"""Native smoke tests; no real controller or OS input injection needed."""

import ctypes
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import profile_manager as pm


@unittest.skipUnless(sys.platform == "darwin", "macOS only")
class MacIntegrationTests(unittest.TestCase):
    def test_virtual_hotplug(self):
        import pygame

        from GenericController import Devices, GenericController

        library = Path(pygame.__file__).parent / ".dylibs/libSDL2-2.0.0.dylib"
        if not library.exists():
            self.skipTest("requires a pygame wheel with bundled SDL")
        sdl = ctypes.CDLL(str(library))
        sdl.SDL_JoystickOpen.restype = ctypes.c_void_p
        sdl.SDL_JoystickClose.argtypes = [ctypes.c_void_p]
        sdl.SDL_JoystickSetVirtualButton.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint8]
        with patch.dict(os.environ, SDL_VIDEODRIVER="dummy"):
            devices = Devices()
            self.addCleanup(pygame.quit)
            devices.pump()
            previous = set(devices.connected)
            seen = set()
            for _ in range(4):
                index = sdl.SDL_JoystickAttachVirtual(1, 6, 15, 1)
                self.assertGreaterEqual(index, 0)
                ptr = sdl.SDL_JoystickOpen(index)
                self.assertTrue(ptr)
                try:
                    devices.pump()
                    added = set(devices.connected) - previous
                    self.assertEqual(len(added), 1)
                    instance = added.pop()
                    self.assertNotIn(instance, seen)
                    seen.add(instance)
                    controller = GenericController(
                        pm.load_profile("Xbox Series X Controller").hardware,
                        devices.connected[instance],
                    )
                    self.assertFalse(controller.read()["buttons"]["A"])
                    sdl.SDL_JoystickSetVirtualButton(ptr, 0, 1)
                    devices.pump()
                    self.assertTrue(controller.read()["buttons"]["A"])
                finally:
                    sdl.SDL_JoystickClose(ptr)
                    sdl.SDL_JoystickDetachVirtual(index)
                    devices.pump()
                self.assertEqual(set(devices.connected), previous)

    def test_virtual_button_capture(self):
        import pygame

        import config_gui as gui
        from GenericController import Devices

        library = Path(pygame.__file__).parent / ".dylibs/libSDL2-2.0.0.dylib"
        if not library.exists():
            self.skipTest("requires a pygame wheel with bundled SDL")
        sdl = ctypes.CDLL(str(library))
        sdl.SDL_JoystickOpen.restype = ctypes.c_void_p
        sdl.SDL_JoystickClose.argtypes = [ctypes.c_void_p]
        sdl.SDL_JoystickSetVirtualButton.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint8]
        with (
            patch.dict(os.environ, SDL_VIDEODRIVER="dummy"),
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                gui, "profile_path", side_effect=lambda name: pm.profile_path(name, folder)
            ),
            patch.object(gui, "save_profile", side_effect=lambda p: pm.save_profile(p, folder)),
            patch.object(gui.messagebox, "askyesno", return_value=False) as confirm,
        ):
            devices = Devices()
            self.addCleanup(pygame.quit)
            idx = sdl.SDL_JoystickAttachVirtual(1, 6, 20, 1)
            self.assertGreaterEqual(idx, 0)
            ptr = sdl.SDL_JoystickOpen(idx)
            self.addCleanup(sdl.SDL_JoystickDetachVirtual, idx)
            self.addCleanup(sdl.SDL_JoystickClose, ptr)
            devices.pump()
            profile = pm.load_profile("Nintendo Switch Pro Controller")
            profile.name = pygame.joystick.Joystick(idx).get_name()
            app = gui.ConfigApp(profile)
            app.root.withdraw()
            self.addCleanup(app.root.destroy)
            self.addCleanup(app._guard.close)
            app.devices = devices
            app._poll()
            key = SimpleNamespace(x=427, y=130)
            app._click(key)
            self.assertIsNotNone(app.capture_timer)
            app._cancel_capture()
            sdl.SDL_JoystickSetVirtualButton(ptr, 16, 1)
            app._poll()
            self.assertFalse(app.dirty)
            app._click(key)
            sdl.SDL_JoystickSetVirtualButton(ptr, 0, 1)
            app._poll()
            confirm.assert_called_once()
            self.assertFalse(app.dirty)
            app._click(key)
            sdl.SDL_JoystickSetVirtualButton(ptr, 17, 1)
            app._poll()
            self.assertIn("Y", app.live)
            self.assertEqual(profile.hardware.get("Y").index, 17)
            app._undo_binding()
            self.assertEqual(profile.hardware.get("Y").index, 2)
            app._click(key)
            sdl.SDL_JoystickSetVirtualButton(ptr, 18, 1)
            app._poll()
            self.assertTrue(app._save())
            result = pm.load_profile(profile.name, folder)
            self.assertEqual(result.hardware.get("Y").index, 18)
            self.assertEqual(
                result.layers, pm.load_profile("Nintendo Switch Pro Controller").layers
            )

    def test_config_save_and_preview(self):
        import config_gui as gui

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(
                gui, "profile_path", side_effect=lambda name: pm.profile_path(name, folder)
            ),
            patch.object(
                gui, "save_profile", side_effect=lambda profile: pm.save_profile(profile, folder)
            ),
            patch.object(gui.messagebox, "showerror", side_effect=AssertionError),
        ):
            profile = pm.load_profile("Xbox Series X Controller")
            app = gui.ConfigApp(profile)
            app.root.withdraw()
            self.addCleanup(app.root.destroy)
            self.addCleanup(app._guard.close)
            app._toggle()
            self.assertTrue(app.preview_image.width())
            app._aim_preview({"lx": 0, "ly": 1})
            self.assertEqual(app.preview_index, 0)
            app._aim_preview({"lx": 0, "ly": 0})
            self.assertEqual(app.preview_index, -1)
            self.assertEqual(app.form.collect(), profile.get_action("default", "Y"))
            app.form.fields["deadzone"].set("0.61")
            app.form.rows[0][0].set("示例")
            for theme in (gui.LIGHT, gui.DARK):
                app._recolor(theme)
                self.assertEqual(app.canvas["bg"], theme.surface)
                self.assertEqual(app.form.rows[0][0].get(), "示例")
                self.assertEqual(app.preview_action.deadzone, 0.61)
            app.input_var.set("RS")
            app._switch_input()
            app.form.fields["key"].set("z")
            app.timeout.set("120")
            app.policy.set("断开并退出")
            self.assertTrue(app._save())
            reloaded = pm.load_profile(profile.name, folder)
            wheel = reloaded.get_action("default", "Y")
            self.assertEqual(wheel.deadzone, 0.61)
            self.assertEqual(wheel.segments[0].label, "示例")
            self.assertEqual(reloaded.get_action("default", "RS").key, "z")
            self.assertEqual(reloaded.settings.idle_timeout, 120)
            self.assertEqual(reloaded.settings.idle_action, "exit")
