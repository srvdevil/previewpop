#!/usr/bin/env bash
# Build build/previewpop_<version>_all.deb (needs dpkg-deb).
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
VERSION="$(python3 src/previewpop --version | awk '{print $2}')"
ROOT="build/previewpop_${VERSION}_all"
rm -rf "$ROOT"

install -d "$ROOT/DEBIAN" "$ROOT/usr/bin" "$ROOT/usr/lib/previewpop" \
           "$ROOT/usr/share/applications" "$ROOT/usr/share/doc/previewpop" \
           "$ROOT/usr/share/icons/hicolor/scalable/apps" "$ROOT/usr/share/nemo/actions" \
           "$ROOT/usr/share/previewpop"

install -m 755 src/previewpop "$ROOT/usr/bin/previewpop"
cp -a src/previewpop_lib "$ROOT/usr/lib/previewpop/"
rm -rf "$ROOT/usr/lib/previewpop/previewpop_lib/__pycache__"
install -m 644 data/previewpop.desktop "$ROOT/usr/share/applications/previewpop.desktop"
install -m 644 data/previewpop.nemo_action "$ROOT/usr/share/nemo/actions/previewpop.nemo_action"
install -m 644 data/previewpop.svg "$ROOT/usr/share/icons/hicolor/scalable/apps/previewpop.svg"
install -m 644 data/org.nemo.Preview.service.in "$ROOT/usr/share/previewpop/org.nemo.Preview.service.in"
install -m 644 LICENSE "$ROOT/usr/share/doc/previewpop/copyright"
install -m 644 README.md "$ROOT/usr/share/doc/previewpop/README.md"

cat > "$ROOT/DEBIAN/control" <<CTRL
Package: previewpop
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3, python3-gi, gir1.2-gtk-3.0, xdg-utils, file
Recommends: gir1.2-gtksource-4, poppler-utils, gstreamer1.0-gl, gstreamer1.0-gtk3, gstreamer1.0-plugins-good, ffmpeg
Installed-Size: $(du -sk "$ROOT/usr" | cut -f1)
Maintainer: PreviewPop contributors <noreply@github.com>
Homepage: https://github.com/srvdevil/previewpop
Description: macOS Quick Look-style file previewer for Linux
 Press Space in Nemo (or right-click -> Quick Preview) to instantly preview
 images, PDFs, syntax-highlighted code, Markdown, CSV/JSON, archives, folders,
 and audio/video in a lightweight native GTK 3 floating window.
 Zero idle RAM when closed; integrates with SharePop for one-click phone sharing.
CTRL

cat > "$ROOT/DEBIAN/postinst" <<'POST'
#!/bin/sh
set -e
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q /usr/share/icons/hicolor || true
echo "PreviewPop installed. Right-click files in Nemo -> Quick Preview, or run: previewpop FILE"
echo "To bind Spacebar in Nemo for your user (without replacing nemo-preview system-wide), run:"
echo "  mkdir -p ~/.local/share/dbus-1/services && sed 's|@EXEC@|/usr/bin/previewpop|' /usr/share/previewpop/org.nemo.Preview.service.in > ~/.local/share/dbus-1/services/org.nemo.Preview.service"
POST
chmod 755 "$ROOT/DEBIAN/postinst"

cat > "$ROOT/DEBIAN/prerm" <<'PRERM'
#!/bin/sh
set -e
if [ "$1" = "remove" ] || [ "$1" = "upgrade" ]; then
  pkill -f "/usr/bin/previewpop --dbus" >/dev/null 2>&1 || true
fi
PRERM
chmod 755 "$ROOT/DEBIAN/prerm"

dpkg-deb --root-owner-group --build "$ROOT" >/dev/null
echo "Built $ROOT.deb"
