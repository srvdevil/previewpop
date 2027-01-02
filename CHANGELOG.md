# Changelog

All notable changes to PreviewPop will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.7] - 2027-01-02

### Changed / Performance
- **Instant first-time open via pre-warmed resident D-Bus daemon**: `previewpop --dbus` now stays pre-warmed in the background (0% idle CPU, pre-creating the hidden GTK window and GStreamer registry) and installs a login autostart entry (`~/.config/autostart/previewpop.desktop`) so even the very first Spacebar press opens in ~30–80 ms instead of ~1.5s cold start. Pass `--oneshot` for legacy zero-RAM exit-on-close mode.
- **Non-blocking sibling directory scan**: Scans folder siblings for `←`/`→` navigation in a background thread so large folders on external drives never delay window display.

## [1.0.6] - 2027-01-02

### Changed / Performance
- **Single-pass image decoding**: Skips `PixbufAnimation` for static image formats (`.png`, `.jpg`, `.bmp`, `.svg`, etc.), cutting PNG open time ~5× by eliminating redundant full-image decodes.
- **Non-blocking async media probing**: Runs `ffprobe` in a background thread instead of blocking video/audio window display (`~445 ms` saved per video open).
- **Warm 90-second D-Bus idle cache**: Keeps `previewpop --dbus` warm for 90 seconds after closing a preview so consecutive Spacebar previews open near-instantly without cold GTK 3 / GStreamer startup, then automatically exits back to `0 MiB` idle RAM.

## [1.0.5] - 2027-01-02

### Fixed
- **Multi-monitor placement (Nemo parent XID + active pointer monitor)**: PreviewPop now reads the `xid` sent by Nemo (`ShowFile`) via `GdkX11.X11Window.foreign_new_for_display`, binds `WM_TRANSIENT_FOR`, clamps window size to the active monitor workarea, and centers directly on the exact monitor where Nemo (or the mouse pointer) is located — fixing cases where PreviewPop opened off on the primary monitor instead of the monitor running Nemo.
- **Reliable Cinnamon/`muffin` focus raising**: Uses `GdkX11.x11_get_server_time()` instead of `Gdk.CURRENT_TIME` (`0`) so `muffin` raises and focuses PreviewPop immediately without `_NET_ACTIVE_WINDOW timestamp 0` warnings.

## [1.0.4] - 2027-01-02

### Fixed
- **Nemo Recent, Trash, Desktop & GVfs previews**: Resolved `recent:///`, `trash:///`, `x-nemo-desktop:///`, `mtp://`, `smb://`, and `sftp://` URIs via `Gio.File` (`get_path()` / `standard::target-uri`) so pressing Space works across all Nemo views, not only `file://` folders.
- **No hung background D-Bus daemon**: If `ShowFile` receives an unresolvable virtual URI (e.g. `computer:///`), `previewpop --dbus` now exits cleanly when no window is open instead of staying resident indefinitely.
- **Window focus raising**: Uses `deiconify()` + `present_with_time(Gdk.CURRENT_TIME)` so Cinnamon never buries PreviewPop behind Nemo.

## [1.0.3] - 2026-12-27

### Fixed
- **Smooth GPU-accelerated video playback**: Switched video rendering to prefer OpenGL (`glsinkbin` + `gtkglsink`) with automatic fallback to `gtksink`, eliminating CPU readback and QoS frame drops on 1080p/4K VA-API decoded videos.
- **Reliable audio output + mute control**: Explicitly configures `pulsesink` (falling back to `pipewiresink` / `autoaudiosink`) with `volume=1.0`, `mute=False`, and adds a `🔊`/`🔇` mute button (`M` shortcut) to the media control bar.

## [1.0.2] - 2026-12-27

### Changed
- **Video auto-play**: Videos now automatically start playing inline as soon as `PreviewPop` opens (once the `gtksink` widget is safely attached inside `PreviewWindow`).
- **Spacebar pause/resume for media**: Pressing `Space` while previewing a video or audio file now toggles pause/resume instead of closing the window (`Esc` closes immediately; `Space` still closes non-media previews).

## [1.0.1] - 2026-12-27

### Fixed
- **Inline video playback windowing (`gtksink`)**: Deferred GStreamer `playbin` state transition (`Gst.State.PAUSED`) until after the video widget is packed inside `PreviewWindow` and shown, with a `Gtk.Window` toplevel check — preventing `gtksink` from spawning a separate `"Gtk+ Cairo renderer"` floating window and leaving `PreviewPop` blank.
- **Video end-of-stream (EOS) handling**: Automatically resets Play/Pause button state and rewinds to `0:00` when short video/audio clips finish playing, and cleanly removes the bus signal watch on close.
- **Fallback safety**: If `gtksink` is unavailable or returns no widget, falls back to the metadata card instead of allowing `playbin` to spawn an external video window.
- **Local checkout import precedence**: Fixed `sys.path` lookup in `src/previewpop` so running from a source checkout always loads its matching `previewpop_lib`.

## [1.0.0] - 2026-12-25

### Added
- Initial release of PreviewPop: lightweight native GTK 3 Quick Look-style file previewer for Linux Mint Cinnamon (X11).
- Native Nemo Spacebar integration via user-local `org.nemo.Preview` D-Bus service override (zero `sudo`, instant rollback via `./uninstall.sh`).
- Native viewers for images (static + animated GIF + EXIF orientation + zoom), PDFs (async `pdftoppm` rendering + pagination + zoom), syntax-highlighted code (`GtkSourceView 4`), formatted Markdown (Pango), CSV/TSV tables, pretty-printed JSON, read-only archive inspection (`.zip`, `.tar.*`, `.deb`, `.jar`, `.whl`), inline audio/video playback (`GStreamer` + `ffprobe`), folders, and binary metadata cards.
- Quick actions: Copy (`Ctrl+C`), Open in default app (`Enter`), folder stepping (`←`/`→`), fullscreen (`F`), and SharePop integration (`Ctrl+S`).
- Light and dark theme auto-detection (`--theme auto|dark|light` and `~/.config/previewpop/config.json`).
- Automated unit, security, D-Bus contract, and isolated install/uninstall tests, plus `.deb` packaging and GitHub Actions CI.
