# PreviewPop

[![Release](https://img.shields.io/github/v/release/srvdevil/previewpop?style=flat-square)](https://github.com/srvdevil/previewpop/releases/latest)
[![CI](https://img.shields.io/github/actions/workflow/status/srvdevil/previewpop/ci.yml?style=flat-square&label=CI)](https://github.com/srvdevil/previewpop/actions)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg?style=flat-square)](LICENSE)

**macOS Quick Look for Linux.** Select any file in Nemo, press <kbd>Space</kbd>, and inspect it instantly in a clean floating window — without opening a heavy editor or browser. Press <kbd>Space</kbd> or <kbd>Esc</kbd> to close.

![PreviewPop previewing a Markdown file](docs/screenshot.png)

- **Instant Spacebar preview across all monitors & Nemo views:** Uses a user-local `org.nemo.Preview` D-Bus service override (zero `sudo`, `nemo-preview` untouched), opens directly over Nemo on the active monitor (`WM_TRANSIENT_FOR`), and resolves `file://`, `recent:///`, `trash:///`, `x-nemo-desktop:///`, `mtp://`, `smb://`, and `sftp://` URIs.
- **Rich native format support:**
  - **Images** (PNG, JPEG, WebP, SVG, BMP, TIFF, animated GIFs) with EXIF auto-orientation and smooth zoom (`+` / `-` / `0`).
  - **PDFs** rendered asynchronously page-by-page (`PgUp` / `PgDn`, zoom) via `pdftoppm`.
  - **Code & JSON** with native syntax highlighting and line numbers (`GtkSourceView 4`), plus pretty-printed JSON.
  - **Markdown** formatted cleanly with native Pango typography (zero WebKit2 bloat).
  - **CSV & TSV** in a sortable native table.
  - **Archives** (`.zip`, `.tar.*`, `.deb`, `.jar`, `.whl`) listed read-only without ever extracting files to disk.
  - **Audio & Video** GPU-accelerated inline playback (`glsinkbin`/`gtkglsink` + `pulsesink` + `ffprobe`) with video auto-play, seek bar, <kbd>Space</kbd> pause/resume, and <kbd>M</kbd> mute toggle.
  - **Folders & binary files** with clean item/metadata summaries.
- **Quick actions:** Copy image/text/selection (<kbd>Ctrl</kbd>+<kbd>C</kbd>), open in default app (<kbd>Enter</kbd>), browse sibling files in the same folder (<kbd>←</kbd> / <kbd>→</kbd>), toggle fullscreen (<kbd>F</kbd>), and one-click **Share** via [SharePop](https://github.com/srvdevil/sharepop) (<kbd>Ctrl</kbd>+<kbd>S</kbd>).
- **Instant open, lightweight footprint:** Stays pre-warmed in the background (`0%` idle CPU, ~69 MiB RSS) so even your first Spacebar press opens in ~25 ms — or pass `--oneshot` for strict `0 MiB` idle RAM. No Electron, no webview, no telemetry.
- **Light & dark themes.** Automatically follows your system GTK theme (or override with `--theme dark|light`).

## Requirements

- **Tested on:** Linux Mint 22.3 (Cinnamon, X11).
- Core: `python3`, `python3-gi`, `gir1.2-gtk-3.0`, `xdg-utils`, `file`.
- Optional (preinstalled on Linux Mint 22.3): `gir1.2-gtksource-4` (code syntax highlighting), `poppler-utils` (PDF pages), `gstreamer1.0-gtk3` & `ffmpeg` (inline media playback & metadata).
- *Note: Wayland and other desktop environments have not yet been verified.*

## Install

### Per user, from source (recommended — enables Spacebar in Nemo automatically)

```bash
git clone https://github.com/srvdevil/previewpop.git
cd previewpop
./install.sh
```

Want to try it via right-click (`Quick Preview`) and CLI first without overriding Nemo's Spacebar?

```bash
./install.sh --no-spacebar
```

### Debian, Ubuntu, Linux Mint (`.deb`)

Download `previewpop_1.0.7_all.deb` from the [Releases](../../releases/latest) page, then:

```bash
sudo apt install ./previewpop_1.0.7_all.deb
```

## Usage

| Key / Action | Result |
| :--- | :--- |
| <kbd>Space</kbd> in Nemo | Open PreviewPop (press again to close) |
| <kbd>Space</kbd> or <kbd>Esc</kbd> | Close preview |
| <kbd>Enter</kbd> / <kbd>Ctrl</kbd>+<kbd>O</kbd> | Open in default application and close |
| <kbd>←</kbd> / <kbd>→</kbd> | Preview previous / next item in folder |
| <kbd>PgUp</kbd> / <kbd>PgDn</kbd> | Previous / next page (PDFs) |
| <kbd>+</kbd> / <kbd>-</kbd> / <kbd>0</kbd> | Zoom in / out / fit (images & PDFs) |
| <kbd>Space</kbd> / <kbd>P</kbd> / <kbd>K</kbd> | Play / pause (audio & video; <kbd>Esc</kbd> closes) |
| <kbd>M</kbd> | Mute / unmute (audio & video) |
| <kbd>Ctrl</kbd>+<kbd>C</kbd> | Copy image, selected text, or file contents |
| <kbd>Ctrl</kbd>+<kbd>S</kbd> | Send file to Android phone via SharePop |
| <kbd>F</kbd> or <kbd>F11</kbd> | Toggle maximize |

From a terminal:

```bash
previewpop photo.jpg
previewpop --theme dark notes.md
previewpop --version
```

Optional theme preference can be saved in `~/.config/previewpop/config.json`:

```json
{"theme": "auto"}
```

## Uninstall & Rollback

```bash
./uninstall.sh          # restores default nemo-preview Spacebar, keeps ~/.config/previewpop
./uninstall.sh --purge  # also deletes ~/.config/previewpop
```

## Part of the Linux Pop Suite

Lightweight, privacy-first Linux productivity apps inspired by macOS and Windows:

- **[SharePop](https://github.com/srvdevil/sharepop)** — Quick Share for Linux (Android ↔ Linux file, link & text sharing)
- **[PastePop](https://github.com/srvdevil/pastepop)** — `Win+V` clipboard history popup for Linux
- **[SearchPop](https://github.com/srvdevil/searchpop)** — Mac-style `Super+Space` quick search for Linux
- **PreviewPop** — macOS Quick Look-style Spacebar file preview for Linux
- **[CursorPop](https://github.com/srvdevil/cursorpop)** — macOS-style Shake Mouse Pointer to Locate for Linux (X11)

## License

MIT
