"""Profiles on disk: private, tolerant of damaged entries, and macro deletes reach every profile."""

import importlib
import json
import os
import stat
import tempfile
import unittest
from unittest import mock

from keyden import keymap


class ProfilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name}):
            from keyden import profiles
            self.mod = importlib.reload(profiles)

    def tearDown(self):
        self.tmp.cleanup()

    def test_file_is_private(self):
        self.mod.Profiles().save()
        self.assertEqual(stat.S_IMODE(self.mod.PROFILES_FILE.stat().st_mode), 0o600)

    def test_damaged_entries_are_skipped(self):
        self.mod.CONFIG_DIR.mkdir(parents=True)
        self.mod.PROFILES_FILE.write_text(json.dumps({
            "profiles": {"ok": "00" * 39, "short": "0011", "junk": "zz"},
            "keys": {"bad": "00"},
            "macros": [{"name": "good", "steps": [[True, 4, 10]]}, {"name": "big", "steps": [[True, 999, 10]]},
                       {"steps": []}],
            "lights_on_effect": "x",
        }))
        pr = self.mod.Profiles()
        self.assertEqual(list(pr.items), ["ok"])
        self.assertEqual(pr.keys, {})
        self.assertEqual([m.name for m in pr.macros], ["good"])

    def test_macro_delete_reindexes_every_profile(self):
        pr = self.mod.Profiles()
        for name, slot, macro in (("A", 11, 0), ("B", 12, 1)):
            t = keymap.KeyTable()
            t.set(slot, keymap.Action.macro(macro))
            pr.keys[name] = bytes(t.raw).hex()
        pr.macro_deleted(0)
        self.assertEqual(pr.get_keys("A").remapped_slots(), set())
        self.assertEqual(pr.get_keys("B").get(12), keymap.Action.macro(0))


if __name__ == "__main__":
    unittest.main()
