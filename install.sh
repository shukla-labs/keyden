#!/usr/bin/env bash
# Install Keyden (settings for the EvoFox Ronin TKL-3 keyboard) for the current user.
#
#   ./install.sh                  install everything: missing libraries, the app, its menu entry and icon,
#                                 the device permission rule, and the top-bar menu at login
#   ./install.sh --no-autostart   don't start the top-bar menu at login
#   ./install.sh --no-rules       skip the device permission rule
#   ./install.sh --yes            don't ask before installing missing libraries
#   ./install.sh --uninstall      remove the app (profiles in ~/.config/keyden are kept;
#                                 add --no-rules to keep the device permission rule)
#
# Everything goes under ~/.local and ~/.config. sudo is used only for missing libraries and for the udev rule
# in /etc/udev/rules.d, and only when they're actually needed.

set -euo pipefail

APP_ID="io.github.shukla_labs.Keyden"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
APP_DIR="$DATA_HOME/keyden"
BIN_DIR="$HOME/.local/bin"
DESKTOP_FILE="$DATA_HOME/applications/$APP_ID.desktop"
ICON_FILE="$DATA_HOME/icons/hicolor/scalable/apps/$APP_ID.svg"
AUTOSTART_FILE="$CONFIG_HOME/autostart/$APP_ID.Tray.desktop"
RULE_NAME="70-keyden.rules"
RULE_DEST="/etc/udev/rules.d/$RULE_NAME"
RUNNING='^(/usr/bin/)?python3 -m keyden(\.tray)?$'

say()  { printf '%s\n' "$*"; }
warn() { printf 'Warning: %s\n' "$*" >&2; }
die()  { printf 'Error: %s\n' "$*" >&2; exit 1; }

autostart=1 rules=1 uninstall=0 assume_yes=0
for arg in "$@"; do
    case "$arg" in
        --autostart)    autostart=1 ;;  # the default; kept for older instructions
        --no-autostart) autostart=0 ;;
        --no-rules)     rules=0 ;;
        --yes|-y)       assume_yes=1 ;;
        --uninstall)    uninstall=1 ;;
        -h|--help)      sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) die "unknown option: $arg (try --help)" ;;
    esac
done

[ "$(id -u)" -ne 0 ] || die "run this as your normal user, not with sudo; it asks for sudo only when needed"

reload_rules() {
    sudo udevadm control --reload
    sudo udevadm trigger --subsystem-match=hidraw
}

stop_running() {
    pkill -f "$RUNNING" 2>/dev/null || true
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        pgrep -f "$RUNNING" >/dev/null || return 0
        sleep 0.2
    done
}

if [ "$uninstall" -eq 1 ]; then
    stop_running
    rm -rf "$APP_DIR"
    rm -f "$BIN_DIR/keyden" "$BIN_DIR/keyden-tray" "$DESKTOP_FILE" "$ICON_FILE" "$AUTOSTART_FILE"
    if [ "$rules" -eq 1 ] && [ -f "$RULE_DEST" ]; then
        say "Removing the device permission rule (needs sudo)…"
        sudo rm -f "$RULE_DEST" && reload_rules
    fi
    command -v update-desktop-database >/dev/null && update-desktop-database -q "$DATA_HOME/applications" || true
    say "Removed. Your profiles are still in $CONFIG_HOME/keyden (delete that folder to remove them too)."
    exit 0
fi

# --- libraries ----------------------------------------------------------------

PKG_CMD=()
os_ids="$(. /etc/os-release 2>/dev/null && echo " ${ID:-} ${ID_LIKE:-} ")"
case "$os_ids" in
    *" debian "*|*" ubuntu "*)
        PKG_CMD=(sudo apt-get install -y python3 python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-gtk-3.0
                 gir1.2-ayatanaappindicator3-0.1 upower) ;;
    *" fedora "*|*" rhel "*)
        PKG_CMD=(sudo dnf install -y python3 python3-gobject gtk4 libadwaita gtk3 libayatana-appindicator-gtk3 upower) ;;
    *" arch "*)
        PKG_CMD=(sudo pacman -S --needed --noconfirm python python-gobject gtk4 libadwaita gtk3 libayatana-appindicator
                 upower) ;;
    *" suse "*|*" opensuse "*)
        PKG_CMD=(sudo zypper --non-interactive install python3 python3-gobject gtk4 libadwaita typelib-1_0-Gtk-3_0
                 typelib-1_0-AyatanaAppIndicator3-0_1 upower) ;;
esac

have_app_libs() {
    python3 - 2>/dev/null <<'EOF'
import sys
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw
sys.exit(0 if (Adw.get_major_version(), Adw.get_minor_version()) >= (1, 5) else 1)
EOF
}

have_menu_libs() {
    python3 -c 'import gi; gi.require_version("Gtk", "3.0"); gi.require_version("AyatanaAppIndicator3", "0.1"); from gi.repository import AyatanaAppIndicator3' 2>/dev/null
}

install_libs() {
    if [ "${#PKG_CMD[@]}" -eq 0 ]; then
        return 1
    fi
    say "Missing libraries. This installs them:"
    say "  ${PKG_CMD[*]}"
    if [ "$assume_yes" -eq 0 ] && [ -t 0 ]; then  # no terminal to ask in: go ahead
        read -r -p "Install them now? [Y/n] " answer
        case "$answer" in [nN]*) return 1 ;; esac
    fi
    "${PKG_CMD[@]}"
}

command -v python3 >/dev/null || install_libs || die "python3 not found; install Python 3 and run this again"

if ! have_app_libs || ! have_menu_libs; then
    install_libs || true
fi
have_app_libs || die "GTK 4 / libadwaita 1.5+ for Python is needed.${PKG_CMD[*]:+ Install it with:
  ${PKG_CMD[*]}}"
menu_ok=1
have_menu_libs || { menu_ok=0; warn "the top-bar menu needs Ayatana AppIndicator (GTK 3); the app works without it"; }

# --- app files ----------------------------------------------------------------

stop_running  # so nothing keeps running the old copy
say "Installing to $APP_DIR…"
rm -rf "$APP_DIR"
mkdir -p "$APP_DIR" "$BIN_DIR" "$(dirname "$DESKTOP_FILE")" "$(dirname "$ICON_FILE")"
tar -C "$SRC" --exclude='__pycache__' --exclude='*.pyc' -cf - keyden "$RULE_NAME" | tar -C "$APP_DIR" -xf -

for name in keyden keyden-tray; do
    module="keyden"
    [ "$name" = keyden-tray ] && module="keyden.tray"
    cat > "$BIN_DIR/$name" <<EOF
#!/bin/sh
PYTHONSAFEPATH=1 PYTHONPATH="$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m $module "\$@"
EOF
    chmod 755 "$BIN_DIR/$name"
done

PYTHONPATH="$APP_DIR" python3 -c 'from keyden import device, keymap, macros, profiles, protocol' \
    || die "the installed copy doesn't load; please report this"

install -m 644 "$SRC/data/$APP_ID.svg" "$ICON_FILE"
sed "s|^Exec=.*|Exec=$BIN_DIR/keyden|" "$SRC/data/$APP_ID.desktop" > "$DESKTOP_FILE"
command -v update-desktop-database >/dev/null && update-desktop-database -q "$(dirname "$DESKTOP_FILE")" || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true

if [ "$autostart" -eq 1 ] && [ "$menu_ok" -eq 1 ]; then
    mkdir -p "$(dirname "$AUTOSTART_FILE")"
    cat > "$AUTOSTART_FILE" <<EOF
[Desktop Entry]
Type=Application
Name=Keyden menu
Comment=Top-bar menu for Keyden: profiles, lights and battery
Exec=$BIN_DIR/keyden-tray
Icon=$APP_ID
NoDisplay=true
X-GNOME-Autostart-enabled=true
EOF
    say "The top-bar menu will start when you log in."
else
    rm -f "$AUTOSTART_FILE"
fi

# --- device permission --------------------------------------------------------

if [ "$rules" -eq 1 ]; then
    if [ -f "$RULE_DEST" ] && cmp -s "$SRC/$RULE_NAME" "$RULE_DEST"; then
        say "Device permission rule already installed."
    else
        say "Installing the device permission rule to $RULE_DEST (needs sudo)."
        say "It lets the logged-in user reach only the keyboard receiver's settings channel."
        sudo install -m 644 "$SRC/$RULE_NAME" "$RULE_DEST"
        reload_rules
    fi
else
    say "Skipped the device permission rule. The app will show the command to run if it's needed."
fi

# --- start --------------------------------------------------------------------

if [ "$menu_ok" -eq 1 ] && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    setsid "$BIN_DIR/keyden-tray" >/dev/null 2>&1 < /dev/null &
    say "Started the top-bar menu."
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) warn "$BIN_DIR is not on your PATH; the menu entry works, but to run it from a terminal add it to PATH" ;;
esac

say "Done. Open \"Keyden\" from your apps, or run: keyden"
