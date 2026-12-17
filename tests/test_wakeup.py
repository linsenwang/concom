"""Exercise event ordering and timers without emitting system input."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import bluetooth
from Action import ProfileRunner
from config_models import ButtonMapping, HardwareMapping, MouseMoveAction, Profile, ScrollAction
from engine.outputs import CapsWriterRuntimeAction, _speech
from engine.sdl import pygame
from engine.wakeup import WakeSource, native_wakeup
from GenericController import GenericController


class SchedulingTests(unittest.TestCase):
    def test_short_taps_preserved_and_other_devices_ignored(self):
        joy = Mock()
        joy.get_numbuttons.return_value = 2
        joy.get_button.return_value = False
        reader = GenericController(HardwareMapping(inputs={"A": ButtonMapping(index=1)}), joy)
        down = SimpleNamespace(type=pygame.JOYBUTTONDOWN, instance_id=8, button=1)
        up = SimpleNamespace(type=pygame.JOYBUTTONUP, instance_id=8, button=1)
        other = SimpleNamespace(type=pygame.JOYBUTTONDOWN, instance_id=7, button=1)
        batch = [down, up, other, down, up]
        states = [*reader.intermediate_presses(batch, 8), reader.read()]
        self.assertEqual([s["buttons"]["A"] for s in states], [True, False, True, False])
        self.assertEqual(list(reader.intermediate_presses([down, other], 8)), [])

    def test_scroll_deadlines_and_motion_stop_at_neutral(self):
        profile = Profile()
        profile.set_action("default", "LB", ScrollAction(initial_delay=0.3, repeat_rate=0.05))
        profile.set_action("default", "LEFT_STICK", MouseMoveAction())
        runner = ProfileRunner(profile)
        mouse = Mock(position=(100, 100))
        held = {"buttons": {"LB": True}, "lx": 0.8}
        with (
            patch("Action.time.perf_counter", side_effect=[1, 1.1, 1.31, 1.4]),
            patch("engine.outputs.SCREEN_BOUNDS.get", return_value=(0, 0, 1024, 768)),
        ):
            runner.update(held, mouse, None)
            self.assertTrue(runner.moving)
            self.assertAlmostEqual(runner.next_scroll_time, 1.3)
            runner.update(held, mouse, None)
            runner.update(held, mouse, None)
            self.assertEqual(mouse.scroll.call_count, 2)
            self.assertAlmostEqual(runner.next_scroll_time, 1.36)
            runner.update({"buttons": {}}, mouse, None)
            self.assertFalse(runner.moving)
            self.assertEqual(runner.next_scroll_time, float("inf"))

    def test_voice_stop_queued_behind_slow_start(self):
        started, release = Event(), Event()

        def send(name):
            if name.endswith("Start"):
                started.set()
                release.wait(2)

        action = CapsWriterRuntimeAction(None)
        with patch.object(action, "_send", side_effect=send) as invoke:
            try:
                action.press(None, None)
                self.assertTrue(started.wait(1))
                action.deactivate(None)
                self.assertEqual(invoke.call_count, 1)
            finally:
                release.set()
                _speech.submit(lambda: None).result(timeout=2)
            self.assertEqual(
                invoke.call_args_list,
                [call("CapsWriterGamepadStart"), call("CapsWriterGamepadStop")],
            )

    def test_idle_disconnect_cancelled_during_lookup(self):
        cancelled = Event()

        def lookup(*args, **kwargs):
            cancelled.set()
            return "00-11-22-33-44-55", "Pro Controller"

        with (
            patch.object(bluetooth, "_target", side_effect=lookup),
            patch.object(bluetooth, "_blueutil") as command,
        ):
            self.assertFalse(
                bluetooth.set_connection("Pro Controller", connect=False, cancelled=cancelled)
            )
            command.assert_not_called()

    def test_explicit_fallback(self):
        with patch.dict(os.environ, CC_NATIVE_HID="0"), native_wakeup() as wake:
            self.assertIsNone(wake)


@unittest.skipUnless(sys.platform == "darwin", "macOS kqueue")
class NativeWakeTests(unittest.TestCase):
    def setUp(self):
        self.source = WakeSource()
        self.addCleanup(self.source.close)
        rx, self.tx = os.pipe()
        self.addCleanup(self.close_writer)
        proc = SimpleNamespace(stdout=os.fdopen(rx, "rb"), poll=lambda: 0)
        with patch("engine.wakeup.subprocess.Popen", return_value=proc):
            self.source.start()

    def close_writer(self):
        if self.tx is not None:
            os.close(self.tx)
            self.tx = None

    def test_lost_helper_falls_back_and_no_long_sleep_before_first_input(self):
        os.write(self.tx, b"R+")
        self.assertTrue(self.source.wait(0.1))
        self.assertFalse(self.source.tracking)
        os.write(self.tx, b"I")
        self.assertTrue(self.source.wait(0.1))
        self.assertTrue(self.source.tracking)
        os.write(self.tx, b"-+")
        self.source.wait(0.1)
        self.assertFalse(self.source.tracking)
        self.close_writer()
        self.assertFalse(self.source.wait(0.1))
        self.assertFalse(self.source.available)

    def test_rearm_after_atomic_save_and_in_place_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profile.json"
            path.write_text("1")
            self.source.watch_profile(path)
            tmp = path.with_suffix(".new")
            tmp.write_text("2")
            tmp.replace(path)
            self.source.wait(0.2)
            self.assertTrue(self.source.profile_changed)
            self.source.watch_profile(path)
            self.assertFalse(self.source.profile_changed)
            path.write_text("3")
            self.source.wait(0.2)
            self.assertTrue(self.source.profile_changed)
