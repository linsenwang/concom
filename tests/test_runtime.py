import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, call, patch

import bluetooth
import profile_manager as pm
from Action import ProfileRunner
from config_models import (
    AxisMapping,
    ButtonMapping,
    CapsWriterAction,
    KeyAction,
    ModifierAction,
    MouseClickAction,
    MouseMoveAction,
    NoAction,
    Profile,
    WheelAction,
    WheelSegment,
)
from engine import options, service, session
from GenericController import GenericController

ADDRESS = "11-22-33-44-55-66"
XBOX = "Xbox Series X Controller"
PAD = {"name": "Xbox Wireless Controller", "address": ADDRESS}


class BluetoothTests(unittest.TestCase):
    def test_xbox_alias_and_verification(self):
        with patch("bluetooth._blueutil", side_effect=[json.dumps([PAD]), "", "0"]) as run:
            self.assertTrue(bluetooth.set_connection(XBOX, connect=False))
            self.assertEqual(
                run.call_args_list,
                [
                    call("--connected", "--format", "json"),
                    call("--disconnect", ADDRESS, timeout=3),
                    call("--is-connected", ADDRESS),
                ],
            )
        self.assertEqual(
            bluetooth.canonical_name("Pro Controller"),
            bluetooth.canonical_name("Nintendo Switch Pro Controller"),
        )

    def test_never_disconnect_generic_or_ambiguous_match(self):
        for devices in (
            [],
            [dict(PAD, name="Controller")],
            [PAD, PAD],
            [dict(PAD, address="invalid")],
            [dict(PAD, name=XBOX + " 2")],
        ):
            with patch("bluetooth._blueutil", return_value=json.dumps(devices)) as run:
                self.assertFalse(bluetooth.set_connection(XBOX, connect=False))
                self.assertEqual(run.call_count, 1)

    def test_connect_only_when_not_already_connected(self):
        with patch("bluetooth._blueutil", side_effect=[json.dumps([PAD]), "1", "1"]) as run:
            self.assertTrue(bluetooth.set_connection(XBOX, connect=True))
            self.assertNotIn("--connect", [c.args[0] for c in run.call_args_list])

    def test_nonzero_timeout_and_missing_tool(self):
        for outcome in (
            FileNotFoundError(),
            subprocess.TimeoutExpired("blueutil", 1),
            subprocess.CompletedProcess([], 1, "", "unavailable"),
        ):
            with patch("bluetooth.subprocess.run", side_effect=[outcome]):
                self.assertFalse(bluetooth.set_connection(XBOX, connect=False))

    def test_no_false_success_on_unchanged_state(self):
        with (
            patch("bluetooth._blueutil", side_effect=[json.dumps([PAD]), "", "1"]),
            patch("bluetooth.time.monotonic", side_effect=[1, 4]),
        ):
            self.assertFalse(bluetooth.set_connection(XBOX, connect=False))


class RunnerTests(unittest.TestCase):
    def setUp(self):
        overlay = patch("Action.RadialWheelOverlay")
        self.overlay = overlay.start().return_value
        self.addCleanup(overlay.stop)
        self.mouse = MagicMock()
        self.keyboard = MagicMock()
        self.profile = Profile()
        self.profile.get_default_layer().actions = {
            "RIGHT": KeyAction(key="x"),
            "A": MouseClickAction(),
            "B": CapsWriterAction(),
            "X": ModifierAction(target_layer="shift"),
            "HOME": NoAction(),
            "LEFT_STICK": MouseMoveAction(),
            "Y": WheelAction(
                pointer_x="dx",
                pointer_y="dy",
                segments=[WheelSegment(label="test", action={"kind": "key", "key": "y"})],
            ),
        }
        self.profile.get_or_create_layer("shift")
        self.runner = ProfileRunner(self.profile)

    def update(self, *buttons, **axes):
        self.runner.update(
            {"buttons": dict.fromkeys(buttons, True), **axes}, self.mouse, self.keyboard
        )

    def test_same_frame_claim_and_single_commit(self):
        self.update("Y", "RIGHT", dx=1)
        self.keyboard.tap.assert_not_called()
        self.update("Y")
        self.update("Y")
        self.update()
        self.keyboard.tap.assert_called_once_with("y")

    def test_cancel_on_button_release_and_layer_change(self):
        self.update("Y", "RIGHT", dx=1)
        self.update("RIGHT", dx=1)
        self.update()
        self.update("Y", "RIGHT", dx=1)
        self.update("X", "Y", "RIGHT", dx=1)
        self.update("X")
        self.update()
        self.keyboard.tap.assert_not_called()
        self.update("RIGHT")
        self.keyboard.tap.assert_called_once_with("x")

    def test_cancel_stick_guard(self):
        wheel = self.profile.get_action("default", "Y")
        wheel.pointer_x, wheel.pointer_y = "lx", "ly"
        self.update("Y", lx=1)
        self.update("Y", lx=0.4)
        self.update(lx=0.4)
        self.update()
        self.keyboard.tap.assert_not_called()
        self.assertFalse(self.mouse.method_calls)

    def test_release_drag_and_recording(self):
        with patch("Action.CapsWriterRuntimeAction._call_hammerspoon") as speech:
            self.update("A", "B")
            self.update("A", "B", "X")
            self.update()
            self.update("A", "B")
            self.runner.close()
            self.runner.close()
            self.assertEqual(self.mouse.press.call_count, 2)
            self.assertEqual(self.mouse.release.call_count, 2)
            self.assertEqual(
                speech.call_args_list,
                [call("CapsWriterGamepadStart"), call("CapsWriterGamepadStop")] * 2,
            )

    def test_digital_trigger_and_uninitialized_analog_trigger(self):
        joy = Mock()
        joy.get_numbuttons.return_value = 1
        joy.get_numaxes.return_value = 1
        joy.get_button.return_value = 1
        joy.get_axis.side_effect = [0, -1, 0]
        hw = self.profile.hardware
        hw.set("rt", ButtonMapping(index=0))
        hw.set("lt", AxisMapping(index=0))
        reader = GenericController(hw, joy)
        state = reader.read()
        self.assertEqual(state["rt"], 1)
        self.assertEqual(state["lt"], 0)
        self.assertEqual(reader.read()["lt"], 0)
        self.assertEqual(reader.read()["lt"], 0.5)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.joy = Mock()
        self.joy.get_name.return_value = XBOX
        self.joy.get_numbuttons.return_value = 1
        self.joy.get_numaxes.return_value = 0
        self.joy.get_button.return_value = 0
        self.devices = SimpleNamespace(connected={7: self.joy})
        self.profile = Profile(name=XBOX)
        self.profile.hardware.set("A", ButtonMapping(index=0))
        self.profile.set_action("default", "A", KeyAction(key="a"))
        self.args = SimpleNamespace(idle_timeout=1, idle_action="standby")
        self.mouse, self.keyboard = MagicMock(), MagicMock()
        self.t = 0
        self.fn = lambda: None

        def pump():
            self.t += 1
            self.fn()
            if self.t >= 10:
                self.devices.connected.clear()

        self.devices.pump = pump
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(pm.save_profile(self.profile, self.temp.name))

    def session(self, paused=lambda: False):
        with (
            patch("engine.session.time.perf_counter", side_effect=lambda: self.t),
            patch("engine.session._pace", return_value=0),
            patch("profile_manager.profile_path", return_value=self.path),
            patch("runtime_lock.output_paused", side_effect=paused),
            patch("bluetooth.set_connection", return_value=False) as self.connection,
        ):
            return session.ControllerSession(
                self.devices,
                7,
                XBOX,
                self.profile,
                self.mouse,
                self.keyboard,
                session.SessionOptions(**vars(self.args)),
            ).run()

    def test_standby_does_not_loop_on_wired_pad(self):
        self.assertFalse(self.session())
        self.connection.assert_called_once_with(XBOX, connect=False)

    def test_resume_input_after_failed_disconnect(self):
        self.fn = lambda: setattr(self.joy.get_button, "return_value", int(self.t >= 5))
        self.assertFalse(self.session())
        self.connection.assert_called_once()
        self.keyboard.tap.assert_called_once_with("a")

    def test_explicit_exit_and_disable(self):
        self.args.idle_action = "exit"
        self.assertTrue(self.session())
        self.connection.assert_called_once()
        self.args.idle_timeout = 0
        self.assertFalse(self.session())
        self.connection.assert_not_called()

    def test_active_input_prevents_timeout(self):
        self.joy.get_button.return_value = 1
        self.assertFalse(self.session())
        self.connection.assert_not_called()

    def test_invalid_reload_then_recovery(self):
        self.args.idle_timeout = 0

        def update():
            if self.t == 2:
                self.path.write_text("{")
            if self.t == 5:
                new = Profile(name=XBOX, hardware=self.profile.hardware)
                new.set_action("default", "A", KeyAction(key="b"))
                pm.save_profile(new, self.temp.name)
            self.joy.get_button.return_value = int(self.t in (3, 6))

        self.fn = update
        self.session()
        self.assertEqual(self.keyboard.tap.call_args_list, [call("a"), call("b")])

    def test_preference_skips_unmapped_first_device(self):
        other = Mock()
        other.get_name.return_value = "Not Configured"
        self.devices.connected = {1: other, 7: self.joy}
        self.assertEqual(service.discover(self.devices, None)[0], 7)
        self.assertEqual(service.discover(self.devices, "Xbox Wireless Controller")[0], 7)

    def test_discovery_marker_tracks_only_missing_sdl_devices(self):
        marker = self.path.parent / "waiting"
        other = Mock()
        other.get_name.return_value = "Not Configured"
        for preferred in (None, XBOX):
            with self.subTest(preferred=preferred):
                marker.write_text("stale")
                self.devices.connected.clear()
                states = []

                def connect(_, states=states):
                    states.append(marker.read_text() if marker.exists() else None)
                    if len(states) == 1:
                        self.devices.connected[1] = other
                    else:
                        self.devices.connected[7] = self.joy

                with patch("engine.service.time.sleep", side_effect=connect):
                    found = service.discover(self.devices, preferred, marker)
                self.assertEqual(found[0], 7)
                self.assertEqual(states, [None if preferred else str(os.getpid()), None])
                self.assertFalse(marker.exists())

    def test_preview_resumes_only_after_release(self):
        self.args.idle_timeout = 0
        self.fn = lambda: setattr(
            self.joy.get_button, "return_value", int(self.t in (1, 2, 3, 4, 7))
        )
        self.session(paused=lambda: self.t <= 2)
        self.keyboard.tap.assert_called_once_with("a")

    def test_pause_lock_released_on_close(self):
        from runtime_lock import fcntl, output_paused, suspend_output

        if not fcntl:
            self.skipTest("no advisory locks")
        with patch(
            "runtime_lock.Path",
            return_value=Mock(with_name=Mock(return_value=self.path.parent / "test.lock")),
        ):
            self.assertFalse(output_paused())
            with suspend_output():
                with suspend_output():
                    self.assertTrue(output_paused())
                self.assertTrue(output_paused())
            self.assertFalse(output_paused())

    def test_bad_environment_falls_back_to_profile(self):
        for raw in ("nan", "-1", "inf", "not a number"):
            with patch.dict(os.environ, CC_IDLE_TIMEOUT=raw):
                self.assertEqual(options._idle_timeout_seconds(42), 42)
