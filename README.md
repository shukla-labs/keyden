# Keyden

[![CI](https://github.com/shukla-labs/keyden/actions/workflows/ci.yml/badge.svg)](https://github.com/shukla-labs/keyden/actions/workflows/ci.yml)

Lighting, key remapping, macros and profiles for wireless gaming keyboards on Linux, in the spirit of Solaar.
A GTK4 / libadwaita app with a top-bar menu.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/lighting-dark.png">
  <img alt="Keyden's Light Setting page: a keyboard picture with each key glowing in a warm yellow gradient, the Custom effect, brightness and colour swatches" src="docs/screenshots/lighting-light.png">
</picture>

**Supported keyboards:** EvoFox Ronin TKL-3 (USB receiver `320f:5088`, and battery level over Bluetooth).

Many keyboards from other brands use the same EVision controller (USB vendor ID `320f`). If you have one,
open an issue with the output of `lsusb` and the keyboard's name: it may work with small changes, but only
the keyboard above has been tested.

| Connection | What works |
|---|---|
| USB receiver (2.4 GHz, `320f:5088`) | Lighting (effect, brightness, speed, direction, colour / rainbow, per-key colours for the Custom effect), button remapping (keyboard keys with modifiers, media keys, mouse buttons), report rate, Windows-key lock, WASD/arrow exchange, N-key rollover, profiles, reset to factory defaults |
| Bluetooth | Battery level (from UPower). Settings are not available over Bluetooth, the official app can't change them there either. |

Also: macros (record, edit, up to 8, all five release modes), Office keys, System keys (Power, Sleep, Wake up), Fire key.
The app reads the keys and key colours back from the keyboard when it connects, so it always shows what is really on it.
Not in the app: Windows/Mac mode (a key combination on the keyboard itself).
The receiver does not report the battery level (checked against the official Windows app, which doesn't show it either).

## Screenshots

**Button Settings:** remap any key to another key (with modifiers), a media key, a mouse button, a macro and more.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/buttons-dark.png">
  <img alt="Button Settings page: Caps Lock remapped to Left Ctrl, with the list of changed keys" src="docs/screenshots/buttons-light.png">
</picture>

**Macro Management:** record key sequences, edit delays, and save them to the keyboard.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/macros-dark.png">
  <img alt="Macro Management page showing a recorded macro called Copy line and its steps" src="docs/screenshots/macros-light.png">
</picture>

The screenshots are rendered from the real app by `tools/screenshots.py`.

## Install

Works on any Linux desktop with Python 3, PyGObject, GTK 4 and libadwaita 1.5+ (preinstalled on Ubuntu 24.04 and newer;
`install.sh` installs them if missing on Debian/Ubuntu, Fedora, Arch and openSUSE).

**Debian / Ubuntu:** download the .deb from the [latest release](https://github.com/shukla-labs/keyden/releases/latest)
and install it with `sudo apt install ./keyden_<version>_all.deb`. sudo is required (see below); without it apt
stops with "Permission denied ... are you root?" and installs nothing.

**Any distribution:** from the source folder, as your normal user (not with sudo; it asks for sudo only when needed):

```bash
./install.sh                 # everything: missing libraries (asks first), the app, menu entry, icon,
                             # device rule, and the top-bar menu at login
./install.sh --no-autostart  # same, without starting the top-bar menu at login
./install.sh --uninstall     # remove it again (profiles in ~/.config/keyden are kept)
```

**Why sudo:** Linux lets only root use USB devices like the receiver. The installer adds a udev rule,
`/etc/udev/rules.d/70-keyden.rules`, that gives the logged-in user access to the receiver's settings channel
(USB interface 1) and nothing else. If the rule is missing, the app says so and shows the one command that adds it.

The top-bar menu (switch profiles, lights off/on) needs Ayatana AppIndicator. On GNOME it also needs the
AppIndicator extension (on by default on Ubuntu); KDE shows it without anything extra.

To run from the source folder without installing: `python3 -m keyden` (window) and
`python3 -m keyden.tray` (menu).

## How it was made

Every command the app sends was either recorded from the official Windows app ("EvoFox Ronin Wireless v1.0",
24-07-2025) talking to the receiver, with the frames reproduced byte for byte (see `tests/`), or taken from the official
web app's code for this keyboard (reading the current keys and the per-key colours). Anything else is refused before it
reaches the keyboard. Profiles are stored on the computer (`~/.config/keyden/profiles.json`), as the official
apps do, and sent to the keyboard when selected.
Reset replays the official app's restore-defaults traffic verbatim.

## Licence

GPL-3.0-or-later, see [LICENSE](LICENSE). Keyden comes with no warranty: it only sends commands the official
apps send, but use it at your own risk.

Not affiliated with or endorsed by EvoFox / Amkette. Product names belong to their owners and are used only
to say which hardware Keyden works with.
