#!/usr/bin/env bash
# Build dist/keyden_<version>_all.deb. To test a rebuild of the same version: sudo apt install --reinstall <deb> Needs only dpkg-deb (no root, no debhelper).
#
# The package installs system-wide, the standard Debian way:
#   apt installs the missing libraries (Depends), the udev rule goes to /usr/lib/udev/rules.d and is applied
#   at once, and the top-bar menu starts at login for every user (/etc/xdg/autostart).

set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ID="io.github.shukla_labs.Keyden"
PKG="keyden"
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$SRC/keyden/__init__.py")"
[ -n "$VERSION" ] || { echo "no __version__ in keyden/__init__.py" >&2; exit 1; }
# A public contact: the GitHub noreply address, not a personal email. Override with DEB_MAINTAINER.
MAINTAINER="${DEB_MAINTAINER:-Saurabh Shukla <325736636+shukla-labs@users.noreply.github.com>}"

OUT="$SRC/dist"
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT

# --- files ----------------------------------------------------------------------
install -d "$ROOT/usr/lib/python3/dist-packages" "$ROOT/usr/bin" "$ROOT/usr/share/applications" \
    "$ROOT/usr/share/icons/hicolor/scalable/apps" "$ROOT/usr/lib/udev/rules.d" "$ROOT/etc/xdg/autostart" \
    "$ROOT/usr/share/doc/$PKG" "$ROOT/DEBIAN"
tar -C "$SRC" --exclude='__pycache__' --exclude='*.pyc' -cf - keyden \
    | tar -C "$ROOT/usr/lib/python3/dist-packages" -xf -
find "$ROOT/usr/lib/python3/dist-packages" -type d -exec chmod 755 {} + -o -type f -exec chmod 644 {} +

for name in keyden keyden-tray; do
    module="keyden"; [ "$name" = keyden-tray ] && module="keyden.tray"
    # PYTHONSAFEPATH: never load a keyden folder from the current directory (inherited by the app and
    # the menu when they start each other).
    printf '#!/bin/sh\nPYTHONSAFEPATH=1 exec /usr/bin/python3 -m %s "$@"\n' "$module" > "$ROOT/usr/bin/$name"
    chmod 755 "$ROOT/usr/bin/$name"
done

install -m 644 "$SRC/data/$APP_ID.desktop" "$ROOT/usr/share/applications/$APP_ID.desktop"
install -m 644 "$SRC/data/$APP_ID.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/$APP_ID.svg"
install -m 644 "$SRC/70-keyden.rules" "$ROOT/usr/lib/udev/rules.d/70-keyden.rules"
install -m 644 "$SRC/README.md" "$ROOT/usr/share/doc/$PKG/README.md"
cat > "$ROOT/etc/xdg/autostart/$APP_ID.Tray.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Keyden menu
Comment=Top-bar menu for Keyden: profiles, lights and battery
Exec=/usr/bin/keyden-tray
Icon=$APP_ID
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF
chmod 644 "$ROOT/etc/xdg/autostart/$APP_ID.Tray.desktop"
cat > "$ROOT/usr/share/doc/$PKG/copyright" <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: $PKG
Upstream-Contact: https://github.com/shukla-labs/keyden
Source: https://github.com/shukla-labs/keyden
Comment: Not affiliated with or endorsed by EvoFox / Amkette.

Files: *
Copyright: 2026 Saurabh Shukla
License: GPL-3.0-or-later
 This program is free software: you can redistribute it and/or modify it under the terms of the
 GNU General Public License as published by the Free Software Foundation, either version 3 of the
 License, or (at your option) any later version.
 .
 On Debian systems, the full text of the GNU General Public License version 3 can be found in
 /usr/share/common-licenses/GPL-3.
EOF
chmod 644 "$ROOT/usr/share/doc/$PKG/copyright"

# --- control --------------------------------------------------------------------
cat > "$ROOT/DEBIAN/control" <<EOF
Package: $PKG
Version: $VERSION
Architecture: all
Section: utils
Priority: optional
Maintainer: $MAINTAINER
Installed-Size: $(du -sk --exclude=DEBIAN "$ROOT" | cut -f1)
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1 (>= 1.5), gir1.2-gtk-3.0,
 gir1.2-ayatanaappindicator3-0.1, upower, udev
Recommends: gnome-shell-extension-appindicator
Description: Keyden, settings for the EvoFox Ronin TKL-3 keyboard
 Lighting, key remapping, macros, report rate and profiles for the
 EvoFox Ronin TKL-3 over its 2.4 GHz USB receiver, plus its battery level
 over Bluetooth. Includes a top-bar menu for switching profiles and turning
 the lights off and on.
 .
 Installs a udev rule that gives the logged-in user access to the
 receiver's settings channel only.
EOF

echo "/etc/xdg/autostart/$APP_ID.Tray.desktop" > "$ROOT/DEBIAN/conffiles"

cat > "$ROOT/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = configure ]; then
    # Apply the device rule now, so the app works without replugging the receiver or rebooting.
    if command -v udevadm >/dev/null 2>&1 && [ -d /run/udev ]; then
        udevadm control --reload || true
        udevadm trigger --subsystem-match=hidraw --action=change || true
    fi
    if command -v py3compile >/dev/null 2>&1; then
        py3compile -p keyden || true
    fi
fi
EOF

cat > "$ROOT/DEBIAN/prerm" <<'EOF'
#!/bin/sh
set -e
if command -v py3clean >/dev/null 2>&1; then
    py3clean -p keyden || true
fi
EOF

cat > "$ROOT/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if [ "$1" = remove ] || [ "$1" = purge ]; then
    if command -v udevadm >/dev/null 2>&1 && [ -d /run/udev ]; then
        udevadm control --reload || true
        udevadm trigger --subsystem-match=hidraw --action=change || true
    fi
fi
EOF
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/prerm" "$ROOT/DEBIAN/postrm"

mkdir -p "$OUT"
DEB="$OUT/${PKG}_${VERSION}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$ROOT" "$DEB" >/dev/null
echo "$DEB"
