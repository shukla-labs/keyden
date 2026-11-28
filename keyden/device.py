"""Finding the Ronin and talking to it.

* USB receiver (2.4 GHz dongle, 320f:5088): settings, through the vendor hidraw
  node whose report descriptor declares usage page 0xFF1C / usage 0x92.
* Bluetooth: battery only, read from UPower (BlueZ exports the keyboard's
  standard GATT Battery Service there). The Bluetooth link has no settings
  channel the official app uses, so settings are not offered over it.
"""

from __future__ import annotations

import fcntl
import os
import select
import time
from dataclasses import dataclass
from pathlib import Path

from . import protocol as p

VENDOR_ID = 0x320F
RECEIVER_PRODUCT_ID = 0x5088
# The receiver reports only a generic chip name ("Telink Wireless Gaming Keyboard") and no model in
# its base info, so the model is known from the USB ID. Over Bluetooth the keyboard gives its own name.
RECEIVER_MODEL = "EvoFox Ronin TKL-3"
VENDOR_COLLECTION = bytes.fromhex("061cff0992")  # Usage Page 0xFF1C, Usage 0x92
REPLY_TIMEOUT = 1.0
LOCK_TIMEOUT = 5.0  # the window and the top-bar menu are separate processes sharing the receiver


class DeviceError(Exception):
    pass


class PermissionDenied(DeviceError):
    """The receiver is plugged in, but the udev rule that lets the user open it isn't installed."""


# Same rule as 70-keyden.rules (a test keeps them in sync), so the fix can be shown as one command.
RULE_FILE = "/etc/udev/rules.d/70-keyden.rules"
RULE = ('ACTION=="add|change", SUBSYSTEM=="hidraw", ENV{ID_USB_VENDOR_ID}=="320f", ENV{ID_USB_MODEL_ID}=="5088", '
        'ENV{ID_USB_INTERFACE_NUM}=="01", TAG+="uaccess"')


def permission_fix_command() -> str:
    return (f"echo '{RULE}' | sudo tee {RULE_FILE} > /dev/null && "
            "sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw")


def find_receiver_hidraw(sys_root: Path = Path("/sys/class/hidraw")) -> Path | None:
    """Return /dev/hidrawN for the receiver's vendor interface, or None."""
    for node in sorted(sys_root.glob("hidraw*")):
        dev = node / "device"
        try:
            uevent = (dev / "uevent").read_text()
            descriptor = (dev / "report_descriptor").read_bytes()
        except OSError:
            continue
        hid_id = next((l.split("=", 1)[1] for l in uevent.splitlines() if l.startswith("HID_ID=")), "")
        parts = hid_id.split(":")
        if len(parts) != 3:
            continue
        bus, vid, pid = (int(x, 16) for x in parts)
        if bus == 0x03 and vid == VENDOR_ID and pid == RECEIVER_PRODUCT_ID and VENDOR_COLLECTION in descriptor:
            return Path("/dev") / node.name
    return None


class Receiver:
    """One open connection to the receiver's vendor channel."""

    def __init__(self, path: Path):
        self.path = path
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        except PermissionError as e:
            raise PermissionDenied(
                "Found the keyboard's receiver, but this app isn't allowed to use it yet."
            ) from e
        except OSError as e:  # unplugged between finding it and opening it
            raise DeviceError("The USB receiver went away. Plug it back in.") from e
        # One talker at a time: interleaved frames from two processes would corrupt a start/write/stop sequence.
        deadline = time.monotonic() + LOCK_TIMEOUT
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    os.close(self.fd)
                    self.fd = None
                    raise DeviceError("The keyboard is busy with another Keyden window or menu.") from None
                time.sleep(0.05)

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def __enter__(self) -> "Receiver":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _drain(self) -> None:
        while select.select([self.fd], [], [], 0)[0]:
            try:
                os.read(self.fd, 64)
            except BlockingIOError:
                break

    def transact(self, frame: bytes) -> bytes:
        """Send one frame and wait for its echo. Other reports (keys) are discarded unread."""
        try:
            self._drain()
            os.write(self.fd, frame)
            deadline = time.monotonic() + REPLY_TIMEOUT
            while (left := deadline - time.monotonic()) > 0:
                if not select.select([self.fd], [], [], left)[0]:
                    break
                reply = os.read(self.fd, 64)
                if p.reply_matches(frame, reply):
                    return reply
        except OSError as e:  # receiver unplugged mid-way
            raise DeviceError("Lost the connection to the USB receiver.") from e
        raise DeviceError("The keyboard didn't answer. It may be asleep: press any key on it.")

    def read_settings(self) -> p.Settings:
        data = b""
        for frame, n in p.read_settings_frames():
            data += p.reply_payload(self.transact(frame), n)
        return p.Settings.from_bytes(data)

    def write_settings(self, settings: p.Settings) -> None:
        for frame in p.write_settings_frames(settings):
            self.transact(frame)

    def _read_block(self, frames) -> bytes:
        return b"".join(p.reply_payload(self.transact(f), n) for f, n in frames)

    def read_keys(self):
        from . import keymap
        return keymap.KeyTable(self._read_block(keymap.read_frames()))

    def read_key_colors(self):
        from . import colors
        return colors.KeyColors(self._read_block(colors.read_frames()))

    def write_key_colors(self, key_colors) -> None:
        from . import colors
        for frame in colors.write_frames(key_colors):
            self.transact(frame)

    def write_keys(self, table, macro_list=None) -> None:
        """Key table, preceded by the macro block when keys play macros (as the official app does)."""
        from . import keymap, macros

        if table.macro_slots() and macro_list:
            for frame in macros.write_frames(macro_list):
                self.transact(frame)
        for frame in keymap.write_frames(table):
            self.transact(frame)

    def factory_reset(self) -> None:
        for frame in p.factory_reset_frames():
            self.transact(frame)


# --- Bluetooth battery via UPower --------------------------------------------

@dataclass
class BluetoothBattery:
    percentage: int
    model: str


def bluetooth_battery() -> BluetoothBattery | None:
    """Battery of the Ronin when it is connected over Bluetooth, else None."""
    from gi.repository import Gio, GLib

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        reply = bus.call_sync(
            "org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower",
            "EnumerateDevices", None, GLib.VariantType("(ao)"), Gio.DBusCallFlags.NONE, 2000, None,
        )
        for path in reply.unpack()[0]:
            props = bus.call_sync(
                "org.freedesktop.UPower", path, "org.freedesktop.DBus.Properties", "GetAll",
                GLib.Variant("(s)", ("org.freedesktop.UPower.Device",)),
                GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 2000, None,
            ).unpack()[0]
            model = props.get("Model", "")
            native = props.get("NativePath", "")
            if "ronin" in model.lower() and native.startswith("/org/bluez/"):
                return BluetoothBattery(round(props.get("Percentage", 0)), model)
    except GLib.Error:
        return None
    return None
