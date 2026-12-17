"""End-to-end service lifecycle with deterministic hardware and no macOS output."""

import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, call, patch

from engine import service
from engine.options import SessionOptions
from engine.sdl import pygame


class ServiceTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.marker = Path(folder.name) / "waiting"
        self.devices = Mock(connected={})
        self.mouse = Mock()
        self.keyboard = Mock()
        self.quit = Mock()
        for guard in (
            patch.object(service, "WAITING_FILE", self.marker),
            patch.object(service, "native_wakeup", return_value=nullcontext(None)),
            patch("engine.sdl.Devices", return_value=self.devices),
            patch.object(pygame, "quit", self.quit),
            patch("pynput.mouse.Controller", return_value=self.mouse),
            patch("pynput.keyboard.Controller", return_value=self.keyboard),
            patch("engine.service.time.sleep"),
            patch("runtime_lock.output_paused", return_value=False),
        ):
            guard.start()
            self.addCleanup(guard.stop)

    def test_waiting_marker_removed_on_interrupt_and_error(self):
        def interrupt():
            if self.devices.pump.call_count == 1:
                return
            self.assertEqual(self.marker.read_text(), str(os.getpid()))
            raise failure

        self.devices.pump.side_effect = interrupt
        for failure in (KeyboardInterrupt(), RuntimeError("device failure")):
            with self.subTest(exception=type(failure)):
                self.devices.pump.reset_mock()
                with self.assertRaises(type(failure)):
                    service.run_service(None, SessionOptions())
                self.assertFalse(self.marker.exists())
                self.quit.assert_called_once()
                self.quit.reset_mock()

    def test_sdl_error_then_reconnect_with_new_instance(self):
        import profile_manager as pm
        from config_models import ButtonMapping, MouseClickAction, Profile

        profile = Profile(name="Test Pad")
        profile.hardware.set("A", ButtonMapping(index=0))
        profile.set_action("default", "A", MouseClickAction())
        folder = self.marker.parent
        path = Path(pm.save_profile(profile, folder))
        joy = Mock()
        joy.get_name.return_value = profile.name
        joy.get_numbuttons.return_value = 1
        joy.get_button.return_value = 1
        # Discovery and sampling both pump SDL. Fail mid-drag, wait, then reconnect.
        sequence = iter(
            [None, 7, 7, pygame.error("removed"), None, 9, 9, None, KeyboardInterrupt()]
        )

        def pump():
            step = next(sequence)
            if isinstance(step, BaseException):
                raise step
            self.devices.connected = {} if step is None else {step: joy}

        def check_active(_):
            self.assertFalse(self.marker.exists())

        self.devices.pump.side_effect = pump
        self.mouse.press.side_effect = check_active
        with (
            patch.object(service, "load_profile", return_value=profile),
            patch.object(pm, "profile_path", return_value=path),
            self.assertRaises(KeyboardInterrupt),
        ):
            service.run_service(None, SessionOptions(idle_timeout=0))
        self.assertEqual(self.mouse.press.call_count, 2)
        button = self.mouse.press.call_args.args[0]
        self.assertEqual(self.mouse.method_calls, [call.press(button), call.release(button)] * 2)
        self.assertFalse(self.marker.exists())
        self.quit.assert_called_once()

    def test_idle_exit_is_not_an_auto_restart(self):
        with (
            patch.object(service, "discover", return_value=(1, "Pad", Mock())),
            patch("engine.session.ControllerSession") as session,
            self.assertRaises(SystemExit) as stopped,
        ):
            session.return_value.run.return_value = True
            service.run_service(None, SessionOptions(idle_action="exit"))
        self.assertEqual(stopped.exception.code, 75)
        self.quit.assert_called_once()
