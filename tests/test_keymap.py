"""Key-table writes must match the official app's recorded traffic byte for byte."""

import unittest
from pathlib import Path

from keyden import keymap, protocol as p

DATA = Path(__file__).with_name("data")


def recorded(name):
    frames = []
    for line in (DATA / name).read_text().splitlines():
        f = bytes.fromhex(line.split()[2])
        if f[3] != 0x03:  # the official app also re-reads device info first; not needed for the write
            frames.append(f)
    return frames


class KeymapTests(unittest.TestCase):
    def test_caps_to_left_ctrl_matches_recording(self):
        caps = next(i for i in range(keymap.SLOTS) if keymap.DEFAULT_TABLE[3 * i : 3 * i + 3] == bytes([0x20, 0, 0x39]))
        t = keymap.KeyTable()
        t.set(caps, keymap.Action.key(0, 0x01))  # recorded as 20 01 00
        self.assertEqual(keymap.write_frames(t), recorded("remap_caps_to_ctrl.txt"))

    def test_recorded_entry_encodings(self):
        self.assertEqual(keymap.Action.media(0x00E9).encode(), bytes.fromhex("30e900"))
        self.assertEqual(keymap.Action.mouse(0x01).encode(), bytes.fromhex("100100"))
        self.assertEqual(keymap.Action.key(0, 0x01).describe(), "Left Ctrl")

    def test_slot_lookup_and_reset(self):
        f1 = keymap.slot_for_key({"code": 0x3A})
        self.assertEqual(f1, 1)  # recorded: F1 lives in slot 1
        t = keymap.KeyTable()
        t.set(f1, keymap.Action.media(0x00E9))
        self.assertEqual(t.remapped_slots(), {f1})
        t.reset_slot(f1)
        self.assertEqual(t.remapped_slots(), set())
        self.assertIsNone(keymap.slot_for_key({"code": 0}))

    def test_modifier_keys_have_slots(self):
        # In the factory table modifiers are a bit with no key code: Left Shift = 20 02 00 in slot 60.
        expected = {0xE1: (60, "Left Shift"), 0xE5: (72, "Right Shift"), 0xE0: (75, "Left Ctrl"),
                    0xE3: (76, "Left Win"), 0xE2: (77, "Left Alt"), 0xE6: (85, "Right Alt")}
        t = keymap.KeyTable()
        for code, (slot, name) in expected.items():
            self.assertEqual(keymap.slot_for_key({"code": code}), slot)
            self.assertEqual(t.get(slot).describe(), name)
        self.assertIsNone(keymap.slot_for_key({"code": 0xAE}))  # Fn is handled by the keyboard itself

    def test_choosing_a_modifier_key_uses_its_bit(self):
        self.assertEqual(keymap.Action.key(0xE0).encode(), bytes([0x20, 0x01, 0x00]))  # as recorded for Left Ctrl
        self.assertEqual(keymap.Action.key(0xE5, 0x01).encode(), bytes([0x20, 0x21, 0x00]))  # Ctrl + Right Shift


class RecordedTypesTests(unittest.TestCase):
    def test_session5_entries(self):
        # F10 fire key with the defaults (50 ms, 2 keys), F9 Power, F8 Office "Copy"
        self.assertEqual(keymap.Action.fire(50, 2).encode(), bytes.fromhex("143202"))
        self.assertEqual(keymap.Action.system(1).encode(), bytes.fromhex("400100"))
        self.assertEqual(keymap.Action.office(0x06).encode(), bytes.fromhex("201006"))
        self.assertEqual(keymap.Action.office(0x06).describe(), "Copy")
        self.assertEqual(keymap.Action.macro(1).encode(), bytes.fromhex("700100"))

    def test_session7_release_modes_and_system(self):
        recorded = {(0,): "700000", (1,): "700001", (2,): "700002", (3,): "700003"}
        for (mode,), hexval in recorded.items():
            self.assertEqual(keymap.Action.macro(0, mode).encode(), bytes.fromhex(hexval))
        self.assertEqual(keymap.Action.macro_times(0, 3).encode(), bytes.fromhex("710003"))
        self.assertEqual(keymap.Action.system(2).encode(), bytes.fromhex("400200"))  # Sleep
        self.assertEqual(keymap.Action.system(4).encode(), bytes.fromhex("400400"))  # Wake up
        self.assertEqual([n for n, _ in keymap.SYSTEM], [1, 2, 4])

    def test_macro_delete_reindexes(self):
        t = keymap.KeyTable()
        t.set(11, keymap.Action.macro(0))
        t.set(12, keymap.Action.macro(1))
        t.macro_deleted(0)
        self.assertEqual(t.raw[33:36], keymap.DEFAULT_TABLE[33:36])
        self.assertEqual(t.get(12), keymap.Action.macro(0))


class OtherSettingsTests(unittest.TestCase):
    def test_recorded_values(self):
        s = p.Settings()
        s.report_rate = 250
        s.nkro = True
        s.wasd_swap = True
        s.win_lock = True
        self.assertEqual((s.raw[22], s.raw[20], s.raw[19], s.raw[21]), (2, 1, 1, 1))
        s.report_rate = 1000
        self.assertEqual(s.raw[22], 0)


if __name__ == "__main__":
    unittest.main()
