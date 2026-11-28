"""Frames must match, byte for byte, what the official Windows app sent to the receiver."""

import unittest

from keyden import protocol as p

# Recorded from the official app (EvoFox Ronin Wireless v1.0) on 2026-11-28.
REC_START = "0401000100000000"
REC_STOP = "0402000200000000"
REC_READ_1 = "041d000518000000"
REC_READ_2 = "042c00050f180000"
REC_READ_1_REPLY = "041d00051800000000010304ff00d3d2c80700000000000000000000ff00000000"
REC_WRITE_1 = "049903061800000000010304ff00d3d2c8070000000000000000000000000000000000"
REC_WRITE_2 = "042e00060f1800000000000001"


def hexpad(h: str) -> bytes:
    b = bytes.fromhex(h)
    return b + bytes(p.FRAME_LEN - len(b))


class FrameTests(unittest.TestCase):
    def test_start_stop_match_recording(self):
        self.assertEqual(p.build_frame(p.CMD_START), hexpad(REC_START))
        self.assertEqual(p.build_frame(p.CMD_STOP), hexpad(REC_STOP))

    def test_read_frames_match_recording(self):
        frames = [f for f, _ in p.read_settings_frames()]
        self.assertEqual(frames, [hexpad(REC_READ_1), hexpad(REC_READ_2)])

    def test_write_frames_match_recording(self):
        block = bytearray(p.FUNC_LEN)
        block[0:24] = hexpad(REC_WRITE_1)[8:32]
        block[24:39] = hexpad(REC_WRITE_2)[8:23]
        frames = p.write_settings_frames(p.Settings.from_bytes(bytes(block)))
        self.assertEqual(frames[0], hexpad(REC_START))
        self.assertEqual(frames[1], hexpad(REC_WRITE_1))
        self.assertEqual(frames[2], hexpad(REC_WRITE_2))
        self.assertEqual(frames[3], hexpad(REC_STOP))

    def test_unknown_commands_refused(self):
        for cmd in (0x00, 0x0D, 0x03, 0xFF):
            with self.assertRaises(p.ProtocolError):
                p.build_frame(cmd)

    def test_reply_matching(self):
        frame = hexpad(REC_READ_1)
        self.assertTrue(p.reply_matches(frame, hexpad(REC_READ_1_REPLY)))
        self.assertFalse(p.reply_matches(frame, hexpad(REC_READ_2)))


class SettingsTests(unittest.TestCase):
    def setUp(self):
        reply = hexpad(REC_READ_1_REPLY)
        block = p.reply_payload(reply, 0x18) + bytes(0x0F)
        self.s = p.Settings.from_bytes(block)

    def test_decodes_recorded_values(self):
        # The Windows app showed Corrugated, colour 211/210/200 for this data.
        self.assertEqual(self.s.effect, 1)
        self.assertEqual(self.s.color, (211, 210, 200))
        self.assertEqual(self.s.brightness, 3)
        self.assertEqual(self.s.speed, 4)
        self.assertFalse(self.s.win_lock)

    def test_edits_touch_only_their_bytes(self):
        before = bytes(self.s.raw)
        s = self.s.copy()
        s.color = (255, 0, 0)
        diff = [i for i in range(p.FUNC_LEN) if before[i] != s.raw[i]]
        self.assertEqual(diff, [6, 7, 8])
        self.assertEqual(bytes(self.s.raw), before)  # copy is independent


class RecordedEditsTests(unittest.TestCase):
    """Edits reproduce the official app's writes (recording of 2026-11-28, second session)."""

    BEFORE = {1: 1, 2: 4, 4: 0xFF, 6: 0xFF, 9: 7, 28: 1}  # red, right-to-left
    AFTER_DIRECTION = {1: 1, 2: 4, 6: 0xFF, 9: 7}         # clicked "From left to right"

    @staticmethod
    def block(d):
        b = bytearray(p.FUNC_LEN)
        for i, v in d.items():
            b[i] = v
        return p.Settings.from_bytes(bytes(b))

    def test_direction_matches_recording(self):
        s = self.block(self.BEFORE)
        self.assertTrue(s.right_to_left)
        s.right_to_left = False
        self.assertEqual(bytes(s.raw), bytes(self.block(self.AFTER_DIRECTION).raw))

    def test_factory_reset_frames_validate(self):
        frames = p.factory_reset_frames()
        self.assertEqual(len(frames), 58)
        self.assertEqual(frames[0], p.build_frame(p.CMD_START))
        self.assertTrue(all(len(f) == p.FRAME_LEN for f in frames))


class RuleTests(unittest.TestCase):
    def test_in_app_fix_matches_rules_file(self):
        from pathlib import Path
        from keyden import device
        lines = [l for l in (Path(__file__).parents[1] / "70-keyden.rules").read_text().splitlines()
                 if l and not l.startswith("#")]
        self.assertEqual(lines, [device.RULE])
        self.assertNotIn("'", device.RULE)  # it's shown inside single quotes


if __name__ == "__main__":
    unittest.main()
