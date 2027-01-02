#!/usr/bin/env bash
# Remove PreviewPop for the current user and restore default nemo-preview Spacebar handling.
# Add --purge to also delete saved settings in ~/.config/previewpop.
set -u

BIN="${XDG_BIN_HOME:-$HOME/.local/bin}"
LIB="${XDG_LIB_HOME:-$HOME/.local/lib}/previewpop"
CONF_ROOT="${XDG_CONFIG_HOME:-$HOME/.config}"
CONF="$CONF_ROOT/previewpop"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"

pkill -f "previewpop --dbus" >/dev/null 2>&1 || true
rm -f "$BIN/previewpop" \
      "$DATA/applications/previewpop.desktop" \
      "$DATA/icons/hicolor/scalable/apps/previewpop.svg" \
      "$DATA/nemo/actions/previewpop.nemo_action" \
      "$DATA/dbus-1/services/org.nemo.Preview.service" \
      "$CONF_ROOT/autostart/previewpop.desktop"
rm -rf "$LIB"

if [ "${1:-}" = "--purge" ]; then
  rm -rf "$CONF"
  echo "PreviewPop and its saved settings removed."
else
  echo "PreviewPop removed. Saved settings (if any) are kept in $CONF (run with --purge to delete)."
fi
echo "Default Nemo Spacebar previewer (nemo-preview, if installed) is restored."
