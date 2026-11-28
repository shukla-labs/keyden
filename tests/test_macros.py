"""Macro blocks must match the official app's recorded traffic (apart from the bytes it leaves uninitialised)."""

import unittest
from pathlib import Path

from keyden import macros as m, protocol as p

DATA = Path(__file__).with_name("data")
JUNK = range(6, 16)  # left uninitialised by the official app


def recorded_block():
    block = bytearray()
    for line in (DATA / "two_macros.txt").read_text().splitlines():
        f = bytes.fromhex(line.split()[2])
        if f[3] == p.CMD_SET_MACROS:
            off, n = f[5] | f[6] << 8, f[4]
            block[off : off + n] = f[8 : 8 + n]
    return bytes(block)


HI = m.Macro("Hi", [m.Step(True, 0x0B, 156), m.Step(False, 0x0B, 625), m.Step(True, 0x0C, 141), m.Step(False, 0x0C, 0)])
REOPEN = m.Macro("ReopenTab", [m.Step(True, 0xE0, 485), m.Step(True, 0xE1, 562), m.Step(True, 0x17, 203),
                               m.Step(False, 0x17, 32), m.Step(False, 0xE0, 62), m.Step(False, 0xE1, 0)])


class MacroTests(unittest.TestCase):
    def test_two_macros_match_recording(self):
        rec = recorded_block()
        ours = m.build_block([HI, REOPEN])
        self.assertEqual(len(ours), len(rec))
        diff = [i for i in range(len(rec)) if rec[i] != ours[i]]
        # Only the unused header bytes and each record's 2 unused bytes may differ.
        allowed = set(JUNK) | {20 + 2, 20 + 3, 40 + 2, 40 + 3}
        self.assertTrue(set(diff) <= allowed, f"unexpected differences at {sorted(set(diff) - allowed)}")

    def test_recorded_steps_decode(self):
        hi, reopen = m.parse_block(recorded_block())
        self.assertEqual(hi, HI.steps)
        self.assertEqual(reopen, REOPEN.steps)

    def test_frames_and_limits(self):
        frames = m.write_frames([HI, REOPEN])
        self.assertEqual(frames[0], p.build_frame(p.CMD_START))
        self.assertEqual(frames[-1], p.build_frame(p.CMD_STOP))
        self.assertEqual([f[4] for f in frames[1:-1]], [0x18, 0x18, 0x14])  # same chunking as recorded
        with self.assertRaises(p.ProtocolError):
            m.build_block([m.Macro("empty")])
        with self.assertRaises(p.ProtocolError):
            m.build_block([HI] * (m.MAX_MACROS + 1))


if __name__ == "__main__":
    unittest.main()
