"""Wire protocol for the EvoFox Ronin TKL-3 2.4 GHz receiver (USB 320f:5088).

Everything here mirrors traffic recorded from the official Windows app
("EvoFox Ronin Wireless v1.0", 24-07-2025) talking to the receiver. Only
commands seen in those recordings are allowed; anything else is refused before
it reaches the device, because unknown commands on this channel include
destructive ones (factory reset, firmware update).

Frame layout (64 bytes, HID output report 4 on the vendor interface):

    [0]    report id (4)
    [1:3]  checksum, little endian: sum(frame[3:]) & 0xffff
    [3]    command
    [4]    payload length
    [5:7]  offset, little endian
    [7]    reserved (0)
    [8:]   payload (max 56 bytes)

The receiver answers every frame with an input report on the same report id
that echoes the header; read replies carry the data in the payload area.
"""

from __future__ import annotations

from dataclasses import dataclass, field

REPORT_ID = 4
FRAME_LEN = 64
HEADER_LEN = 8
MAX_PAYLOAD = FRAME_LEN - HEADER_LEN

CMD_START = 0x01
CMD_STOP = 0x02
CMD_GET_FUNC = 0x05
CMD_SET_FUNC = 0x06
CMD_GET_KEYS = 0x08        # current key table (0x07 returns the factory one); from the official web app
CMD_SET_KEYS = 0x09
CMD_GET_KEY_COLORS = 0x0A  # per-key colours of the Custom effect; from the official web app
CMD_SET_KEY_COLORS = 0x0B  # the official reset writes this block (all black)
CMD_SET_MACROS = 0x15
CMD_SET_FN_KEYS = 0x27
CMD_POLL = 0xAA

# Commands this tool sends: all seen in the official apps' traffic or code.
ALLOWED_COMMANDS = {CMD_START, CMD_STOP, CMD_GET_FUNC, CMD_SET_FUNC, CMD_GET_KEYS, CMD_SET_KEYS, CMD_GET_KEY_COLORS,
                    CMD_SET_KEY_COLORS, CMD_SET_FN_KEYS, CMD_SET_MACROS, CMD_POLL}

# The settings block is read and written in two chunks, as the Windows app does.
FUNC_CHUNKS = ((0, 0x18), (0x18, 0x0F))
FUNC_LEN = sum(n for _, n in FUNC_CHUNKS)  # 39 bytes


class ProtocolError(Exception):
    pass


def checksum(body: bytes) -> int:
    return sum(body) & 0xFFFF


def build_frame(cmd: int, length: int = 0, offset: int = 0, payload: bytes = b"") -> bytes:
    if cmd not in ALLOWED_COMMANDS:
        raise ProtocolError(f"command 0x{cmd:02x} is not on the allow-list")
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError("payload too long")
    body = bytearray(FRAME_LEN - 3)
    body[0] = cmd
    body[1] = length & 0xFF
    body[2] = offset & 0xFF
    body[3] = (offset >> 8) & 0xFF
    body[5 : 5 + len(payload)] = payload
    cs = checksum(body)
    return bytes([REPORT_ID, cs & 0xFF, cs >> 8]) + bytes(body)


def reply_matches(frame: bytes, reply: bytes) -> bool:
    """A reply echoes report id, command, length and offset of its request.

    The checksum is not compared: read replies carry data, so theirs differs.
    """
    return len(reply) >= HEADER_LEN and reply[0] == REPORT_ID and reply[3:7] == frame[3:7]


def reply_payload(reply: bytes, length: int) -> bytes:
    return bytes(reply[HEADER_LEN : HEADER_LEN + length])


# --- settings block --------------------------------------------------------

# Byte offsets inside the 39-byte settings block (names from EvoFox's own code).
OFF_MODE = 1
OFF_BRIGHTNESS = 2
OFF_SPEED = 3
OFF_DIRECTION = 4
OFF_MIX = 5
OFF_RGB = 6
OFF_WASD_SWAP = 19
OFF_NKRO = 20
OFF_WIN_LOCK = 21
OFF_REPORT_RATE = 22
REPORT_RATES = [1000, 500, 250, 125]  # Hz for byte values 0..3 (recorded: 1000 is the default, 0)
OFF_DIRECTION_2 = 28  # the official app sets this together with OFF_DIRECTION


@dataclass
class Settings:
    """The keyboard's settings block. Unknown bytes are kept untouched."""

    raw: bytearray = field(default_factory=lambda: bytearray(FUNC_LEN))

    @classmethod
    def from_bytes(cls, data: bytes) -> "Settings":
        if len(data) != FUNC_LEN:
            raise ProtocolError(f"settings block must be {FUNC_LEN} bytes, got {len(data)}")
        return cls(bytearray(data))

    def copy(self) -> "Settings":
        return Settings(bytearray(self.raw))

    @property
    def effect(self) -> int:
        return self.raw[OFF_MODE]

    @effect.setter
    def effect(self, v: int) -> None:
        self.raw[OFF_MODE] = v & 0xFF

    @property
    def brightness(self) -> int:
        return self.raw[OFF_BRIGHTNESS]

    @brightness.setter
    def brightness(self, v: int) -> None:
        self.raw[OFF_BRIGHTNESS] = v & 0xFF

    @property
    def speed(self) -> int:
        return self.raw[OFF_SPEED]

    @speed.setter
    def speed(self, v: int) -> None:
        self.raw[OFF_SPEED] = v & 0xFF

    @property
    def right_to_left(self) -> bool:
        """Effect direction. Recorded values: right-to-left 0xff (+1 at byte 28), left-to-right 0 (+0)."""
        return self.raw[OFF_DIRECTION] != 0

    @right_to_left.setter
    def right_to_left(self, on: bool) -> None:
        self.raw[OFF_DIRECTION] = 0xFF if on else 0
        self.raw[OFF_DIRECTION_2] = 1 if on else 0

    @property
    def rainbow(self) -> bool:
        """Multi-colour mode (the official app's rainbow swatch; on in the factory defaults)."""
        return self.raw[OFF_MIX] == 1

    @rainbow.setter
    def rainbow(self, on: bool) -> None:
        self.raw[OFF_MIX] = 1 if on else 0

    @property
    def color(self) -> tuple[int, int, int]:
        r, g, b = self.raw[OFF_RGB : OFF_RGB + 3]
        return r, g, b

    @color.setter
    def color(self, rgb: tuple[int, int, int]) -> None:
        self.raw[OFF_RGB : OFF_RGB + 3] = bytes(c & 0xFF for c in rgb)

    @property
    def wasd_swap(self) -> bool:
        """Exchange WASD and the arrow keys."""
        return self.raw[OFF_WASD_SWAP] == 1

    @wasd_swap.setter
    def wasd_swap(self, on: bool) -> None:
        self.raw[OFF_WASD_SWAP] = 1 if on else 0

    @property
    def nkro(self) -> bool:
        """N-key rollover (recorded: 1 on, the default; 0 off)."""
        return self.raw[OFF_NKRO] == 1

    @nkro.setter
    def nkro(self, on: bool) -> None:
        self.raw[OFF_NKRO] = 1 if on else 0

    @property
    def report_rate(self) -> int:
        v = self.raw[OFF_REPORT_RATE]
        return REPORT_RATES[v] if v < len(REPORT_RATES) else REPORT_RATES[0]

    @report_rate.setter
    def report_rate(self, hz: int) -> None:
        self.raw[OFF_REPORT_RATE] = REPORT_RATES.index(hz)

    @property
    def win_lock(self) -> bool:
        return self.raw[OFF_WIN_LOCK] == 1

    @win_lock.setter
    def win_lock(self, on: bool) -> None:
        self.raw[OFF_WIN_LOCK] = 1 if on else 0


def read_settings_frames() -> list[tuple[bytes, int]]:
    """Frames that read the settings block, with the payload length each returns."""
    return [(build_frame(CMD_GET_FUNC, n, off), n) for off, n in FUNC_CHUNKS]


def write_settings_frames(settings: Settings) -> list[bytes]:
    """start, settings chunks, stop: the sequence the Windows app sends on save."""
    frames = [build_frame(CMD_START)]
    for off, n in FUNC_CHUNKS:
        frames.append(build_frame(CMD_SET_FUNC, n, off, bytes(settings.raw[off : off + n])))
    frames.append(build_frame(CMD_STOP))
    return frames


# --- factory defaults --------------------------------------------------------

REPLAY_COMMANDS = {0x01, 0x02, 0x03, 0x06, 0x09, 0x0B, 0x27}


def factory_reset_frames() -> list[bytes]:
    """The official app's restore-defaults traffic, verbatim and checksum-verified."""
    from .reset_sequence import FRAMES

    out = []
    for h in FRAMES:
        f = bytes.fromhex(h).ljust(FRAME_LEN, b"\0")
        if f[0] != REPORT_ID or f[3] not in REPLAY_COMMANDS or (f[1] | f[2] << 8) != checksum(f[3:]):
            raise ProtocolError(f"recorded frame failed validation: {h[:16]}")
        out.append(f)
    return out
