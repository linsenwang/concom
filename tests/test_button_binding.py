import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import pygame

import profile_manager as pm
from button_binding import capture_event, input_key, plan_binding
from config_models import AxisMapping, ButtonMapping, DirectionMapping
from GenericController import GenericController


class BindingTests(unittest.TestCase):
    def setUp(self):
        self.profile = pm.load_profile("Nintendo Switch Pro Controller")
        self.hw = self.profile.hardware
        self.joy = Mock()
        self.joy.get_numbuttons.return_value = 20
        self.joy.get_numaxes.return_value = 6
        self.joy.get_numhats.return_value = 1
        self.joy.get_button.return_value = 0
        self.joy.get_axis.return_value = 0
        self.joy.get_hat.return_value = (0, 0)

    def test_swap_only_two_buttons(self):
        old = self.hw.inputs.copy()
        new, prompt = plan_binding(self.hw, "A", self.hw.get("B"))
        self.assertIn("交换", prompt)
        self.assertEqual(self.hw.inputs, old)
        old["A"], old["B"] = old["B"], old["A"]
        self.assertEqual(new.inputs, old)
        self.assertIs(plan_binding(new, "A", new.get("A"))[0], new)

    def test_ignore_other_devices_drift_release_and_sticks(self):
        hw = pm.load_profile("Xbox Series X Controller").hardware
        for event in (
            SimpleNamespace(type=pygame.JOYBUTTONDOWN, instance_id=4, button=0),
            SimpleNamespace(type=pygame.JOYBUTTONUP, instance_id=3, button=0),
            SimpleNamespace(type=pygame.JOYAXISMOTION, instance_id=3, axis=4, value=-1),
            SimpleNamespace(type=pygame.JOYAXISMOTION, instance_id=3, axis=4, value=0.3),
            SimpleNamespace(type=pygame.JOYAXISMOTION, instance_id=3, axis=0, value=1),
            SimpleNamespace(type=pygame.JOYHATMOTION, instance_id=3, hat=0, value=(1, 1)),
        ):
            self.assertIsNone(capture_event(event, 3, hw, "A"))

    def test_switch_dpad_swap_preserves_other_directions_across_reload(self):
        event = SimpleNamespace(type=pygame.JOYAXISMOTION, instance_id=0, axis=1, value=-1)
        direction = capture_event(event, 0, self.hw, "A")
        self.assertEqual(direction, DirectionMapping("axis", 1, -1))
        self.profile.hardware, prompt = plan_binding(self.hw, "A", direction)
        self.assertIn("交换", prompt)
        with tempfile.TemporaryDirectory() as folder:
            pm.save_profile(self.profile, folder)
            loaded = pm.load_profile(self.profile.name, folder)
            self.assertEqual(loaded, self.profile)
        reader = GenericController(loaded.hardware, self.joy)
        self.joy.get_axis.side_effect = lambda i: -1 if i == 1 else 0
        state = reader.read()
        self.assertTrue(state["buttons"]["A"])
        self.assertEqual(state["dy"], 0)
        self.joy.get_axis.side_effect = lambda i: 1
        state = reader.read()
        self.assertEqual((state["dx"], state["dy"]), (1, -1))
        self.joy.get_axis.side_effect = None
        self.joy.get_button.side_effect = lambda i: i == self.hw.get("A").index
        self.assertEqual(reader.read()["dy"], 1)

    def test_hat_rebind_does_not_trigger_previous_direction(self):
        hw = pm.load_profile("8BitDo Ultimate 2C Wireless").hardware
        new, _ = plan_binding(hw, input_key("UP", hw), ButtonMapping(index=17))
        reader = GenericController(new, self.joy)
        self.joy.get_hat.return_value = (1, 1)
        state = reader.read()
        self.assertEqual((state["dx"], state["dy"]), (1, 0))
        self.joy.get_button.side_effect = lambda i: i == 17
        self.assertEqual(reader.read()["dy"], 1)

    def test_trigger_button_swap(self):
        hw = pm.load_profile("Xbox Series X Controller").hardware
        new, _ = plan_binding(hw, "A", AxisMapping(index=4))
        reader = GenericController(new, self.joy)
        self.joy.get_axis.side_effect = lambda i: 1 if i == 4 else 0
        self.assertTrue(reader.read()["buttons"]["A"])
        self.joy.get_button.side_effect = lambda i: i == 0
        self.assertEqual(reader.read()["lt"], 1)
