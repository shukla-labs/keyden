"""Open the real window (or the tray) on a headless display and build every page and dialog.

Not a unit test (needs GTK, libadwaita and a display): CI runs it under xvfb on Ubuntu 24.04, the oldest
release Keyden supports, so a widget or call missing from its libadwaita fails the run.

    xvfb-run -a python3 tests/gui_smoke.py app
    xvfb-run -a python3 tests/gui_smoke.py tray
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()  # never touch real profiles
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from keyden import device  # noqa: E402

# No keyboard here, and nothing may be sent to one.
device.find_receiver_hidraw = lambda *a, **k: None
device.bluetooth_battery = lambda: None


def fail(msg):
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def smoke_app():
    from gi.repository import GLib

    from keyden import app as kapp
    from keyden import colors as kc
    from keyden import protocol as p

    kapp.ensure_tray = lambda: None
    kapp.Window.schedule_apply = lambda self: None
    kapp.Window._colors_changed = lambda self: None
    errors = []

    def run(win):
        try:
            # Disconnected, then pretend a keyboard answered so the controls switch on.
            win._on_probe((None, None, None, None, None), None)
            win._on_probe((None, None, device.BluetoothBattery(80, "EvoFox Ronin TKL-3"), None, None), None)
            settings = p.Settings()
            settings.effect = kapp.EFFECT_CUSTOM
            win._on_probe((Path("/dev/null"), settings, None, win.keys, kc.KeyColors()), None)
            win._on_probe(None, device.PermissionDenied("no access"))
            win._on_probe((Path("/dev/null"), settings, None, win.keys, kc.KeyColors()), None)
            for page in ("lighting", "buttons", "macros", "other"):
                win.stack.set_visible_child_name(page)
            win._on_macro_add()
            win._update_macro_controls()
            for open_dialog in (win._show_permission_help, win.on_reset):
                open_dialog()
                dlg = win.get_visible_dialog()
                if dlg is None:
                    errors.append(f"{open_dialog.__name__} opened no dialog")
                else:
                    dlg.force_close()
            print("window, pages and dialogs built")
        except Exception as e:  # report, then quit cleanly
            import traceback
            traceback.print_exc()
            errors.append(repr(e))
        win.get_application().quit()
        return False

    application = kapp.App()

    def on_activate(a):
        GLib.timeout_add(500, run, a.props.active_window)

    application.connect_after("activate", on_activate)
    application.run([])
    if errors:
        fail("; ".join(errors))


def smoke_tray():
    from keyden import tray  # first: it selects GTK 3

    from gi.repository import GLib, Gtk

    t = tray.Tray()
    t.build_menu()
    GLib.timeout_add(500, Gtk.main_quit)
    Gtk.main()
    print("tray built:", t.status_text())


if __name__ == "__main__":
    {"app": smoke_app, "tray": smoke_tray}[sys.argv[1]]()
