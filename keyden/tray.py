"""Top-bar menu of Keyden: switch profiles, lights off/on, open the app.

A separate process because the top-bar icon library (Ayatana AppIndicator) is GTK 3,
while the window is GTK 4. Run with `python3 -m keyden.tray`.
"""

from __future__ import annotations

import subprocess
import sys
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import AyatanaAppIndicator3 as AppIndicator, Gio, GLib, Gtk  # noqa: E402

from . import device  # noqa: E402
from .profiles import EFFECT_OFF, Profiles, lights_off, lights_on  # noqa: E402

POLL_SECONDS = 10
BUS_NAME = "io.github.shukla_labs.Keyden.Tray"  # lets the window check whether the menu is running
APP_ID = "io.github.shukla_labs.Keyden"
APP_PATH = "/" + APP_ID.replace(".", "/")


class Tray:
    def __init__(self):
        self.profiles = Profiles()
        self.path = None
        self.settings = None
        self.battery = None
        self.busy = threading.Lock()
        self.ind = AppIndicator.Indicator.new(
            "keyden", "input-keyboard-symbolic", AppIndicator.IndicatorCategory.HARDWARE)
        self.ind.set_title("Keyden")
        self.ind.set_status(AppIndicator.IndicatorStatus.ACTIVE)
        self.build_menu()
        self.poll()
        GLib.timeout_add_seconds(POLL_SECONDS, self.poll)

    # --- device (in a thread, never blocks the menu) ------------------------

    def run(self, job, then=None, wait=False):
        """wait=False (polls) skips the job if another is running; user actions wait their turn."""
        def worker():
            if not self.busy.acquire(blocking=wait):
                return
            try:
                result, error = job(), None
            except Exception as e:
                result, error = None, e
            finally:
                self.busy.release()
            GLib.idle_add(self.after, then, result, error)

        threading.Thread(target=worker, daemon=True).start()

    def after(self, then, result, error):
        if then:
            then(result, error)
        self.build_menu()
        return False

    def poll(self):
        def job():
            batt = device.bluetooth_battery()  # on Bluetooth, the plugged-in receiver has no keyboard behind it
            path = None if batt else device.find_receiver_hidraw()
            settings = None
            if path:
                with device.Receiver(path) as r:
                    settings = r.read_settings()
            return path, settings, batt

        def then(result, error):
            self.profiles.reload()
            if error:
                self.path, self.settings, self.battery = device.find_receiver_hidraw(), None, None
                return
            self.path, self.settings, self.battery = result

        self.run(job, then)
        return True

    def write(self, new_settings, keys=None, key_colors=None):
        """Settings, plus keys (with macros) and key colours when switching profile, as the window does."""
        path = self.path
        macro_list = list(self.profiles.macros)

        def job():
            with device.Receiver(path) as r:
                r.write_settings(new_settings)
                if keys is not None:
                    r.write_keys(keys, macro_list)
                if key_colors is not None:
                    r.write_key_colors(key_colors)
            return new_settings

        def done(result, error):
            if error:
                GLib.idle_add(self.poll)  # show the real state (asleep, Bluetooth) instead of the old one
                return
            self.settings = result
            self.profiles.reload()  # the window may have changed the file since; don't overwrite its edits
            self.profiles.put(self.profiles.active, result)

        self.run(job, done, wait=True)

    # --- menu --------------------------------------------------------------

    def status_text(self):
        if self.path and self.settings:
            return f"{device.RECEIVER_MODEL} · USB receiver"
        if self.path:
            return "Keyboard asleep: press a key"
        if self.battery:
            return f"{self.battery.model} · Bluetooth, battery {self.battery.percentage}%"
        return "Keyboard not connected"

    def build_menu(self):
        menu = Gtk.Menu()
        status = Gtk.MenuItem(label=self.status_text())
        status.set_sensitive(False)
        menu.append(status)
        menu.append(Gtk.SeparatorMenuItem())

        usable = self.path is not None and self.settings is not None
        group = None
        for name in self.profiles.names():
            item = Gtk.RadioMenuItem.new_with_label_from_widget(group, name)
            group = item
            item.set_active(name == self.profiles.active)
            item.set_sensitive(usable)
            item.connect("activate", self.on_profile, name)
            menu.append(item)
        menu.append(Gtk.SeparatorMenuItem())

        off = self.settings is not None and self.settings.effect == EFFECT_OFF
        lights = Gtk.MenuItem(label="Turn lights on" if off else "Turn lights off")
        lights.set_sensitive(usable)
        lights.connect("activate", self.on_lights)
        menu.append(lights)
        menu.append(Gtk.SeparatorMenuItem())

        open_item = Gtk.MenuItem(label="Open Keyden…")
        open_item.connect("activate", self.on_open)
        menu.append(open_item)
        quit_item = Gtk.MenuItem(label="Quit")
        quit_item.connect("activate", self.on_quit)
        menu.append(quit_item)
        menu.show_all()
        self.ind.set_menu(menu)

    def on_profile(self, item, name):
        if not item.get_active() or name == self.profiles.active:
            return
        self.profiles.reload()
        stored = self.profiles.get(name)
        self.profiles.active = name
        self.profiles.save()
        if stored is not None and self.path:
            self.write(stored, keys=self.profiles.get_keys(name), key_colors=self.profiles.get_colors(name))

    def on_lights(self, _item):
        if self.settings is None:
            return
        self.profiles.reload()
        if self.settings.effect == EFFECT_OFF:
            self.write(lights_on(self.settings, self.profiles))
        else:
            self.write(lights_off(self.settings, self.profiles))

    def on_quit(self, _item):
        """Quit everything: close the window too (it finishes any pending write), then the menu."""
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            bus.call_sync(APP_ID, APP_PATH, "org.gtk.Actions", "Activate",
                          GLib.Variant("(sava{sv})", ("quit", [], {})), None, Gio.DBusCallFlags.NO_AUTO_START,
                          2000, None)
        except GLib.Error:
            pass  # the window isn't open
        Gtk.main_quit()

    def on_open(self, _item):
        subprocess.Popen([sys.executable, "-m", "keyden"], start_new_session=True)


def main():
    # Owning a bus name makes a second copy exit instead of adding a second icon.
    def lost(*_):
        Gtk.main_quit()

    def acquired(*_):
        Tray()

    Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE, None, acquired, lost)
    Gtk.main()


if __name__ == "__main__":
    main()
