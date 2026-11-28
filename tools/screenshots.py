"""Render the README screenshots from the real app, with demo data and no keyboard attached.

    dbus-run-session -- xvfb-run -a -s "-screen 0 1600x1000x24" python3 tools/screenshots.py

Writes docs/screenshots/<page>-<light|dark>.png. Uses a throwaway config folder, so your own
profiles never appear in the pictures, and sends nothing to a keyboard.
"""
import colorsys
import os
import sys
import tempfile
from pathlib import Path

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
sys.path.insert(0, str(ROOT))

from keyden import device  # noqa: E402

device.find_receiver_hidraw = lambda *a, **k: None
device.bluetooth_battery = lambda: None

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Graphene, Gtk  # noqa: E402

from keyden import app as kapp  # noqa: E402
from keyden import colors as kc  # noqa: E402
from keyden import keymap  # noqa: E402
from keyden import macros as mac  # noqa: E402
from keyden import protocol as p  # noqa: E402
from keyden.keyboard_view import LAYOUT, UNITS_W  # noqa: E402

kapp.ensure_tray = lambda: None
kapp.Window.schedule_apply = lambda self: None
kapp.Window._apply_colors = lambda self: False
kapp.Window.refresh = lambda self, force_read=False: None  # the demo state is set once; no keyboard checks may replace it
SCALE = 2  # render at 2x so the pictures stay sharp on high-DPI screens


def key(name):
    return next(k for k in LAYOUT if k["name"] == name)


def warm_gradient():
    """Amber on the left fading to a soft butter yellow on the right."""
    cols = kc.KeyColors()
    for k in LAYOUT:
        slot = keymap.slot_for_key(k)
        if slot is None:
            continue
        t = (k["x"] + k["w"] / 2) / UNITS_W
        hue = (38 + 14 * t) / 360          # amber 38° to yellow 52°
        sat = 0.95 - 0.35 * t
        r, g, b = colorsys.hsv_to_rgb(hue, sat, 1.0)
        cols.set(slot, (round(r * 255), round(g * 255), round(b * 255)))
    return cols


def demo_data(win):
    s = p.Settings()
    s.effect = kapp.EFFECT_CUSTOM
    s.brightness = 4
    s.color = (255, 196, 40)
    for name in ("Profile 1", "Gaming", "Work"):
        win.profiles.put(name, s)
    win.profiles.macros[:] = [
        mac.Macro("Copy line", [mac.Step(True, 0x4A), mac.Step(False, 0x4A, 20),       # Home
                                mac.Step(True, 0xE1), mac.Step(True, 0x4D),             # Shift+End
                                mac.Step(False, 0x4D), mac.Step(False, 0xE1),
                                mac.Step(True, 0xE0), mac.Step(True, 0x06),             # Ctrl+C
                                mac.Step(False, 0x06), mac.Step(False, 0xE0)]),
        mac.Macro("Sign-off", [mac.Step(True, 0x17), mac.Step(False, 0x17), mac.Step(True, 0x0B),
                               mac.Step(False, 0x0B), mac.Step(True, 0x0B), mac.Step(False, 0x0B)]),
    ]
    win.profiles.save()
    win._refresh_profile_list()
    win._refresh_macro_list()
    win._refresh_macro_choices()

    keys = keymap.KeyTable()
    keys.set(keymap.slot_for_key(key("Caps")), keymap.Action.key(0xE0))   # Caps Lock -> Ctrl
    keys.set(keymap.slot_for_key(key("F12")), keymap.Action.macro(0))     # F12 -> macro "Copy line"
    keys.set(keymap.slot_for_key(key("F9")), keymap.Action.media(0xCD))   # F9 -> Play/Pause
    win._on_probe((Path("/dev/null"), s, None, keys, warm_gradient()), None)


def render(win, path):
    w, h = win.get_width(), win.get_height()
    snap = Gtk.Snapshot()
    snap.scale(SCALE, SCALE)
    ok, bg = win.get_style_context().lookup_color("window_bg_color")  # the window paints this, not its content
    snap.append_color(bg, Graphene.Rect().init(0, 0, w, h))
    Gtk.WidgetPaintable.new(win.get_content()).snapshot(snap, w, h)
    node = snap.to_node()
    tex = win.get_renderer().render_texture(node, Graphene.Rect().init(0, 0, w * SCALE, h * SCALE))
    tex.save_to_png(str(path))
    print("wrote", path.relative_to(ROOT))


def go_to(win, page):
    row = next(r for r in iter_rows(win.nav) if r.page == page)
    win.nav.select_row(row)
    if page == "buttons":
        win.on_key_clicked(key("Caps"))
    if page == "macros":
        win.macro_list.select_row(win.macro_list.get_row_at_index(0))


def iter_rows(listbox):
    i = 0
    while (row := listbox.get_row_at_index(i)) is not None:
        yield row
        i += 1


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    application = kapp.App()
    style = Adw.StyleManager.get_default()
    shots = [(page, scheme) for scheme in ("light", "dark") for page in ("lighting", "buttons", "macros")]

    def step(win, i):
        if i == 0:
            demo_data(win)
        if i > 0:
            page, scheme = shots[i - 1]
            render(win, OUT / f"{page}-{scheme}.png")
        if i == len(shots):
            application.quit()
            return False
        page, scheme = shots[i]
        style.set_color_scheme(Adw.ColorScheme.FORCE_DARK if scheme == "dark" else Adw.ColorScheme.FORCE_LIGHT)
        go_to(win, page)
        GLib.timeout_add(700, step, win, i + 1)  # let the crossfade and redraw finish
        return False

    application.connect_after("activate", lambda a: GLib.timeout_add(800, step, a.props.active_window, 0))
    application.run([])


if __name__ == "__main__":
    main()
