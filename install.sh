#!/usr/bin/env bash
# PreviewPop installer (per user, no root needed except to install missing packages).
# Usage: ./install.sh                install + enable Spacebar preview in Nemo
#        ./install.sh --no-deps      skip package dependency check
#        ./install.sh --no-spacebar  install CLI/right-click without overriding Nemo Spacebar
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"
LIB="${XDG_LIB_HOME:-$HOME/.local/lib}/previewpop"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
APPS="$DATA/applications"
ICONS="$DATA/icons/hicolor/scalable/apps"
NEMO="$DATA/nemo/actions"
DBUS_DIR="$DATA/dbus-1/services"

NO_DEPS=0
NO_SPACEBAR=0
for arg in "$@"; do
  case "$arg" in
    --no-deps) NO_DEPS=1 ;;
    --no-spacebar) NO_SPACEBAR=1 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

if [ "$NO_DEPS" -eq 0 ]; then
  missing=()
  for c in python3 xdg-open; do
    command -v "$c" >/dev/null 2>&1 || missing+=("$c")
  done
  python3 -c 'import gi; gi.require_version("Gtk","3.0"); from gi.repository import Gtk' \
    >/dev/null 2>&1 || missing+=("python3-gi")
  if [ ${#missing[@]} -gt 0 ]; then
    echo "Missing: ${missing[*]}"
    if command -v apt-get >/dev/null; then
      echo "Installing with apt (your password may be asked)..."
      sudo apt-get install -y python3 python3-gi gir1.2-gtk-3.0 gir1.2-gtksource-4 \
        poppler-utils xdg-utils file
    elif command -v dnf >/dev/null; then
      sudo dnf install -y python3 python3-gobject gtk3 gtksourceview4 poppler-utils xdg-utils file
    elif command -v pacman >/dev/null; then
      sudo pacman -S --needed python python-gobject gtk3 gtksourceview4 poppler xdg-utils file
    else
      echo "Please install python3, GTK 3 bindings, GtkSourceView 4, poppler-utils, and xdg-utils." >&2
      exit 1
    fi
  fi
fi

mkdir -p "$BIN" "$LIB" "$APPS" "$ICONS" "$NEMO"
install -m 755 src/previewpop "$BIN/previewpop"
rm -rf "$LIB/previewpop_lib"
cp -a src/previewpop_lib "$LIB/"
install -m 644 data/previewpop.svg "$ICONS/previewpop.svg"
sed "s|^Exec=previewpop|Exec=$BIN/previewpop|" data/previewpop.desktop > "$APPS/previewpop.desktop"
sed "s|^Exec=previewpop|Exec=$BIN/previewpop|" data/previewpop.nemo_action > "$NEMO/previewpop.nemo_action"

if [ "$NO_SPACEBAR" -eq 0 ]; then
  mkdir -p "$DBUS_DIR"
  sed "s|@EXEC@|$BIN/previewpop|" data/org.nemo.Preview.service.in > "$DBUS_DIR/org.nemo.Preview.service"
  # Stop any idle nemo-preview instance so D-Bus activates PreviewPop on the next Spacebar press.
  pkill -x nemo-preview >/dev/null 2>&1 || true
fi

gtk-update-icon-cache -q "${ICONS%/scalable/apps}" 2>/dev/null || true

echo
echo "PreviewPop installed to $BIN/previewpop."
if [ "$NO_SPACEBAR" -eq 0 ]; then
  echo "Spacebar preview in Nemo is enabled (user-local D-Bus override; nemo-preview package untouched)."
  echo "Select any file in Nemo and press Space — press Space or Esc to close."
  echo "To restore nemo-preview anytime, run: ./uninstall.sh"
else
  echo "Right-click any file in Nemo -> Quick Preview, or run: previewpop FILE"
fi
