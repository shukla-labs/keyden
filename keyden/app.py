"""GTK4 / libadwaita settings app for the EvoFox Ronin TKL-3, laid out like the official Windows app:
profiles and sections in a sidebar, a keyboard preview on top, the section's controls below."""

from __future__ import annotations

import queue
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import colors as kc, device, keymap, macros as mac, protocol as p  # noqa: E402
from .evdev_hid import hid_for_keycode  # noqa: E402
from .effects import BRIGHTNESS_MAX, DIRECTIONS, EFFECTS, SPEED_MAX, SWATCHES, effect_by_value  # noqa: E402
from .keyboard_view import KeyboardView  # noqa: E402
from .profiles import EFFECT_OFF, Profiles  # noqa: E402

APP_ID = "io.github.shukla_labs.Keyden"
POLL_SECONDS = 5
APPLY_DELAY_MS = 250
EFFECT_CUSTOM = 19  # per-key colours

CSS = """
.swatch { min-width: 30px; min-height: 30px; padding: 0; border-radius: 7px; }
.swatch.selected { outline: 2px solid @accent_color; outline-offset: 2px; }
.keyden-sidebar { background: alpha(@window_fg_color, 0.04); border-right: 1px solid alpha(@window_fg_color, 0.08); }
.panel { background: @card_bg_color; border-radius: 12px; padding: 18px; }
.rgb-label { font-family: monospace; }
"""


class Worker:
    """Runs device I/O off the UI thread, one job at a time, in order."""

    def __init__(self):
        self.jobs: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            fn, done = self.jobs.get()
            try:
                result, error = fn(), None
            except Exception as e:  # reported to the UI
                result, error = None, e
            if done:
                GLib.idle_add(done, result, error)

    def submit(self, fn, done=None):
        self.jobs.put((fn, done))

    def flush(self, timeout: float) -> None:
        """Wait until every job submitted so far has run (used before quitting)."""
        finished = threading.Event()
        self.jobs.put((finished.set, None))
        finished.wait(timeout)


def labelled(text, widget):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    lbl = Gtk.Label(label=text, xalign=0)
    lbl.add_css_class("heading")
    box.append(lbl)
    box.append(widget)
    return box


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Keyden", default_width=1060, default_height=700)
        self.worker = Worker()
        self.profiles = Profiles()
        self.settings: p.Settings | None = None
        self.receiver_path = None
        self.rainbow = False
        self.keys = self.profiles.get_keys(self.profiles.active)
        self.selected_slot = None
        self._editor_source = None  # keys and macro names the key editor was filled from
        self._editor_key = None     # the key the Buttons editor shows (painting colours doesn't change it)
        self._seen_mtime = 0
        self._loading = False
        self._apply_source = 0
        self._colors_source = 0
        self.key_colors: kc.KeyColors | None = None  # read from the keyboard on connect
        self.page = "lighting"

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        self.title = Adw.WindowTitle(title="Keyden", subtitle="Looking for the keyboard…")
        header = Adw.HeaderBar(title_widget=self.title)
        self.batt_label = Gtk.Label()
        self.batt_label.add_css_class("dim-label")
        header.pack_end(self.batt_label)
        view.add_top_bar(header)
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        body = Gtk.Box()
        view.set_content(body)
        body.append(self._build_sidebar())

        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", lambda *_: self._show_permission_help())
        main.append(self.banner)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        content.set_margin_top(16)
        content.set_margin_bottom(24)
        content.set_margin_start(24)
        content.set_margin_end(24)
        self.keyboard = KeyboardView()
        content.append(self.keyboard)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=False,
                               valign=Gtk.Align.START)
        self.stack.add_named(self._build_lighting_page(), "lighting")
        self.stack.add_named(self._build_buttons_page(), "buttons")
        self.stack.add_named(self._build_macro_page(), "macros")
        self.stack.add_named(self._build_other_page(), "other")
        content.append(self.stack)
        # Scroll instead of squeezing: the keyboard keeps its size on every page, with or without the banner.
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroller.set_child(content)  # no width cap: cards use the full width beside the sidebar
        main.append(scroller)
        body.append(main)
        self.nav.select_row(self.nav.get_row_at_index(0))

        self._refresh_profile_list()
        self._set_settings_sensitive(False)
        self._seen_mtime = self._profiles_mtime()
        self.connect("notify::is-active", self._on_focus)
        self.connect("close-request", self._on_close)
        self.refresh()
        GLib.timeout_add_seconds(POLL_SECONDS, self._tick)

    # --- layout ------------------------------------------------------------

    def _build_sidebar(self):
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, width_request=250, hexpand=False)
        side.set_hexpand_set(True)  # stop the profile dropdown's hexpand from widening the sidebar
        side.add_css_class("keyden-sidebar")
        for m in ("top", "bottom", "start", "end"):
            getattr(side, f"set_margin_{m}")(0)

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, vexpand=True)
        inner.set_margin_top(14)
        inner.set_margin_bottom(14)
        inner.set_margin_start(12)
        inner.set_margin_end(12)
        side.append(inner)

        prof_box = Gtk.Box(spacing=6)
        self.profile_model = Gtk.StringList()
        self.profile_dd = Gtk.DropDown(model=self.profile_model, hexpand=True)
        self.profile_dd.connect("notify::selected", self.on_profile_selected)
        add_btn = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New profile from current settings")
        add_btn.connect("clicked", self.on_add_profile)
        del_btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete this profile")
        del_btn.connect("clicked", self.on_delete_profile)
        self.profile_del_btn = del_btn
        prof_box.append(self.profile_dd)
        prof_box.append(add_btn)
        prof_box.append(del_btn)
        self.profile_box = prof_box
        inner.append(labelled("Profile", prof_box))

        self.nav = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.nav.add_css_class("navigation-sidebar")
        for page, icon, text in (("lighting", "display-brightness-symbolic", "Light Setting"),
                                 ("buttons", "input-keyboard-symbolic", "Button Settings"),
                                 ("macros", "media-record-symbolic", "Macro Management"),
                                 ("other", "preferences-system-symbolic", "Other Settings")):
            row = Gtk.ListBoxRow()
            row.page = page
            b = Gtk.Box(spacing=10)
            b.append(Gtk.Image(icon_name=icon))
            b.append(Gtk.Label(label=text, xalign=0))
            row.set_child(b)
            self.nav.append(row)
        self.nav.connect("row-selected", self._on_nav)
        inner.append(self.nav)

        inner.append(Gtk.Box(vexpand=True))
        self.reset_btn = Gtk.Button(label="Reset to factory settings")
        self.reset_btn.add_css_class("destructive-action")
        self.reset_btn.connect("clicked", self.on_reset)
        inner.append(self.reset_btn)
        return side

    def _build_lighting_page(self):
        panel = Gtk.Box(spacing=36, homogeneous=True)  # equal columns: switching effect never resizes the controls
        panel.add_css_class("panel")

        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, hexpand=True)
        self.effect_dd = Gtk.DropDown(model=Gtk.StringList.new([e.name for e in EFFECTS]))
        self.effect_dd.connect("notify::selected", self.on_effect_changed)
        left.append(labelled("Effect", self.effect_dd))
        self.bright = self._scale(BRIGHTNESS_MAX)
        self.bright_box = labelled("Brightness", self.bright)
        left.append(self.bright_box)
        self.speed = self._scale(SPEED_MAX)
        self.speed_box = labelled("Speed", self.speed)
        left.append(self.speed_box)
        panel.append(left)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, hexpand=True)
        grid = Gtk.Grid(column_spacing=8, row_spacing=8)
        self.swatch_buttons = []
        # Last cell: Rainbow normally, "Off" in Custom mode (painting keys dark); only one is shown.
        for i, rgb in enumerate(SWATCHES + [None, kc.OFF]):
            off = rgb == kc.OFF
            tip = "Rainbow" if rgb is None else "Off: paint keys dark" if off else "#%02x%02x%02x" % rgb
            b = Gtk.Button(tooltip_text=tip, visible=not off)
            b.add_css_class("swatch")
            prov = Gtk.CssProvider()
            bg = ("linear-gradient(135deg, red, orange, yellow, lime, cyan, blue, magenta)" if rgb is None
                  else "linear-gradient(135deg, #2a2a2a 44%, #d33 44%, #d33 56%, #2a2a2a 56%)" if off
                  else "rgb(%d,%d,%d)" % rgb)
            prov.load_from_string(".swatch { background: %s; }" % bg)
            b.get_style_context().add_provider(prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            b.connect("clicked", self.on_swatch, rgb)
            cell = min(i, len(SWATCHES))
            grid.attach(b, cell % 7, cell // 7, 1, 1)
            self.swatch_buttons.append((rgb, b))
        pick = Gtk.Box(spacing=10)
        # A plain button + dialog (not Gtk.ColorDialogButton): that only reports a *change*, so picking the
        # colour it already showed did nothing, e.g. when trying to leave rainbow mode.
        self.picked_rgb = (0, 180, 255)
        self.color_swatch = Gtk.DrawingArea(content_width=28, content_height=20)
        self.color_swatch.set_draw_func(self._draw_picked)
        self.color_btn = Gtk.Button(child=self.color_swatch, tooltip_text="Pick any solid colour")
        self.color_btn.connect("clicked", self.on_pick_color)
        self.rgb_label = Gtk.Label(xalign=0)
        self.rgb_label.add_css_class("rgb-label")
        pick.append(self.color_btn)
        pick.append(self.rgb_label)
        color_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        color_col.append(grid)
        color_col.append(pick)
        self.color_box = labelled("Colour", color_col)
        right.append(self.color_box)

        paint = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.paint_hint = Gtk.Label(xalign=0, wrap=True)
        self.paint_hint.add_css_class("dim-label")
        paint.append(self.paint_hint)
        paint_row = Gtk.Box(spacing=8)
        fill = Gtk.Button(label="Fill all", tooltip_text="Paint every key with the colour above")
        fill.connect("clicked", lambda *_: self._paint_all(self._picker_rgb()))
        clear = Gtk.Button(label="Turn all off")
        clear.connect("clicked", lambda *_: self._paint_all(kc.OFF))
        for b in (fill, clear):
            paint_row.append(b)
        paint.append(paint_row)
        self.paint_box = labelled("Custom colours", paint)
        right.append(self.paint_box)

        dir_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.dir_rtl = Gtk.CheckButton(label=DIRECTIONS[0])
        self.dir_ltr = Gtk.CheckButton(label=DIRECTIONS[1], group=self.dir_rtl)
        self.dir_rtl.connect("toggled", self.on_value_changed)
        dir_col.append(self.dir_rtl)
        dir_col.append(self.dir_ltr)
        self.dir_box = labelled("Direction", dir_col)
        right.append(self.dir_box)
        panel.append(right)
        self.lighting_panel = panel
        return panel

    def _on_nav(self, _list, row):
        if not row:
            return
        if row.page != "macros" and self.rec_btn.get_active():
            self.rec_btn.set_active(False)
        self.stack.set_visible_child_name(row.page)
        self.page = row.page
        if row.page == "buttons":
            self.keyboard.selected = self._editor_key  # painting colours may have moved the picture's selection
        self._update_keyboard_mode()
        self._update_marks()
        self.keyboard.queue_draw()

    def _build_buttons_page(self):
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        panel.add_css_class("panel")
        self.key_title = Gtk.Label(label="Click a key on the keyboard above to change what it does.", xalign=0)
        self.key_title.add_css_class("title-4")
        panel.append(self.key_title)

        self.key_editor = Gtk.Box(spacing=24)
        kinds = ["Default function", "Keyboard key", "Media key", "Mouse button", "Office key", "System function",
                 "Fire key (rapid fire)", "Macro"]
        self.kind_dd = Gtk.DropDown(model=Gtk.StringList.new(kinds))
        self.kind_dd.connect("notify::selected", self._on_kind_changed)
        self.key_editor.append(labelled("Function", self.kind_dd))

        self.key_choices = sorted(keymap.KEYS.items(), key=lambda kv: kv[0])
        self.target_dd = Gtk.DropDown(model=Gtk.StringList.new([n for _, n in self.key_choices]), enable_search=True)
        self.target_dd.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        mods = Gtk.Box(spacing=6)
        self.mod_buttons = []
        for bit, name in keymap.MODIFIERS:
            b = Gtk.ToggleButton(label=name)
            mods.append(b)
            self.mod_buttons.append((bit, b))
        key_box = Gtk.Box(spacing=8)
        key_box.append(mods)
        key_box.append(Gtk.Label(label="+"))
        key_box.append(self.target_dd)
        self.key_target_box = labelled("Sends", key_box)
        self.media_dd = Gtk.DropDown(model=Gtk.StringList.new([n for _, n in keymap.MEDIA]))
        self.media_box = labelled("Sends", self.media_dd)
        self.mouse_dd = Gtk.DropDown(model=Gtk.StringList.new([n for _, n in keymap.MOUSE]))
        self.mouse_box = labelled("Sends", self.mouse_dd)
        self.office_dd = Gtk.DropDown(model=Gtk.StringList.new([n for n, _ in keymap.OFFICE]))
        self.office_box = labelled("Shortcut", self.office_dd)
        self.system_dd = Gtk.DropDown(model=Gtk.StringList.new([n for _, n in keymap.SYSTEM]))
        sys_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        sys_col.append(self.system_dd)
        warn = Gtk.Label(label="Power and Sleep act immediately when the key is pressed.", xalign=0)
        warn.add_css_class("dim-label")
        warn.add_css_class("caption")
        sys_col.append(warn)
        self.system_box = labelled("Function", sys_col)
        fire = Gtk.Box(spacing=12)
        self.fire_interval = Gtk.SpinButton.new_with_range(1, 255, 1)
        self.fire_interval.set_value(50)
        self.fire_count = Gtk.SpinButton.new_with_range(1, 255, 1)
        self.fire_count.set_value(2)
        fire.append(labelled("Interval (ms)", self.fire_interval))
        fire.append(labelled("Number of presses", self.fire_count))
        self.fire_box = fire
        self.macro_dd = Gtk.DropDown(model=Gtk.StringList())
        modes = [n for _, n in keymap.MACRO_MODES] + ["Stop after a number of times"]
        self.macro_mode_dd = Gtk.DropDown(model=Gtk.StringList.new(modes))
        self.macro_mode_dd.connect("notify::selected", lambda *_: self.macro_times.set_visible(
            self.macro_mode_dd.get_selected() == len(keymap.MACRO_MODES)))
        self.macro_times = Gtk.SpinButton.new_with_range(1, 255, 1)
        self.macro_times.set_value(3)
        self.macro_times.set_visible(False)
        mbox = Gtk.Box(spacing=12)
        mbox.append(labelled("Macro", self.macro_dd))
        mode_row = Gtk.Box(spacing=8)
        mode_row.append(self.macro_mode_dd)
        mode_row.append(self.macro_times)
        mbox.append(labelled("Way of releasing", mode_row))
        self.macro_box = mbox
        for w in (self.key_target_box, self.media_box, self.mouse_box, self.office_box, self.system_box,
                  self.fire_box, self.macro_box):
            self.key_editor.append(w)
        panel.append(self.key_editor)

        self.no_macro_hint = Gtk.Box(spacing=10)
        nm = Gtk.Label(label="No macros yet.", xalign=0)
        nm.add_css_class("dim-label")
        go = Gtk.Button(label="Go to Macro Management")
        go.add_css_class("flat")
        go.connect("clicked", lambda *_: self.nav.select_row(self.nav.get_row_at_index(2)))
        self.no_macro_hint.append(nm)
        self.no_macro_hint.append(go)
        self.no_macro_hint.set_visible(False)
        panel.append(self.no_macro_hint)

        actions = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        restore_all = Gtk.Button(label="Restore all keys")
        restore_all.connect("clicked", self.on_restore_all_keys)
        self.restore_all_btn = restore_all
        save = Gtk.Button(label="Save to keyboard")
        save.add_css_class("suggested-action")
        save.connect("clicked", self.on_save_key)
        self.key_save_btn = save
        actions.append(restore_all)
        actions.append(save)
        panel.append(actions)
        self.remap_summary = Gtk.Label(xalign=0, wrap=True)
        self.remap_summary.add_css_class("dim-label")
        panel.append(self.remap_summary)

        self.keyboard.on_key_clicked = self._on_keyboard_click
        self.key_editor.set_sensitive(False)
        for dd in (self.kind_dd, self.target_dd, self.media_dd, self.mouse_dd, self.office_dd, self.system_dd,
                   self.macro_dd, self.macro_mode_dd):
            dd.connect("notify::selected", lambda *_: self._update_button_controls())
        for spin in (self.fire_interval, self.fire_count, self.macro_times):
            spin.connect("value-changed", lambda *_: self._update_button_controls())
        for _bit, b in self.mod_buttons:
            b.connect("toggled", lambda *_: self._update_button_controls())
        self._on_kind_changed()
        self._update_marks()
        self.buttons_page = panel
        return panel

    def _build_other_page(self):
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        group = Adw.PreferencesGroup()
        self.rate_row = Adw.ActionRow(title="USB report rate", subtitle="How often the keyboard reports key presses")
        chips = Gtk.Box(valign=Gtk.Align.CENTER)
        chips.add_css_class("linked")
        self.rate_buttons = []
        for hz in sorted(p.REPORT_RATES):  # 125 … 1000, left to right
            b = Gtk.ToggleButton(label=f"{hz} Hz", group=self.rate_buttons[0][1] if self.rate_buttons else None)
            b.connect("toggled", self._on_rate_toggled)
            chips.append(b)
            self.rate_buttons.append((hz, b))
        self.rate_row.add_suffix(chips)
        self.winlock_row = Adw.SwitchRow(title="Windows key lock", subtitle="Stops the Windows/Super key from working, e.g. while gaming")
        self.winlock_row.connect("notify::active", self.on_value_changed)
        self.wasd_row = Adw.SwitchRow(title="Exchange keys", subtitle="Swap WASD and the arrow keys")
        self.wasd_row.connect("notify::active", self.on_value_changed)
        self.nkro_row = Adw.SwitchRow(title="N-key rollover", subtitle="Register any number of keys pressed at once (off = 6 keys)")
        self.nkro_row.connect("notify::active", self.on_value_changed)
        for r in (self.rate_row, self.winlock_row, self.wasd_row, self.nkro_row):
            group.add(r)
        note = Adw.ActionRow(title="Windows / Mac mode", subtitle="Switched on the keyboard itself with its key combination; the app has no setting for it")
        note.set_sensitive(False)
        group.add(note)
        page.append(group)
        self.other_page = page
        return page

    def _scale(self, maximum):
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, maximum, 1)
        scale.set_draw_value(True)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.set_digits(0)
        for i in range(maximum + 1):
            scale.add_mark(i, Gtk.PositionType.BOTTOM, None)
        scale.connect("value-changed", self.on_value_changed)
        return scale

    def _set_settings_sensitive(self, on: bool):
        if not on and self.rec_btn.get_active():
            self.rec_btn.set_active(False)  # keeps what was recorded so far
        for w in (self.lighting_panel, self.buttons_page, self.macro_page, self.other_page, self.profile_box,
                  self.reset_btn):
            w.set_sensitive(on)

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=4))

    def _refresh_profile_list(self):
        self._loading = True
        names = self.profiles.names()
        self.profile_model.splice(0, self.profile_model.get_n_items(), names)
        if self.profiles.active in names:
            self.profile_dd.set_selected(names.index(self.profiles.active))
        self.profile_del_btn.set_sensitive(len(self.profiles.items) > 1)
        self._loading = False

    # --- device state ------------------------------------------------------

    def _on_close(self, *_):
        # Finish writes first: quitting mid-sequence could leave the keyboard with a start but no stop.
        if self._apply_source:
            GLib.source_remove(self._apply_source)
            self._apply()
        self.worker.flush(5.0)
        return False

    def _tick(self):
        self.refresh()
        return True

    def _profiles_mtime(self):
        from .profiles import PROFILES_FILE
        try:
            return PROFILES_FILE.stat().st_mtime_ns
        except OSError:
            return 0

    def _on_focus(self, *_):
        # Re-read only if the top-bar menu changed something while we were away. Re-reading on every
        # focus clobbered colour-dialog picks: the dialog's own close refocuses this window.
        if not self.is_active() or self._apply_source:
            return
        mtime = self._profiles_mtime()
        if mtime == self._seen_mtime:
            return
        self._seen_mtime = mtime
        self.profiles.reload()
        self.keys = self.profiles.get_keys(self.profiles.active)
        self._update_marks()
        self._refresh_profile_list()
        self.refresh(force_read=True)

    def refresh(self, force_read=False):
        known, known_path = self.settings, self.receiver_path

        def probe():
            # On Bluetooth the keyboard isn't on the receiver, even though the receiver is still plugged in.
            batt = device.bluetooth_battery()
            path = None if batt else device.find_receiver_hidraw()
            settings = keys = cols = None
            if path and (force_read or known is None or path != known_path):
                with device.Receiver(path) as r:
                    settings = r.read_settings()
                    keys = r.read_keys()        # what's really on the keyboard, not our saved copy
                    cols = r.read_key_colors()
            return path, settings, batt, keys, cols

        self.worker.submit(probe, self._on_probe)

    def _on_probe(self, result, error):
        self.banner.set_button_label(None)
        if error:
            self.title.set_subtitle(f"{device.RECEIVER_MODEL} · USB receiver")
            self.banner.set_title(str(error))
            if isinstance(error, device.PermissionDenied):
                self.banner.set_button_label("How to fix")
            self.banner.set_revealed(True)
            self.settings = None
            self.batt_label.set_label("")  # a battery from an earlier Bluetooth connection would be stale
            self._set_settings_sensitive(False)
            self._update_macro_controls()
            return
        path, settings, batt, keys, cols = result
        self.receiver_path = path
        if path is None:
            self.settings = None
        elif settings is not None and not self._apply_source:  # never overwrite an edit waiting to be written
            self.settings = settings
            if self.profiles.active not in self.profiles.items:
                self.profiles.put(self.profiles.active, settings)
                self._refresh_profile_list()
            # The keyboard is the truth: keep the active profile's copy in step with it.
            if bytes(keys.raw) != bytes(self.profiles.get_keys(self.profiles.active).raw):
                self.profiles.put_keys(self.profiles.active, keys)
            self.keys = keys
            if not self._colors_source:
                self.key_colors = cols
                stored = self.profiles.get_colors(self.profiles.active)
                if stored is None or stored.raw != cols.raw:
                    self.profiles.put_colors(self.profiles.active, cols)
            self._seen_mtime = self._profiles_mtime()
            self._show(settings)
            self._update_marks()
            self._update_keyboard_mode()

        if path:
            self.title.set_subtitle(f"{device.RECEIVER_MODEL} · USB receiver (2.4 GHz)")
            self.banner.set_revealed(False)
        elif batt:
            self.title.set_subtitle(f"{batt.model} · Bluetooth")
            self.banner.set_title("On Bluetooth the keyboard only reports its battery. Switch it to the USB receiver to change settings.")
            self.banner.set_revealed(True)
        else:
            self.title.set_subtitle("Not connected")
            self.banner.set_title("Keyboard not found. Turn it on, or plug in its USB receiver.")
            self.banner.set_revealed(True)
        self._set_settings_sensitive(path is not None)
        self._update_macro_controls()
        if batt:
            self.batt_label.set_label(f"Battery {batt.percentage}%")
            self.batt_label.set_tooltip_text(None)
        else:
            self.batt_label.set_label("Battery: not reported" if path else "")
            self.batt_label.set_tooltip_text("The USB receiver doesn't report the battery. It's shown over Bluetooth.")
        return False

    def _show(self, s: p.Settings):
        self._loading = True
        self.effect_dd.set_selected(next((i for i, e in enumerate(EFFECTS) if e.value == s.effect), 0))
        self.bright.set_value(min(s.brightness, BRIGHTNESS_MAX))
        self.speed.set_value(SPEED_MAX - min(s.speed, SPEED_MAX))
        (self.dir_rtl if s.right_to_left else self.dir_ltr).set_active(True)
        self.winlock_row.set_active(s.win_lock)
        self.wasd_row.set_active(s.wasd_swap)
        self.nkro_row.set_active(s.nkro)
        dict(self.rate_buttons)[s.report_rate].set_active(True)
        self._show_color(None if s.rainbow else s.color, s.color)
        self._update_effect_controls(s.effect)
        self._loading = False
        self._update_preview()

    def _show_color(self, rgb, picker_rgb=None):
        """rgb None means rainbow."""
        self.rainbow = rgb is None
        shown = picker_rgb if rgb is None else rgb
        if shown is not None:
            self.picked_rgb = tuple(shown)
            self.color_swatch.queue_draw()
            self.rgb_label.set_label("Rainbow" if rgb is None else "Off" if tuple(shown) == kc.OFF
                                     else "R %d  G %d  B %d" % tuple(shown))
        self.color_swatch.queue_draw()
        for sw, b in self.swatch_buttons:
            hit = sw is None if rgb is None else (sw is not None and tuple(sw) == tuple(rgb))
            (b.add_css_class if hit else b.remove_css_class)("selected")

    def _update_effect_controls(self, value):
        e = effect_by_value(value)
        self.bright_box.set_visible(e.brightness)
        self.speed_box.set_visible(e.speed)
        self.dir_box.set_visible(e.direction)
        self.color_box.set_visible(e.color)
        custom = e.value == EFFECT_CUSTOM
        self.paint_box.set_visible(custom)
        self.swatch_buttons[-2][1].set_visible(not custom)  # rainbow doesn't apply to single keys
        self.swatch_buttons[-1][1].set_visible(custom)      # "Off" swatch: paint keys dark
        self._update_keyboard_mode()

    def _is_custom(self):
        return EFFECTS[self.effect_dd.get_selected()].value == EFFECT_CUSTOM

    def _update_keyboard_mode(self):
        painting = self.page == "lighting" and self._is_custom()
        self.keyboard.selectable = self.page == "buttons" or painting
        self.keyboard.dimmed = self.page in ("buttons", "macros")
        self.keyboard.paint_mode = painting
        if self.key_colors is None:
            hint = "Reading the keyboard's colours…"
        elif self.key_colors.all_off():
            hint = "All keys are off. Pick a colour above, then click keys to paint them, or use Fill all."
        else:
            hint = "Pick a colour above, then click keys to paint them. The Off swatch paints keys dark."
        self.paint_hint.set_label(hint)
        self.keyboard.queue_draw()

    def _on_keyboard_click(self, key):
        if self.page == "buttons":
            self.on_key_clicked(key)
        elif self.page == "lighting" and self._is_custom():
            self._paint_key(key)

    def _paint_key(self, key):
        slot = keymap.slot_for_key(key)
        if slot is None or self.key_colors is None:
            self.toast(f"{key['name']} can't be painted")
            return
        self.key_colors.set(slot, self._picker_rgb())
        self._colors_changed()

    def _paint_all(self, rgb):
        if self.key_colors is None:
            return
        self.key_colors.fill(rgb)
        self._colors_changed()

    def _colors_changed(self):
        self._update_keyboard_mode()
        self._update_preview()
        if self._colors_source:
            GLib.source_remove(self._colors_source)
        self._colors_source = GLib.timeout_add(APPLY_DELAY_MS, self._apply_colors)

    def _apply_colors(self):
        self._colors_source = 0
        if self.key_colors is None or self.receiver_path is None:
            return False
        cols, path = self.key_colors.copy(), self.receiver_path

        def write():
            with device.Receiver(path) as r:
                r.write_key_colors(cols)
            return cols

        def done(result, error):
            if error:
                self.toast(f"Couldn't update the key colours: {error}")
                self.refresh(force_read=True)
                return
            self.profiles.put_colors(self.profiles.active, result)
            self._seen_mtime = self._profiles_mtime()

        self.worker.submit(write, done)
        return False

    def _picker_rgb(self):
        return self.picked_rgb

    def _draw_picked(self, _area, cr, w, h):
        if self.rainbow:
            import cairo
            g = cairo.LinearGradient(0, 0, w, h)
            for i, c in enumerate([(1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1), (1, 0, 1)]):
                g.add_color_stop_rgb(i / 5, *c)
            cr.set_source(g)
        else:
            cr.set_source_rgb(*(c / 255 for c in self.picked_rgb))
        cr.rectangle(0, 0, w, h)
        cr.fill()

    def on_pick_color(self, *_):
        rgba = Gdk.RGBA()
        rgba.parse("#%02x%02x%02x" % self.picked_rgb)
        # Keep a reference: an unreferenced dialog can be garbage-collected while open, and the pick is lost.
        self._color_dialog = Gtk.ColorDialog(with_alpha=False, title="Pick a colour")
        self._color_dialog.choose_rgba(self, rgba, None, self._on_color_chosen)

    def _on_color_chosen(self, dialog, result):
        try:
            rgba = dialog.choose_rgba_finish(result)
        except GLib.Error:
            return  # cancelled
        self._show_color((round(rgba.red * 255), round(rgba.green * 255), round(rgba.blue * 255)))
        if not self._is_custom():
            self.schedule_apply()

    def _update_preview(self):
        e = EFFECTS[self.effect_dd.get_selected()]
        cols = self.key_colors
        if e.value == EFFECT_CUSTOM and cols is not None:
            self.keyboard.color_for = lambda k: (cols.get(s) if (s := keymap.slot_for_key(k)) is not None else None)
        else:
            self.keyboard.color_for = None
        self.keyboard.show_lighting(self._picker_rgb(), self.rainbow or not e.color,
                                    int(self.bright.get_value()), e.value != EFFECT_OFF)

    # --- edits -------------------------------------------------------------

    def _collect(self) -> p.Settings:
        s = self.settings.copy()
        s.effect = EFFECTS[self.effect_dd.get_selected()].value
        s.brightness = int(self.bright.get_value())
        s.speed = SPEED_MAX - int(self.speed.get_value())
        if self.dir_box.get_visible():
            s.right_to_left = self.dir_rtl.get_active()
        s.win_lock = self.winlock_row.get_active()
        s.wasd_swap = self.wasd_row.get_active()
        s.nkro = self.nkro_row.get_active()
        s.report_rate = next(hz for hz, b in self.rate_buttons if b.get_active())
        if s.effect != EFFECT_CUSTOM:  # in Custom mode the colour controls pick paint, not the effect colour
            s.rainbow = self.rainbow
            if not self.rainbow:
                s.color = self._picker_rgb()
        return s

    def schedule_apply(self):
        self._update_preview()
        if self._loading or self.settings is None:
            return
        if self._apply_source:
            GLib.source_remove(self._apply_source)
        self._apply_source = GLib.timeout_add(APPLY_DELAY_MS, self._apply)

    def _apply(self):
        self._apply_source = 0
        if self.settings is None or self.receiver_path is None:
            return False
        new, path = self._collect(), self.receiver_path

        def write():
            with device.Receiver(path) as r:
                r.write_settings(new)
            return new

        def done(result, error):
            if error:
                self.toast(f"Couldn't update the keyboard: {error}")
                self.refresh(force_read=True)
                return
            self.settings = result
            self.profiles.put(self.profiles.active, result)
            self._seen_mtime = self._profiles_mtime()

        self.worker.submit(write, done)
        return False

    def on_value_changed(self, *_):
        if not self._loading:
            self.schedule_apply()

    def _on_rate_toggled(self, button):
        if button.get_active():  # the group also sends "toggled" for the button being switched off
            self.on_value_changed()

    def on_effect_changed(self, *_):
        self._update_effect_controls(EFFECTS[self.effect_dd.get_selected()].value)
        if not self._loading:
            self.schedule_apply()

    def on_swatch(self, _btn, rgb):
        self._show_color(rgb, self.settings.color if self.settings else None)
        if not self._is_custom():  # in Custom mode a swatch only picks the paint colour
            self.schedule_apply()

    # --- macro management --------------------------------------------------

    def _build_macro_page(self):
        """Master/detail: a fixed-width macro list on the left, the selected macro's editor filling the rest."""
        panel = Gtk.Box(spacing=0)
        panel.add_css_class("panel")

        # master
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, width_request=260)
        left.set_hexpand(False)
        left.set_hexpand_set(True)
        head = Gtk.Box(spacing=6)
        title = Gtk.Label(label="Macros", xalign=0, hexpand=True)
        title.add_css_class("heading")
        head.append(title)
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="New macro")
        add.add_css_class("flat")
        add.connect("clicked", self._on_macro_add)
        head.append(add)
        left.append(head)
        self.macro_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.macro_list.add_css_class("navigation-sidebar")
        empty_list = Gtk.Label(label="No macros yet", margin_top=12, margin_bottom=12)
        empty_list.add_css_class("dim-label")
        self.macro_list.set_placeholder(empty_list)
        self.macro_list.connect("row-selected", self._on_macro_selected)
        list_scroll = Gtk.ScrolledWindow(vexpand=True, min_content_height=200, hscrollbar_policy=Gtk.PolicyType.NEVER)
        list_scroll.set_child(self.macro_list)
        left.append(list_scroll)
        panel.append(left)
        panel.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL, margin_start=18, margin_end=18))

        # detail
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, hexpand=True)
        header = Gtk.Box(spacing=8)
        self.macro_title = Gtk.EditableLabel(hexpand=True, tooltip_text="Click to rename")
        self.macro_title.add_css_class("title-3")
        self.macro_title.connect("notify::editing", self._on_macro_title_edited)
        header.append(self.macro_title)
        rm = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Delete this macro")
        rm.add_css_class("flat")
        rm.connect("clicked", self._on_macro_delete)
        self.macro_del_btn = rm
        header.append(rm)
        right.append(header)

        bar = Gtk.Box(spacing=12)
        self.rec_btn = Gtk.ToggleButton(label="● Record")
        self.rec_btn.add_css_class("destructive-action")
        self.rec_btn.connect("toggled", self._on_record_toggled)
        bar.append(self.rec_btn)
        self.fixed_delay = Gtk.CheckButton(label="Fixed delay", active=True, valign=Gtk.Align.CENTER)
        self.fixed_delay.connect("toggled", lambda *_: self._update_macro_controls())
        self.fixed_ms = Gtk.SpinButton.new_with_range(0, 5000, 5)
        self.fixed_ms.set_value(10)
        self.fixed_ms.set_valign(Gtk.Align.CENTER)
        bar.append(self.fixed_delay)
        bar.append(self.fixed_ms)
        bar.append(Gtk.Label(label="ms"))
        bar.append(Gtk.Box(hexpand=True))
        clear = Gtk.Button(label="Clear steps")
        clear.add_css_class("flat")
        clear.connect("clicked", self._on_macro_clear)
        self.macro_clear_btn = clear
        bar.append(clear)
        right.append(bar)
        self.rec_hint = Gtk.Label(xalign=0, wrap=True,
                                  label="Click Record, type the keys on any keyboard, then click Stop.")
        self.rec_hint.add_css_class("dim-label")
        right.append(self.rec_hint)

        scroller = Gtk.ScrolledWindow(vexpand=True, min_content_height=200, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.step_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.step_list.add_css_class("boxed-list")
        scroller.set_child(self.step_list)
        right.append(scroller)

        footer = Gtk.Box(spacing=12)
        note = Gtk.Label(xalign=0, wrap=True, hexpand=True)
        note.add_css_class("dim-label")
        self.macro_note = note
        footer.append(note)
        save = Gtk.Button(label="Save macros to keyboard")
        save.add_css_class("suggested-action")
        save.connect("clicked", self._on_macros_save)
        self.macro_save_btn = save
        footer.append(save)
        right.append(footer)

        empty = Adw.StatusPage(icon_name="media-record-symbolic", title="No macro selected",
                               description="Select a macro, or click + to create one.", hexpand=True, vexpand=True)
        empty.add_css_class("compact")
        self.macro_editor_stack = Gtk.Stack(hexpand=True, vexpand=True)
        self.macro_editor_stack.add_named(empty, "empty")
        self.macro_editor_stack.add_named(right, "editor")
        panel.append(self.macro_editor_stack)

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_rec_key, True)
        keys.connect("key-released", self._on_rec_key, False)
        self.add_controller(keys)
        self._rec_last = 0
        self.macro_index = None
        self._refresh_macro_list()
        self._refresh_macro_choices()
        self._update_macro_controls()
        self.macro_page = panel
        return panel

    def _update_macro_controls(self):
        m = self._current_macro()
        self.macro_editor_stack.set_visible_child_name("editor" if m is not None else "empty")
        recording = self.rec_btn.get_active()
        self.macro_del_btn.set_sensitive(m is not None and not recording)
        self.macro_clear_btn.set_visible(m is not None and bool(m.steps) and not recording)
        self.fixed_ms.set_sensitive(self.fixed_delay.get_active())
        ms = self.profiles.macros
        ready = bool(ms) and all(x.steps for x in ms) and self.receiver_path is not None and not recording
        self.macro_save_btn.set_visible(ready)  # only shown when saving is possible
        empty = next((x.name for x in ms if not x.steps), None)
        if recording:
            self.macro_note.set_label("Click Stop when you're done.")
        elif empty:
            self.macro_note.set_label(f"“{empty}” has no steps yet. Record it or delete it before saving.")
        elif self.receiver_path is None:
            self.macro_note.set_label("Connect the keyboard's USB receiver to save macros.")
        else:
            self.macro_note.set_label("To use a macro, assign it to a key in Button Settings → Macro.")

    def _refresh_macro_list(self, select=None):
        self._macro_list_busy = True
        while (row := self.macro_list.get_row_at_index(0)) is not None:
            self.macro_list.remove(row)
        for m in self.profiles.macros:
            self.macro_list.append(Gtk.Label(label=m.name, xalign=0, ellipsize=3, margin_top=4, margin_bottom=4))
        self._macro_list_busy = False
        if select is None and self.profiles.macros:
            select = 0  # open straight on the first macro
        if select is not None and select < len(self.profiles.macros):
            self.macro_list.select_row(self.macro_list.get_row_at_index(select))
        else:
            self.macro_index = None
            self._show_steps()
            self._update_macro_controls()

    def _current_macro(self):
        if self.macro_index is None or self.macro_index >= len(self.profiles.macros):
            return None
        return self.profiles.macros[self.macro_index]

    def _show_steps(self):
        while (row := self.step_list.get_row_at_index(0)) is not None:
            self.step_list.remove(row)
        m = self._current_macro()
        if m is None:
            return
        if not m.steps:
            lbl = Gtk.Label(label="No steps yet. Click Record to add some.", margin_top=16, margin_bottom=16)
            lbl.add_css_class("dim-label")
            self.step_list.append(lbl)
        for st in m.steps:
            row = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
            row.append(Gtk.Label(label="↓ press" if st.down else "↑ release", width_chars=10, xalign=0))
            row.append(Gtk.Label(label=keymap.KEYS.get(st.hid, f"key 0x{st.hid:02x}"), hexpand=True, xalign=0))
            delay = Gtk.Label(label=f"{st.delay} ms", xalign=1)
            delay.add_css_class("dim-label")
            row.append(delay)
            self.step_list.append(row)

    def _on_macro_selected(self, _l, row):
        if getattr(self, "_macro_list_busy", False):
            return  # rows being rebuilt
        if self.rec_btn.get_active():
            self.rec_btn.set_active(False)
        self.macro_index = row.get_index() if row else None
        m = self._current_macro()
        self.macro_title.set_text(m.name if m else "")
        self._show_steps()
        self._update_macro_controls()

    def _on_macro_title_edited(self, label, _pspec):
        m = self._current_macro()
        if label.get_editing() or m is None:
            return  # still typing
        text = label.get_text().strip()
        if not text:
            label.set_text(m.name)  # empty name: keep the old one
            return
        if text != m.name:
            m.name = text
            self.profiles.save()
            row = self.macro_list.get_row_at_index(self.macro_index)
            if row:
                row.get_child().set_label(text)
            self._refresh_macro_choices()
            self._update_marks()

    def _on_macro_add(self, *_):
        if len(self.profiles.macros) >= mac.MAX_MACROS:
            self.toast(f"The app allows up to {mac.MAX_MACROS} macros")
            return
        self.profiles.macros.append(mac.Macro(f"Macro {len(self.profiles.macros) + 1}"))
        self.profiles.save()
        self._refresh_macro_list(select=len(self.profiles.macros) - 1)
        self._refresh_macro_choices()

    def _on_macro_delete(self, *_):
        if self._current_macro() is None:
            return
        idx = self.macro_index
        used = any(self.keys.raw[3 * i + 1] == idx for i in self.keys.macro_slots())
        del self.profiles.macros[idx]
        self.profiles.macro_deleted(idx)  # other profiles' keys pointing at later macros move down too
        self.profiles.save()
        self._refresh_macro_list(select=min(idx, len(self.profiles.macros) - 1) if self.profiles.macros else None)
        self._refresh_macro_choices()
        t = self.keys.copy()
        t.macro_deleted(idx)
        if used or t.macro_slots():
            self._write_keys(t, "Macro deleted; keys that used it are back to normal")
        else:
            self.keys = t
            self.profiles.put_keys(self.profiles.active, t)
            self._update_marks()

    def _on_macro_clear(self, *_):
        m = self._current_macro()
        if m:
            m.steps.clear()
            self.profiles.save()
            self._show_steps()
            self._update_macro_controls()

    def _on_record_toggled(self, btn):
        if btn.get_active():
            m = self._current_macro()
            if m is None:
                btn.set_active(False)
                return
            m.steps.clear()
            self._rec_last = GLib.get_monotonic_time() // 1000  # first step's delay counts from Record, like the official app
            btn.set_label("■ Stop")
            self.rec_hint.set_label("Recording… type the keys, then click Stop.")
            self._show_steps()
        else:
            btn.set_label("● Record")
            self.rec_hint.set_label("Click Record, type the keys on any keyboard, then click Stop.")
            self.profiles.save()
        self._update_macro_controls()

    def _on_rec_key(self, ctrl, _keyval, keycode, _state, down):
        if not self.rec_btn.get_active():
            return False
        hid = hid_for_keycode(keycode)
        m = self._current_macro()
        if hid is None or m is None:
            return True
        if down and m.steps and m.steps[-1].down and m.steps[-1].hid == hid:
            return True  # auto-repeat
        now = GLib.get_monotonic_time() // 1000
        if self.fixed_delay.get_active():
            delay = self.fixed_ms.get_value_as_int()
        else:
            delay = min(now - self._rec_last, 65535)
        self._rec_last = now
        # The official app stores each step's own delay; with recorded timing that is the gap to the previous one.
        m.steps.append(mac.Step(down, hid, delay))
        self._show_steps()
        return True

    def _on_macros_save(self, *_):
        if self.rec_btn.get_active():
            self.rec_btn.set_active(False)
        if not self.profiles.macros:
            self.toast("Create a macro first")
            return
        try:
            mac.build_block(self.profiles.macros)
        except p.ProtocolError as e:
            self.toast(str(e))
            return
        path, macro_list = self.receiver_path, list(self.profiles.macros)
        if path is None:
            self.toast("Connect the keyboard's USB receiver to save macros")
            return

        def job():
            from . import macros as mm
            with device.Receiver(path) as r:
                for f in mm.write_frames(macro_list):
                    r.transact(f)

        def done(_r, e):
            self.toast(f"Couldn't save macros: {e}" if e else "Macros saved to the keyboard")
            if e:
                self.refresh(force_read=True)

        self.worker.submit(job, done)

    # --- button remapping ----------------------------------------------------

    def _macro_names(self):
        return [m.name for m in self.profiles.macros]

    def _refresh_macro_choices(self):
        names = self._macro_names()
        model = self.macro_dd.get_model()
        model.splice(0, model.get_n_items(), names or ["(no macros yet)"])  # resets the dropdown's selection
        if hasattr(self, "remap_summary"):
            self._update_marks()  # names changed, so this refills the key editor and its macro choice

    def _update_marks(self):
        from .keyboard_view import LAYOUT
        remapped = self.keys.remapped_slots()
        self.keyboard.set_marks([k for k in LAYOUT if keymap.slot_for_key(k) in remapped])
        changed = [f"{k['name']} → {self.keys.get(keymap.slot_for_key(k)).describe(self._macro_names())}"
                   for k in LAYOUT if keymap.slot_for_key(k) in remapped]
        self.remap_summary.set_label("Changed keys: " + ", ".join(changed) if changed else "All keys have their default function.")
        # The keys changed under the editor (restore, reset, profile switch, read-back, macro rename or delete):
        # show the selected key as it is now, not as it was when it was clicked.
        if self._editor_key is not None and self._editor_source != self._editor_state():
            self.on_key_clicked(self._editor_key)
        elif hasattr(self, "key_save_btn"):
            self._update_button_controls()

    def _editor_state(self):
        return bytes(self.keys.raw), tuple(self._macro_names())

    def on_key_clicked(self, key):
        self._editor_key = key
        slot = keymap.slot_for_key(key)
        self.selected_slot = slot
        if slot is None:
            self.key_title.set_label(f"{key['name']} can't be changed (it's a special key such as Fn).")
            self.key_editor.set_sensitive(False)
            self._update_button_controls()
            return
        self.key_editor.set_sensitive(True)
        self._editor_source = self._editor_state()
        a = self.keys.get(slot)
        self.key_title.set_label(f"{key['name']}: currently {a.describe(self._macro_names())}")
        self._loading = True
        if self.keys.raw[3 * slot : 3 * slot + 3] == keymap.DEFAULT_TABLE[3 * slot : 3 * slot + 3]:
            self.kind_dd.set_selected(0)
        elif a.kind == keymap.TYPE_KEY and a.a == keymap.RIGHT_CTRL and a.b in [h for _, h in keymap.OFFICE]:
            self.kind_dd.set_selected(4)
            self.office_dd.set_selected([h for _, h in keymap.OFFICE].index(a.b))
        elif a.kind == keymap.TYPE_SYSTEM:
            self.kind_dd.set_selected(5)
            nums = [n for n, _ in keymap.SYSTEM]
            if a.a in nums:
                self.system_dd.set_selected(nums.index(a.a))
        elif a.kind == keymap.TYPE_FIRE:
            self.kind_dd.set_selected(6)
            self.fire_interval.set_value(a.a)
            self.fire_count.set_value(a.b)
        elif a.kind in (keymap.TYPE_MACRO, keymap.TYPE_MACRO_TIMES):
            self.kind_dd.set_selected(7)
            self.macro_dd.set_selected(a.a)
            if a.kind == keymap.TYPE_MACRO_TIMES:
                self.macro_mode_dd.set_selected(len(keymap.MACRO_MODES))
                self.macro_times.set_value(a.b)
            else:
                self.macro_mode_dd.set_selected(a.b if a.b < len(keymap.MACRO_MODES) else 0)
        elif a.kind == keymap.TYPE_KEY:
            self.kind_dd.set_selected(1)
            codes = [c for c, _ in self.key_choices]
            hid, mods = a.b, a.a
            if hid == 0 and mods and mods & (mods - 1) == 0:  # a modifier key on its own: show it as that key
                hid, mods = 0xE0 + mods.bit_length() - 1, 0
            if hid in codes:
                self.target_dd.set_selected(codes.index(hid))
            for bit, b in self.mod_buttons:
                b.set_active(bool(mods & bit))
        elif a.kind == keymap.TYPE_MEDIA:
            self.kind_dd.set_selected(2)
            usages = [u for u, _ in keymap.MEDIA]
            u = a.a | a.b << 8
            if u in usages:
                self.media_dd.set_selected(usages.index(u))
        elif a.kind == keymap.TYPE_MOUSE:
            self.kind_dd.set_selected(3)
            btns = [b for b, _ in keymap.MOUSE]
            if a.a in btns:
                self.mouse_dd.set_selected(btns.index(a.a))
        self._loading = False
        self._on_kind_changed()
        self._update_button_controls()

    def _update_button_controls(self):
        """Save only when a remappable key is selected, the choice is valid, and it differs from now."""
        k = self.kind_dd.get_selected()
        no_macros = k == 7 and not self.profiles.macros
        self.no_macro_hint.set_visible(no_macros)
        self.macro_box.set_visible(k == 7 and not no_macros)
        self.macro_times.set_visible(k == 7 and self.macro_mode_dd.get_selected() == len(keymap.MACRO_MODES))
        show = False
        if self.selected_slot is not None and self.key_editor.get_sensitive() and not no_macros:
            try:
                action = self._editor_action()
            except ValueError:
                action = None
                k = -1
            if k != -1:
                current = bytes(self.keys.raw[3 * self.selected_slot : 3 * self.selected_slot + 3])
                default = keymap.DEFAULT_TABLE[3 * self.selected_slot : 3 * self.selected_slot + 3]
                wanted = default if action is None else action.encode()
                show = wanted != current
        self.key_save_btn.set_visible(show)
        self.restore_all_btn.set_visible(bool(self.keys.remapped_slots()))

    def _on_kind_changed(self, *_):
        k = self.kind_dd.get_selected()
        for i, w in enumerate((self.key_target_box, self.media_box, self.mouse_box, self.office_box,
                               self.system_box, self.fire_box, self.macro_box), start=1):
            w.set_visible(k == i)
        if hasattr(self, "key_save_btn"):
            self._update_button_controls()

    def _editor_action(self):
        k = self.kind_dd.get_selected()
        if k == 1:
            mods = sum(bit for bit, b in self.mod_buttons if b.get_active())
            return keymap.Action.key(self.key_choices[self.target_dd.get_selected()][0], mods)
        if k == 2:
            return keymap.Action.media(keymap.MEDIA[self.media_dd.get_selected()][0])
        if k == 3:
            return keymap.Action.mouse(keymap.MOUSE[self.mouse_dd.get_selected()][0])
        if k == 4:
            return keymap.Action.office(keymap.OFFICE[self.office_dd.get_selected()][1])
        if k == 5:
            return keymap.Action.system(keymap.SYSTEM[self.system_dd.get_selected()][0])
        if k == 6:
            return keymap.Action.fire(self.fire_interval.get_value_as_int(), self.fire_count.get_value_as_int())
        if k == 7:
            if not self.profiles.macros:
                raise ValueError("Create a macro in Macro Management first")
            mode = self.macro_mode_dd.get_selected()
            if mode == len(keymap.MACRO_MODES):
                return keymap.Action.macro_times(self.macro_dd.get_selected(), self.macro_times.get_value_as_int())
            return keymap.Action.macro(self.macro_dd.get_selected(), keymap.MACRO_MODES[mode][0])
        return None  # default

    def _write_keys(self, table, message):
        path = self.receiver_path
        macro_list = list(self.profiles.macros)
        if path is None:
            return

        def job():
            with device.Receiver(path) as r:
                r.write_keys(table, macro_list)
            return table

        def done(result, error):
            if error:
                self.toast(f"Couldn't update the keyboard: {error}")
                self.refresh(force_read=True)
                return
            self.keys = result
            self.profiles.put_keys(self.profiles.active, result)
            self._seen_mtime = self._profiles_mtime()
            self._update_marks()
            self.toast(message)

        self.worker.submit(job, done)

    def on_save_key(self, *_):
        if self.selected_slot is None:
            self.toast("Click a key on the keyboard first")
            return
        t = self.keys.copy()
        try:
            action = self._editor_action()
        except ValueError as e:
            self.toast(str(e))
            return
        if action is None:
            t.reset_slot(self.selected_slot)
        else:
            t.set(self.selected_slot, action)
        name = self._editor_key["name"] if self._editor_key else "Key"
        what = t.get(self.selected_slot).describe(self._macro_names())
        self._write_keys(t, f"{name} now does: {what}")
        self.key_title.set_label(f"{name}: currently {what}")

    def on_restore_all_keys(self, *_):
        self._write_keys(keymap.KeyTable(), "All keys restored to their default functions")

    # --- profiles ----------------------------------------------------------

    def on_profile_selected(self, *_):
        if self._loading:
            return
        item = self.profile_dd.get_selected_item()
        name = item.get_string() if item else None
        if not name or name == self.profiles.active:
            return
        self.profiles.active = name
        self.profiles.save()
        stored = self.profiles.get(name)
        if stored and self.settings is not None:
            self._show(stored)
            self.schedule_apply()
        self._switch_keys(name)

    def _switch_colors(self, name):
        new, path = self.profiles.get_colors(name), self.receiver_path
        if new is None or path is None or (self.key_colors is not None and new.raw == self.key_colors.raw):
            return
        self.key_colors = new
        self._update_preview()
        self._update_keyboard_mode()

        def write():
            with device.Receiver(path) as r:
                r.write_key_colors(new)

        self.worker.submit(write, lambda _r, e: e and self.toast(f"Couldn't update the key colours: {e}"))

    def _switch_keys(self, name):
        self._switch_colors(name)
        new = self.profiles.get_keys(name)
        if bytes(new.raw) != bytes(self.keys.raw) and self.receiver_path:
            self._write_keys(new, f"Switched to {name}")
        else:
            self.keys = new
            self._update_marks()

    def on_add_profile(self, *_):
        if self.settings is None:
            return
        name = self.profiles.new_name()
        self.profiles.active = name
        self.profiles.put(name, self._collect())
        self.profiles.put_keys(name, self.keys)
        if self.key_colors is not None:
            self.profiles.put_colors(name, self.key_colors)
        self._refresh_profile_list()
        self.toast(f"Created {name}")

    def on_delete_profile(self, *_):
        if len(self.profiles.items) <= 1:
            self.toast("You need at least one profile")
            return
        name = self.profiles.active
        self.profiles.delete(name)
        self.profiles.active = self.profiles.names()[0]
        self.profiles.save()
        self._refresh_profile_list()
        stored = self.profiles.get(self.profiles.active)
        if stored and self.settings is not None:
            self._show(stored)
            self.schedule_apply()
        self._switch_keys(self.profiles.active)
        self.toast(f"Deleted {name}")

    def _show_permission_help(self):
        cmd = device.permission_fix_command()
        dlg = Adw.AlertDialog(
            heading="Allow access to the keyboard",
            body="By default, Linux lets only the administrator use USB devices like this receiver. "
                 "Run this command once in a terminal. It gives the logged-in user access to the receiver's "
                 "settings channel, and nothing else.\n\nThe app notices within a few seconds; no restart needed.",
        )
        code = Gtk.Label(label=cmd, selectable=True, wrap=True, wrap_mode=2, xalign=0)  # 2 = word or char
        code.add_css_class("monospace")
        frame = Gtk.Frame(child=code)
        for m in ("top", "bottom", "start", "end"):
            getattr(code, f"set_margin_{m}")(10)
        dlg.set_extra_child(frame)
        dlg.add_response("close", "Close")
        dlg.add_response("copy", "Copy command")
        dlg.set_response_appearance("copy", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("copy")

        def on_response(_d, response):
            if response == "copy":
                self.get_clipboard().set(cmd)
                self.toast("Command copied. Paste it into a terminal.")

        dlg.connect("response", on_response)
        dlg.present(self)

    # --- reset -------------------------------------------------------------

    def on_reset(self, *_):
        dlg = Adw.AlertDialog(
            heading="Reset the keyboard?",
            body="This restores the keyboard's factory lighting and key layout, like the official app's reset. "
                 "Your profiles on this computer are kept.",
        )
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("reset", "Reset")
        dlg.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.connect("response", self._on_reset_response)
        dlg.present(self)

    def _on_reset_response(self, _dlg, response):
        if response != "reset" or self.receiver_path is None:
            return
        path = self.receiver_path

        def do_reset():
            with device.Receiver(path) as r:
                r.factory_reset()
                return r.read_settings(), r.read_keys(), r.read_key_colors()

        def done(result, error):
            if error:
                self.toast(f"Reset failed: {error}")
                self.refresh(force_read=True)
                return
            settings, keys, cols = result
            self.settings = settings
            self.profiles.put(self.profiles.active, settings)
            self.keys = keys
            self.profiles.put_keys(self.profiles.active, keys)
            self.key_colors = cols
            self.profiles.put_colors(self.profiles.active, cols)
            self._seen_mtime = self._profiles_mtime()
            self._show(settings)
            self._update_marks()
            self._update_keyboard_mode()
            self.toast("Keyboard reset to factory settings")

        self.worker.submit(do_reset, done)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_startup(self):
        Adw.Application.do_startup(self)
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        # "quit" is also called over D-Bus by the top-bar menu's Quit. Closing the windows (instead of quitting
        # outright) lets them finish a pending write first.
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_: [w.close() for w in self.get_windows()])
        self.add_action(quit_action)

    def do_activate(self):
        win = self.props.active_window or Window(self)
        win.present()
        ensure_tray()


def ensure_tray():
    """Start the top-bar menu if it isn't running (it was quit, or never started)."""
    import subprocess
    import sys

    from gi.repository import Gio

    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        owned = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
                              GLib.Variant("(s)", ("io.github.shukla_labs.Keyden.Tray",)),
                              GLib.VariantType("(b)"), Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
    except GLib.Error:
        return
    if not owned:
        subprocess.Popen([sys.executable, "-m", "keyden.tray"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main():
    return App().run(None)
