import unittest
from types import SimpleNamespace

from config_models import HardwareMapping, ProfileSettings
from editor.mapping import MappingSession, combine_mapping
from editor.values import edited_settings
from engine.sdl import pygame
from profile_manager import build_default_profile


def press(instance, button):
    return SimpleNamespace(type=pygame.JOYBUTTONDOWN, instance_id=instance, button=button)


class EditingTests(unittest.TestCase):
    def test_mapping_uses_only_selected_instance_and_resets_on_unplug(self):
        capture = MappingSession()
        capture.skip()
        self.assertFalse(capture.entries)
        capture.consume({3, 7}, [press(7, 0), press(7, 1)])
        self.assertEqual(capture.instance, 7)
        self.assertFalse(capture.entries)
        capture.consume({3, 7}, [press(3, 8), press(7, 2), press(7, 3)])
        self.assertEqual(capture.entries, [("button", 2)])
        capture.skip()
        capture.undo()
        self.assertEqual(capture.entries, [("button", 2)])
        capture.consume({3}, [])
        self.assertIsNone(capture.instance)
        self.assertFalse(capture.entries)
        with self.assertRaises(ValueError):
            combine_mapping("Pad", capture.entries)

    def test_settings_remain_unmodified_until_save(self):
        old = ProfileSettings(poll_interval=0.003)
        updated = edited_settings(old, f"{1 / old.poll_interval:.10g}", "15", "断开并退出")
        self.assertEqual(updated.poll_interval, 0.003)
        self.assertEqual(updated.idle_action, "exit")
        self.assertEqual(updated.idle_timeout, 15)
        self.assertEqual(old.idle_action, "standby")
        self.assertEqual(old.idle_timeout, 600)

    def test_defaults_are_independent(self):
        left = build_default_profile(HardwareMapping(name="Left"))
        right = build_default_profile(HardwareMapping(name="Right"))
        left.get_action("layer_X", "RIGHT").modifiers.clear()
        self.assertEqual(right.get_action("layer_X", "RIGHT").modifiers, ["cmd", "alt"])
        self.assertEqual(right.get_action("default", "X").target_layer, "layer_X")
