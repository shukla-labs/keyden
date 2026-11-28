"""Per-key colours for the Custom lighting effect: 128 slots x RGB (384 bytes).

Slot numbers are the key-table slots (checked on the keyboard: Esc = slot 0, F1 = slot 1, A = slot 46).
Read with cmd 0x0a, written with cmd 0x0b in the same chunks as the key table; the official reset writes
this block all black, which the tests compare against.
"""

from __future__ import annotations

from . import keymap
from . import protocol as p

TABLE_LEN = keymap.TABLE_LEN
CHUNK = keymap.CHUNK
OFF = (0, 0, 0)


class KeyColors:
    def __init__(self, raw: bytes = bytes(TABLE_LEN)):
        if len(raw) != TABLE_LEN:
            raise p.ProtocolError("key colours must be 384 bytes")
        self.raw = bytearray(raw)

    def copy(self) -> "KeyColors":
        return KeyColors(bytes(self.raw))

    def get(self, slot: int) -> tuple[int, int, int]:
        r, g, b = self.raw[3 * slot : 3 * slot + 3]
        return r, g, b

    def set(self, slot: int, rgb) -> None:
        self.raw[3 * slot : 3 * slot + 3] = bytes(int(c) & 0xFF for c in rgb)

    def fill(self, rgb) -> None:
        self.raw[:] = bytes(int(c) & 0xFF for c in rgb) * keymap.SLOTS

    def all_off(self) -> bool:
        return not any(self.raw)


def read_frames() -> list[tuple[bytes, int]]:
    return [(p.build_frame(p.CMD_GET_KEY_COLORS, CHUNK, off), CHUNK) for off in range(0, TABLE_LEN, CHUNK)]


def write_frames(colors: KeyColors) -> list[bytes]:
    frames = [p.build_frame(p.CMD_START)]
    for off in range(0, TABLE_LEN, CHUNK):
        frames.append(p.build_frame(p.CMD_SET_KEY_COLORS, CHUNK, off, bytes(colors.raw[off : off + CHUNK])))
    frames.append(p.build_frame(p.CMD_STOP))
    return frames
