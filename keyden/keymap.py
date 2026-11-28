"""Key remapping: the keyboard's 128-slot key table (3 bytes per slot).

Entry formats, as recorded from the official Windows app on 2026-11-28:

    20 MM KK   keyboard key KK (HID usage) with modifier bits MM (01 = Left Ctrl)
    30 LL HH   media / consumer key, 16-bit usage (e9 00 = Volume Up)
    10 BB 00   mouse button BB (01 = left click)
    70 NN 00   macro NN (shown, not created by this app yet)

The official app writes the whole table (cmd 0x09) plus the unchanged Fn-layer table
(cmd 0x27) on every save. It never reads the current table back (cmd 0x07 returns the
factory layout), but the official web app does, with cmd 0x08; this app reads it on connect
so it always shows what is really on the keyboard, and keeps a copy per profile.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from . import protocol as p

TABLE_LEN = 0x180
SLOTS = TABLE_LEN // 3
CHUNK = 0x18

TYPE_KEY, TYPE_MEDIA, TYPE_MOUSE, TYPE_MACRO = 0x20, 0x30, 0x10, 0x70
TYPE_FIRE, TYPE_SYSTEM = 0x14, 0x40  # recorded: fire key 14 <interval ms> <count>; system 40 <n> 00 (01 = Power)

SYSTEM = [(1, "Power"), (2, "Sleep"), (4, "Wake up")]  # all three recorded: 40 01 00, 40 02 00, 40 04 00

TYPE_MACRO_TIMES = 0x71  # recorded: 71 <macro> <count> = "Stop after the specified number of times"
MACRO_MODES = [  # recorded third byte of 70 <macro> <mode>
    (0, "Regular"), (1, "Release stop"), (2, "Press down"), (3, "Release immediately"),
]

RIGHT_CTRL = 0x10
OFFICE = [  # official app's Office Key list; recorded: Copy = Right Ctrl + C (20 10 06)
    ("Open", 0x12), ("New", 0x11), ("Undo", 0x1D), ("Save", 0x16), ("Copy", 0x06), ("Cut", 0x1B),
    ("Paste", 0x19), ("Select all", 0x04), ("Find", 0x09), ("Print", 0x13), ("Redo", 0x1C),
]

MODIFIERS = [(0x01, "Ctrl"), (0x02, "Shift"), (0x04, "Alt"), (0x08, "Win")]  # HID modifier bits; Ctrl recorded

MEDIA = [  # HID consumer usages; Volume Up recorded, the rest are the standard codes in the same format
    (0x00E9, "Volume up"), (0x00EA, "Volume down"), (0x00E2, "Mute"), (0x00CD, "Play / pause"),
    (0x00B5, "Next track"), (0x00B6, "Previous track"), (0x00B7, "Stop"),
    (0x0192, "Calculator"), (0x018A, "Email"), (0x0223, "Browser home"), (0x0194, "File manager"),
]

MOUSE = [(0x01, "Left click"), (0x02, "Right click"), (0x04, "Middle click"),  # left recorded; HID button bits
         (0x08, "Back"), (0x10, "Forward")]

# Keyboard keys to choose from: HID usage -> name.
KEYS = {
    **{0x04 + i: chr(ord("A") + i) for i in range(26)},
    **{0x1E + i: str((i + 1) % 10) for i in range(10)},
    0x28: "Enter", 0x29: "Esc", 0x2A: "Backspace", 0x2B: "Tab", 0x2C: "Space", 0x2D: "-", 0x2E: "=",
    0x2F: "[", 0x30: "]", 0x31: "\\", 0x33: ";", 0x34: "'", 0x35: "`", 0x36: ",", 0x37: ".", 0x38: "/",
    0x39: "Caps Lock",
    **{0x3A + i: f"F{i + 1}" for i in range(12)},
    0x46: "Print Screen", 0x47: "Scroll Lock", 0x48: "Pause", 0x49: "Insert", 0x4A: "Home", 0x4B: "Page Up",
    0x4C: "Delete", 0x4D: "End", 0x4E: "Page Down", 0x4F: "Right", 0x50: "Left", 0x51: "Down", 0x52: "Up",
    0x65: "Menu",
    0xE0: "Left Ctrl", 0xE1: "Left Shift", 0xE2: "Left Alt", 0xE3: "Left Win",
    0xE4: "Right Ctrl", 0xE5: "Right Shift", 0xE6: "Right Alt", 0xE7: "Right Win",
}


@dataclass(frozen=True)
class Action:
    kind: int
    a: int = 0
    b: int = 0

    def encode(self) -> bytes:
        return bytes([self.kind, self.a, self.b])

    @classmethod
    def decode(cls, raw: bytes) -> "Action":
        return cls(raw[0], raw[1], raw[2])

    @classmethod
    def key(cls, hid: int, mods: int = 0) -> "Action":
        if 0xE0 <= hid <= 0xE7:  # a modifier key is sent as its bit, as the official app does (Left Ctrl = 20 01 00)
            return cls(TYPE_KEY, mods | 1 << (hid - 0xE0), 0)
        return cls(TYPE_KEY, mods, hid)

    @classmethod
    def media(cls, usage: int) -> "Action":
        return cls(TYPE_MEDIA, usage & 0xFF, usage >> 8)

    @classmethod
    def mouse(cls, button: int) -> "Action":
        return cls(TYPE_MOUSE, button, 0)

    @classmethod
    def macro(cls, index: int, mode: int = 0) -> "Action":
        return cls(TYPE_MACRO, index, mode)

    @classmethod
    def macro_times(cls, index: int, times: int) -> "Action":
        return cls(TYPE_MACRO_TIMES, index, max(1, min(times, 255)))

    @classmethod
    def fire(cls, interval_ms: int, count: int) -> "Action":
        return cls(TYPE_FIRE, max(1, min(interval_ms, 255)), max(1, min(count, 255)))

    @classmethod
    def system(cls, n: int) -> "Action":
        return cls(TYPE_SYSTEM, n, 0)

    @classmethod
    def office(cls, hid: int) -> "Action":
        return cls(TYPE_KEY, RIGHT_CTRL, hid)

    def describe(self, macro_names: list[str] | None = None) -> str:
        if self.kind == TYPE_KEY and self.a == RIGHT_CTRL:
            office = {hid: name for name, hid in OFFICE}
            if self.b in office:
                return office[self.b]
        if self.kind == TYPE_FIRE:
            return f"Fire key ({self.b}× every {self.a} ms)"
        if self.kind == TYPE_SYSTEM:
            return dict(SYSTEM).get(self.a, f"System {self.a}")
        if self.kind == TYPE_KEY and self.b == 0 and self.a and self.a & (self.a - 1) == 0:
            return KEYS[0xE0 + self.a.bit_length() - 1]  # a modifier key on its own, e.g. 20 20 00 = Right Shift
        if self.kind == TYPE_KEY:
            mods ="+".join(n for bit, n in MODIFIERS if self.a & bit) or ("Right Ctrl" if self.a & RIGHT_CTRL else "")
            name = KEYS.get(self.b, f"key 0x{self.b:02x}") if self.b else ""
            return "+".join(x for x in (mods, name) if x) or "Nothing"
        if self.kind == TYPE_MEDIA:
            usage = self.a | self.b << 8
            return dict(MEDIA).get(usage, f"Media 0x{usage:04x}")
        if self.kind == TYPE_MOUSE:
            return dict(MOUSE).get(self.a, f"Mouse 0x{self.a:02x}")
        if self.kind in (TYPE_MACRO, TYPE_MACRO_TIMES):
            name = f"“{macro_names[self.a]}”" if macro_names and self.a < len(macro_names) else str(self.a + 1)
            if self.kind == TYPE_MACRO_TIMES:
                return f"Macro {name}, {self.b}×"
            mode = dict(MACRO_MODES).get(self.b, "")
            return f"Macro {name}" + (f" ({mode.lower()})" if self.b else "")
        return f"Special ({self.encode().hex()})"


def _tables_from_reset() -> tuple[bytes, bytes]:
    main, fn = bytearray(TABLE_LEN), bytearray(TABLE_LEN)
    for f in p.factory_reset_frames():
        if f[3] in (0x09, 0x27):
            off, n = f[5] | f[6] << 8, f[4]
            (main if f[3] == 0x09 else fn)[off : off + n] = f[8 : 8 + n]
    return bytes(main), bytes(fn)


DEFAULT_TABLE, DEFAULT_FN_TABLE = _tables_from_reset()


def slot_for_key(layout_key: dict) -> int | None:
    """Table slot of a key on the picture, matched by its factory HID code. None = not remappable."""
    code = layout_key.get("code")
    if not code:
        return None
    # Modifier keys (HID E0..E7) are stored as a modifier bit with no key code, e.g. Left Shift = 20 02 00.
    want = (TYPE_KEY, 1 << (code - 0xE0), 0) if 0xE0 <= code <= 0xE7 else (TYPE_KEY, 0, code)
    for i in range(SLOTS):
        if tuple(DEFAULT_TABLE[3 * i : 3 * i + 3]) == want:
            return i
    return None


class KeyTable:
    def __init__(self, raw: bytes = DEFAULT_TABLE):
        if len(raw) != TABLE_LEN:
            raise p.ProtocolError("key table must be 384 bytes")
        self.raw = bytearray(raw)

    def copy(self) -> "KeyTable":
        return KeyTable(bytes(self.raw))

    def get(self, slot: int) -> Action:
        return Action.decode(self.raw[3 * slot : 3 * slot + 3])

    def set(self, slot: int, action: Action) -> None:
        self.raw[3 * slot : 3 * slot + 3] = action.encode()

    def reset_slot(self, slot: int) -> None:
        self.raw[3 * slot : 3 * slot + 3] = DEFAULT_TABLE[3 * slot : 3 * slot + 3]

    def macro_slots(self) -> set[int]:
        return {i for i in range(SLOTS) if self.raw[3 * i] in (TYPE_MACRO, TYPE_MACRO_TIMES)}

    def macro_deleted(self, index: int) -> None:
        """Keys playing the deleted macro go back to default; later macros move down one place."""
        for i in self.macro_slots():
            n = self.raw[3 * i + 1]
            if n == index:
                self.reset_slot(i)
            elif n > index:
                self.raw[3 * i + 1] = n - 1

    def remapped_slots(self) -> set[int]:
        return {i for i in range(SLOTS) if self.raw[3 * i : 3 * i + 3] != DEFAULT_TABLE[3 * i : 3 * i + 3]}


def read_frames() -> list[tuple[bytes, int]]:
    """The keyboard's current key table (cmd 0x08), in the chunks the table is written in."""
    return [(p.build_frame(p.CMD_GET_KEYS, CHUNK, off), CHUNK) for off in range(0, TABLE_LEN, CHUNK)]


def write_frames(table: KeyTable) -> list[bytes]:
    """start, key table, Fn table (unchanged), stop: what the official app sends on save."""
    frames = [p.build_frame(p.CMD_START)]
    for cmd, data in ((p.CMD_SET_KEYS, bytes(table.raw)), (p.CMD_SET_FN_KEYS, DEFAULT_FN_TABLE)):
        for off in range(0, TABLE_LEN, CHUNK):
            frames.append(p.build_frame(cmd, CHUNK, off, data[off : off + CHUNK]))
    frames.append(p.build_frame(p.CMD_STOP))
    return frames
