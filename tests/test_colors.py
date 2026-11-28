"""Per-key colour frames must match the official reset's colour block byte for byte."""

import unittest

from keyden import colors, keymap, protocol as p


class ColorTests(unittest.TestCase):
    def test_black_block_matches_reset_recording(self):
        recorded = [f for f in p.factory_reset_frames() if f[3] == p.CMD_SET_KEY_COLORS]
        frames = colors.write_frames(colors.KeyColors())
        self.assertEqual(frames[1:-1], recorded)
        self.assertEqual((frames[0][3], frames[-1][3]), (p.CMD_START, p.CMD_STOP))

    def test_slots_follow_key_table(self):
        c = colors.KeyColors()
        c.set(keymap.slot_for_key({"code": 0x29}), (255, 0, 0))  # Esc, checked on the keyboard: slot 0
        self.assertEqual(c.raw[0:3], bytes([255, 0, 0]))
        self.assertEqual(keymap.slot_for_key({"code": 0x04}), 46)  # A, checked on the keyboard
        c.fill((1, 2, 3))
        self.assertEqual(c.get(127), (1, 2, 3))
        self.assertFalse(c.all_off())

    def test_read_frames(self):
        self.assertEqual([f[3] for f, _ in colors.read_frames()], [p.CMD_GET_KEY_COLORS] * 16)
        self.assertEqual([f[3] for f, _ in keymap.read_frames()], [p.CMD_GET_KEYS] * 16)


if __name__ == "__main__":
    unittest.main()
