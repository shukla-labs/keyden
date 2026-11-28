"""Macros: the keyboard's macro block (cmd 0x15), decoded from the official Windows app on 2026-11-28.

Block layout (little endian):

    aa 55                magic
    LL LL                total length of the block
    NN NN                number of macros
    10 bytes             unused (the official app leaves stale memory here; the keyboard ignores it)
    OO OO * NN           offset of each macro record from the start of the block
    then per macro:      SS SS (step count), 2 unused bytes, SS steps of 4 bytes:
                         DD DD (delay in ms), TT (type | 0x80 when pressed), CC (code)

Step types: 9 = modifier (CC is a modifier bitmask, 01 Ctrl, 02 Shift, 04 Alt, 08 Win),
10 = keyboard key (CC is a HID usage). A key-table entry `70 NN 00` plays macro NN.
The official app writes the block between start/stop frames before every key-table save.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import protocol as p

MAGIC = b"\xaa\x55"
STEP_MODIFIER, STEP_KEY = 9, 10
CHUNK = 0x18
# The keyboard's macro capacity isn't known; stay well inside what the official app was seen writing.
MAX_MACROS = 8
MAX_BLOCK = 0x200

MODIFIER_BITS = {0xE0: 0x01, 0xE1: 0x02, 0xE2: 0x04, 0xE3: 0x08, 0xE4: 0x10, 0xE5: 0x20, 0xE6: 0x40, 0xE7: 0x80}


@dataclass
class Step:
    down: bool
    hid: int          # HID usage of the key (modifiers as E0..E7)
    delay: int = 10   # ms

    def encode(self) -> bytes:
        if self.hid in MODIFIER_BITS:
            kind, code = STEP_MODIFIER, MODIFIER_BITS[self.hid]
        else:
            kind, code = STEP_KEY, self.hid
        return self.delay.to_bytes(2, "little") + bytes([kind | (0x80 if self.down else 0), code])

    @classmethod
    def decode(cls, raw: bytes) -> "Step":
        delay = int.from_bytes(raw[0:2], "little")
        kind, code = raw[2] & 0x7F, raw[3]
        hid = next((h for h, bit in MODIFIER_BITS.items() if bit == code), code) if kind == STEP_MODIFIER else code
        return cls(bool(raw[2] & 0x80), hid, delay)


@dataclass
class Macro:
    name: str
    steps: list[Step] = field(default_factory=list)

    def to_json(self) -> dict:
        return {"name": self.name, "steps": [[s.down, s.hid, s.delay] for s in self.steps]}

    @classmethod
    def from_json(cls, d: dict) -> "Macro":
        steps = [Step(bool(a), int(b), int(c)) for a, b, c in d.get("steps", [])]
        if not all(0 <= s.hid <= 0xFF and 0 <= s.delay <= 0xFFFF for s in steps):
            raise ValueError("macro step out of range")
        return cls(str(d["name"]), steps)


def build_block(macros: list[Macro]) -> bytes:
    if not macros:
        raise p.ProtocolError("no macros to write")
    if len(macros) > MAX_MACROS:
        raise p.ProtocolError(f"at most {MAX_MACROS} macros")
    header_len = 6 + 10 + 2 * len(macros)
    records, offsets, pos = b"", [], header_len
    for m in macros:
        if not m.steps:
            raise p.ProtocolError(f"macro “{m.name}” has no steps; record it or delete it first")
        rec = len(m.steps).to_bytes(2, "little") + b"\0\0" + b"".join(s.encode() for s in m.steps)
        offsets.append(pos)
        records += rec
        pos += len(rec)
    total = pos
    if total > MAX_BLOCK:
        raise p.ProtocolError("macros are too long for the keyboard; remove some steps")
    return (MAGIC + total.to_bytes(2, "little") + len(macros).to_bytes(2, "little") + bytes(10)
            + b"".join(o.to_bytes(2, "little") for o in offsets) + records)


def parse_block(block: bytes) -> list[list[Step]]:
    """Steps of each macro in a block (used by the tests against recorded traffic)."""
    if block[:2] != MAGIC:
        raise p.ProtocolError("not a macro block")
    count = int.from_bytes(block[4:6], "little")
    out = []
    for i in range(count):
        off = int.from_bytes(block[16 + 2 * i : 18 + 2 * i], "little")
        n = int.from_bytes(block[off : off + 2], "little")
        out.append([Step.decode(block[off + 4 + 4 * j : off + 8 + 4 * j]) for j in range(n)])
    return out


def write_frames(macros: list[Macro]) -> list[bytes]:
    block = build_block(macros)
    frames = [p.build_frame(p.CMD_START)]
    for off in range(0, len(block), CHUNK):
        chunk = block[off : off + CHUNK]
        frames.append(p.build_frame(p.CMD_SET_MACROS, len(chunk), off, chunk))
    frames.append(p.build_frame(p.CMD_STOP))
    return frames
