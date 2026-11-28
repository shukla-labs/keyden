"""Profiles: named settings stored on this computer, shared by the window and the top-bar menu."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from . import keymap, macros as mac, protocol as p

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "keyden"
PROFILES_FILE = CONFIG_DIR / "profiles.json"
EFFECT_OFF = 20


class Profiles:
    def __init__(self):
        self.items: dict[str, str] = {}  # name -> settings block (hex)
        self.keys: dict[str, str] = {}   # name -> key table (hex); missing = factory layout
        self.colors: dict[str, str] = {}  # name -> per-key colours (hex); missing = not set yet
        self.active = "Profile 1"
        self.lights_on_effect = 1  # effect to restore when turning the lights back on
        self.macros: list[mac.Macro] = []  # shared by all profiles, like the official app
        self.reload()

    def reload(self) -> None:
        try:
            data = json.loads(PROFILES_FILE.read_text())
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        # Hand-edited or damaged entries are skipped rather than crashing the app or reaching the keyboard.
        self.items = {str(n): h for n, h in dict(data.get("profiles", {})).items() if _hex_len(h) == p.FUNC_LEN}
        self.keys = {str(n): h for n, h in dict(data.get("keys", {})).items() if _hex_len(h) == keymap.TABLE_LEN}
        self.colors = {str(n): h for n, h in dict(data.get("colors", {})).items() if _hex_len(h) == keymap.TABLE_LEN}
        self.active = str(data.get("active", self.active))
        try:
            self.lights_on_effect = int(data.get("lights_on_effect", self.lights_on_effect))
        except (TypeError, ValueError):
            pass
        self.macros = []
        for m in data.get("macros", [])[: mac.MAX_MACROS]:
            try:
                self.macros.append(mac.Macro.from_json(m))
            except (KeyError, TypeError, ValueError):
                continue

    def save(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        text = json.dumps(
            {"active": self.active, "lights_on_effect": self.lights_on_effect, "profiles": self.items,
             "keys": self.keys, "colors": self.colors, "macros": [m.to_json() for m in self.macros]}, indent=1)
        # Private (macros are recorded keystrokes) and atomic, with a unique temp name per writer.
        fd, tmp = tempfile.mkstemp(dir=CONFIG_DIR, prefix=".profiles-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(text)
            os.replace(tmp, PROFILES_FILE)
        except BaseException:
            os.unlink(tmp)
            raise

    def names(self) -> list[str]:
        return sorted(self.items, key=lambda n: (len(n), n)) or [self.active]

    def get(self, name: str) -> p.Settings | None:
        h = self.items.get(name)
        return p.Settings.from_bytes(bytes.fromhex(h)) if h else None

    def put(self, name: str, s: p.Settings) -> None:
        self.items[name] = bytes(s.raw).hex()
        self.save()

    def get_keys(self, name: str) -> keymap.KeyTable:
        h = self.keys.get(name)
        return keymap.KeyTable(bytes.fromhex(h)) if h else keymap.KeyTable()

    def put_keys(self, name: str, table: keymap.KeyTable) -> None:
        self.keys[name] = bytes(table.raw).hex()
        self.save()

    def get_colors(self, name: str):
        from .colors import KeyColors
        h = self.colors.get(name)
        return KeyColors(bytes.fromhex(h)) if h else None

    def put_colors(self, name: str, key_colors) -> None:
        self.colors[name] = bytes(key_colors.raw).hex()
        self.save()

    def macro_deleted(self, index: int) -> None:
        """Every profile's keys that play the deleted macro go back to default; later macros move down one."""
        for name in list(self.keys):
            t = self.get_keys(name)
            t.macro_deleted(index)
            self.keys[name] = bytes(t.raw).hex()

    def delete(self, name: str) -> None:
        self.items.pop(name, None)
        self.keys.pop(name, None)
        self.colors.pop(name, None)
        self.save()

    def new_name(self) -> str:
        n = 1
        while f"Profile {n}" in self.items:
            n += 1
        return f"Profile {n}"


def _hex_len(h) -> int:
    try:
        return len(bytes.fromhex(h))
    except (TypeError, ValueError):
        return -1


def lights_off(settings: p.Settings, profiles: Profiles) -> p.Settings:
    s = settings.copy()
    if s.effect != EFFECT_OFF:
        profiles.lights_on_effect = s.effect
        profiles.save()
    s.effect = EFFECT_OFF
    return s


def lights_on(settings: p.Settings, profiles: Profiles) -> p.Settings:
    s = settings.copy()
    if s.effect == EFFECT_OFF:
        s.effect = profiles.lights_on_effect if profiles.lights_on_effect != EFFECT_OFF else 1
    return s
