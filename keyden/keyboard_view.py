"""A drawing of the Ronin that previews the current lighting."""

from __future__ import annotations

import colorsys
import json
import math
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from .effects import BRIGHTNESS_MAX  # noqa: E402

LAYOUT = json.loads((Path(__file__).with_name("layout.json")).read_text())["keys"]
UNITS_W = max(k["x"] + k["w"] for k in LAYOUT)
UNITS_H = max(k["y"] + k["h"] for k in LAYOUT)
SHORT = {"Back": "Backspace", "Tap": "Tab", "Space": "", "\\\\": "\\"}
ARROWS = {"Up": 0, "Right": 90, "Down": 180, "Left": 270}  # drawn as shapes: the basic text API has no symbol fallback


DIMMED = 0.3  # glow strength on pages where the lighting is only background (Button Settings, Macros)


def _rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


class KeyboardView(Gtk.DrawingArea):
    def __init__(self):
        # Height-for-width: the *preferred* height follows the width (keyboard proportions), but the
        # minimum stays small, so the window can always shrink again (e.g. after leaving full screen).
        super().__init__(hexpand=True, vexpand=False)
        self.color = (0, 180, 255)
        self.rainbow = False
        self.brightness = BRIGHTNESS_MAX
        self.lit = True
        self.selectable = False   # Button Settings: keys can be clicked
        self.selected = None      # layout key dict
        self.marked: set[int] = set()  # ids of remapped layout keys (names repeat: two Shifts, Ctrls, Alts)
        self.paint_mode = False   # Custom lighting: clicks paint keys, so no selection outline
        self.color_for = None     # Custom lighting: layout key -> (r, g, b), (0, 0, 0) = off
        self.dimmed = False       # lighting shown as a soft tint, so the red remap outlines stand out
        self.on_key_clicked = None
        self._rects = []
        self.set_draw_func(self._draw)
        click = Gtk.GestureClick()
        click.connect("pressed", self._on_press)
        self.add_controller(click)

    def _on_press(self, _gesture, _n, px, py):
        if not self.selectable:
            return
        for key, (x, y, w, h) in self._rects:
            if x <= px <= x + w and y <= py <= y + h:
                self.selected = key
                self.queue_draw()
                if self.on_key_clicked:
                    self.on_key_clicked(key)
                return

    PAD = 14
    MAX_UNIT = 72  # no giant keys on very wide windows

    MIN_HEIGHT = 140

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return 300, 900, -1, -1
        width = for_size if for_size > 0 else 900
        unit = min((width - 2 * self.PAD) / UNITS_W, self.MAX_UNIT)
        natural = int(UNITS_H * unit + 2 * self.PAD)
        return min(self.MIN_HEIGHT, natural), natural, -1, -1

    def set_marks(self, keys):
        self.marked = {id(k) for k in keys}
        self.queue_draw()

    def show_lighting(self, color, rainbow: bool, brightness: int, lit: bool):
        self.color, self.rainbow, self.brightness, self.lit = tuple(color), rainbow, brightness, lit
        self.queue_draw()

    def _glow(self, key):
        if self.color_for is not None:
            rgb = self.color_for(key)
            return None if not rgb or not any(rgb) else tuple(c / 255 for c in rgb)
        if self.rainbow:
            r, g, b = colorsys.hsv_to_rgb((key["x"] / UNITS_W) % 1.0, 1, 1)
            return r, g, b
        return tuple(c / 255 for c in self.color)

    def _draw(self, _area, cr, width, height):
        pad = self.PAD
        unit = min((width - 2 * pad) / UNITS_W, (height - 2 * pad) / UNITS_H, self.MAX_UNIT)
        ox = (width - UNITS_W * unit) / 2
        oy = pad  # top-aligned: no floating gap above the keyboard

        # case
        _rounded(cr, ox - 10, oy - 10, UNITS_W * unit + 20, UNITS_H * unit + 20, 12)
        cr.set_source_rgb(0.93, 0.93, 0.94)
        cr.fill_preserve()
        cr.set_source_rgba(0, 0, 0, 0.18)
        cr.set_line_width(1)
        cr.stroke()

        alpha = (self.brightness / BRIGHTNESS_MAX) if self.lit else 0
        gap = unit * 0.08
        cr.select_font_face("Sans")
        self._rects = []
        for k in LAYOUT:
            x, y = ox + k["x"] * unit + gap, oy + k["y"] * unit + gap
            w, h = k["w"] * unit - 2 * gap, k["h"] * unit - 2 * gap
            glow = self._glow(k) if alpha > 0 else None
            if glow:  # backlight glow around the cap
                r, g, b = glow
                _rounded(cr, x - 1.5, y - 1.5, w + 3, h + 3, 5)
                cr.set_source_rgba(r, g, b, (0.35 + 0.65 * alpha) * (DIMMED if self.dimmed else 1))
                cr.fill()
            self._rects.append((k, (x, y, w, h)))
            _rounded(cr, x + 1, y + 1, w - 2, h - 2, 4)
            cr.set_source_rgb(0.80, 0.80, 0.82)
            cr.fill()
            if self.selectable and not self.paint_mode and (k is self.selected or id(k) in self.marked):
                _rounded(cr, x - 2.5, y - 2.5, w + 5, h + 5, 6)
                cr.set_line_width(3 if k is self.selected else 2)
                cr.set_source_rgba(0.85, 0.2, 0.15, 1 if k is self.selected else 0.55)
                cr.stroke()
            _rounded(cr, x + 2.5, y + 2, w - 5, h - 6, 3)
            cr.set_source_rgb(0.97, 0.97, 0.98)
            cr.fill()
            cx, cy = x + w / 2, y + (h - 4) / 2
            if k["name"] in ARROWS:
                self._arrow(cr, cx, cy, unit * 0.13, ARROWS[k["name"]])
                continue
            if k["name"] == "Win":
                self._win_logo(cr, cx, cy, unit * 0.11)
                continue
            label = SHORT.get(k["name"], k["name"])
            if label:
                cr.set_source_rgb(0.35, 0.35, 0.38)
                cr.set_font_size(max(7, unit * 0.22))
                ext = cr.text_extents(label)
                cr.move_to(x + (w - ext.width) / 2 - ext.x_bearing, y + (h - 4) / 2 + ext.height / 2)
                cr.show_text(label)

    @staticmethod
    def _arrow(cr, cx, cy, size, degrees):
        cr.save()
        cr.translate(cx, cy)
        cr.rotate(math.radians(degrees))
        cr.move_to(0, -size)
        cr.line_to(size * 0.9, size * 0.6)
        cr.line_to(-size * 0.9, size * 0.6)
        cr.close_path()
        cr.set_source_rgb(0.35, 0.35, 0.38)
        cr.fill()
        cr.restore()

    @staticmethod
    def _win_logo(cr, cx, cy, size):
        g = size * 0.18
        cr.set_source_rgb(0.35, 0.35, 0.38)
        for dx in (-1, 1):
            for dy in (-1, 1):
                x0 = cx + (g / 2 if dx > 0 else -size - g / 2)
                y0 = cy + (g / 2 if dy > 0 else -size - g / 2)
                cr.rectangle(x0, y0, size, size)
        cr.fill()
