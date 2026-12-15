import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import profile_manager as pm
from config_gui import wheel_action_to_spec, wheel_spec_to_action
from config_models import ButtonMapping, KeyAction, NoAction, Profile, validate_action
from run_mapping_tool import combine_mapping, save_mapped_profile
from wheel_overlay import direction_to_index, wedge_angles


class ProfileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.profile = Profile(name="Test Controller")
        self.profile.hardware.set("A", ButtonMapping(index=0))
        self.profile.set_action("default", "A", KeyAction(key="a"))
        self.path = Path(pm.save_profile(self.profile, self.folder))

    def test_existing_profiles_round_trip(self):
        profiles = pm.list_profiles()
        self.assertGreaterEqual(len(profiles), 3)
        for name in profiles:
            with self.subTest(name=name):
                profile = pm.load_profile(name)
                pm.save_profile(profile, self.folder)
                self.assertEqual(pm.load_profile(name, self.folder), profile)

    def test_uses_profile_alias_before_mismatched_legacy_map(self):
        self.assertEqual(pm.load_profile("Pro Controller").name, "Nintendo Switch Pro Controller")
        self.assertEqual(pm.load_profile("Xbox Wireless Controller").name, "Xbox Series X Controller")

    def test_preserve_legacy_migration_name(self):
        (self.folder / "map_New.json").write_text(
            json.dumps({"name": self.profile.name, "A": ["button", 2]})
        )
        old = self.path.read_bytes()
        migrated = pm.load_profile("New", self.folder)
        self.assertEqual(migrated.hardware.name, "New")
        self.assertEqual(migrated.hardware.get("A").index, 2)
        self.assertTrue(migrated.layers["default"].actions)
        self.assertEqual(old, self.path.read_bytes())

    def test_atomic_save_failure_leaves_old_profile(self):
        old = self.path.read_bytes()
        self.profile.settings.idle_timeout = 15
        with patch("profile_manager.os.replace", side_effect=OSError), self.assertRaises(OSError):
            pm.save_profile(self.profile, self.folder)
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(list(self.folder.iterdir()), [self.path])

    def test_invalid_data_is_rejected(self):
        data = json.loads(self.path.read_text())
        for key, value in (
            ("idle_timeout", -1),
            ("idle_timeout", float("nan")),
            ("poll_interval", 0),
            ("idle_action", "misspelling"),
        ):
            with self.subTest(key=key, value=value):
                bad = dict(data, settings={key: value})
                self.path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    pm.read_profile(self.path)
        for action in (
            {"kind": "key", "key": "misspelling"},
            {"kind": "unknown"},
            {"kind": "key", "modifiers": "cmd"},
            {"kind": "wheel", "segments": []},
            {"kind": "wheel", "segments": [{"action": {"kind": "key", "key": ""}}]},
        ):
            data["layers"]["default"]["A"] = action
            self.path.write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                pm.read_profile(self.path)

    def test_editor_specs(self):
        for spec in ("cmd+shift+w", "cmd++", "+", "enter", "click:right", "run:echo a+b"):
            self.assertEqual(wheel_action_to_spec(wheel_spec_to_action(spec)), spec)
        for spec in ("cmd+opt+a", "cmd+"):
            with self.assertRaises(ValueError):
                wheel_spec_to_action(spec)
        validate_action(NoAction())

    def test_map_save_keeps_actions_and_settings(self):
        self.profile.settings.idle_action = "exit"
        with patch("run_mapping_tool.load_profile", return_value=self.profile), patch(
            "run_mapping_tool.save_profile", side_effect=lambda p: pm.save_profile(p, self.folder)
        ):
            mapping = {"name": self.profile.name, "A": ("button", 9)}
            save_mapped_profile(mapping)
            self.assertIn("name", mapping)
            with self.assertRaises(ValueError):
                save_mapped_profile({"name": self.profile.name})
        new = pm.read_profile(self.path)
        self.assertEqual(new.get_action("default", "A").key, "a")
        self.assertEqual(new.settings.idle_action, "exit")
        self.assertEqual(new.hardware.get("A").index, 9)

    def test_dpad_variants(self):
        base = [None] * 16
        axes = combine_mapping("pad", base + [("axis", 3)] * 2 + [("axis", 1)] * 2)
        self.assertEqual(axes["dpad"], {"type": "axes", "x_axis": 1, "y_axis": 3})
        self.assertEqual(combine_mapping("pad", base + [("hat", 0)] * 4)["dpad"], ("hat", 0))
        self.assertIn("DPAD_UP", combine_mapping("pad", base + [("button", i) for i in range(4)]))
        with self.assertRaises(ValueError):
            combine_mapping("pad", base + [("hat", 0)] * 3 + [None])

    def test_wheel_layout(self):
        for i, (x, y) in enumerate(((0, 1), (1, 0), (0, -1), (-1, 0))):
            self.assertEqual(direction_to_index(x, y, 4, 0.45), i)
        self.assertEqual(direction_to_index(0, 0, 4, 0.45), -1)
        self.assertEqual(wedge_angles(0, 3, [2, 1, 1]), (-90, 90))
        for xy in [(0, 1), (1, 0), (0, -1), (-1, 0)]:
            self.assertEqual(direction_to_index(*xy, 3, 0.45, [0, 1, 0]), 1)
