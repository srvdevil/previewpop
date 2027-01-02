"""PreviewPop GTK 3 floating Quick Look window with macOS-inspired polish."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from collections.abc import Callable

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from previewpop_lib.inspect_file import FileSummary, classify_file, list_sibling_files
from previewpop_lib.viewers import ViewerResult, build_error_viewer, build_viewer

CSS_DARK = b"""
window.previewpop-win {
    background-color: #1c1c1e;
    color: #f2f2f7;
}
.pp-header {
    background-color: #242426;
    border-bottom: 1px solid rgba(255, 255, 255, 0.10);
    padding: 8px 14px;
}
.pp-footer {
    background-color: #242426;
    border-top: 1px solid rgba(255, 255, 255, 0.09);
    padding: 6px 14px;
    font-size: 11px;
    color: #98989d;
}
.pp-banner {
    background-color: rgba(61, 139, 255, 0.16);
    color: #9ec5ff;
    padding: 6px 12px;
    font-size: 11px;
}
.pp-subbar {
    background-color: #242426;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    padding: 6px 12px;
}
.pp-action-btn {
    border-radius: 8px;
    padding: 4px 10px;
}
.pp-code, .pp-markdown {
    font-size: 11pt;
}
"""

CSS_LIGHT = b"""
window.previewpop-win {
    background-color: #f7f7f9;
    color: #1d1d1f;
}
.pp-header {
    background-color: #eceef2;
    border-bottom: 1px solid rgba(0, 0, 0, 0.09);
    padding: 8px 14px;
}
.pp-footer {
    background-color: #eceef2;
    border-top: 1px solid rgba(0, 0, 0, 0.08);
    padding: 6px 14px;
    font-size: 11px;
    color: #5c5c62;
}
.pp-banner {
    background-color: rgba(0, 112, 243, 0.12);
    color: #0051b3;
    padding: 6px 12px;
    font-size: 11px;
}
.pp-subbar {
    background-color: #eceef2;
    border-top: 1px solid rgba(0, 0, 0, 0.08);
    padding: 6px 12px;
}
.pp-action-btn {
    border-radius: 8px;
    padding: 4px 10px;
}
.pp-code, .pp-markdown {
    font-size: 11pt;
}
"""


def detect_dark_mode(theme_pref: str = "auto") -> bool:
    if theme_pref == "dark":
        return True
    if theme_pref == "light":
        return False
    settings = Gtk.Settings.get_default()
    if settings is None:
        return True
    if settings.get_property("gtk-application-prefer-dark-theme"):
        return True
    theme_name = (settings.get_property("gtk-theme-name") or "").lower()
    return "dark" in theme_name


def _apply_css(dark_mode: bool) -> None:
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS_DARK if dark_mode else CSS_LIGHT)
    screen = Gdk.Screen.get_default()
    if screen is not None:
        Gtk.StyleContext.add_provider_for_screen(
            screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )


def _open_default(path: str) -> None:
    subprocess.Popen(
        ["xdg-open", path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _share_via_sharepop(path: str) -> bool:
    exe = shutil.which("sharepop")
    if not exe:
        return False
    subprocess.Popen(
        [exe, "--send", path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True


class PreviewWindow(Gtk.Window):
    """Floating Quick Look preview window with keyboard navigation and quick actions."""

    def __init__(self, theme_pref: str = "auto", on_closed: Callable[[], None] | None = None) -> None:
        super().__init__(title="PreviewPop")
        self.dark_mode = detect_dark_mode(theme_pref)
        _apply_css(self.dark_mode)
        self.on_closed = on_closed
        self.current_path: str | None = None
        self.current_summary: FileSummary | None = None
        self.current_viewer: ViewerResult | None = None
        self.siblings: list[str] = []
        self.sibling_idx = 0
        self._sibling_gen = 0
        self.is_maximized_state = False
        self._toast_id: int | None = None
        self._has_sharepop = shutil.which("sharepop") is not None

        self.get_style_context().add_class("previewpop-win")
        self.set_default_size(920, 680)
        self.set_icon_name("previewpop")
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add(outer)

        # Top header bar with title/subtitle and quick actions
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        header.get_style_context().add_class("pp-header")

        nav_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        self.prev_btn = self._icon_btn("go-previous-symbolic", "Previous file (←)", lambda *_: self.step(-1))
        self.next_btn = self._icon_btn("go-next-symbolic", "Next file (→)", lambda *_: self.step(1))
        nav_box.pack_start(self.prev_btn, False, False, 0)
        nav_box.pack_start(self.next_btn, False, False, 0)
        header.pack_start(nav_box, False, False, 0)

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.title_lbl = Gtk.Label(xalign=0)
        self.title_lbl.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        self.sub_lbl = Gtk.Label(xalign=0)
        self.sub_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.sub_lbl.get_style_context().add_class("dim-label")
        title_box.pack_start(self.title_lbl, False, False, 0)
        title_box.pack_start(self.sub_lbl, False, False, 0)
        header.pack_start(title_box, True, True, 4)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.zoom_out_btn = self._icon_btn("zoom-out-symbolic", "Zoom out (-)", lambda *_: self._zoom(0.8))
        self.zoom_fit_btn = self._icon_btn("zoom-fit-best-symbolic", "Fit to window (0)", lambda *_: self._zoom(None))
        self.zoom_in_btn = self._icon_btn("zoom-in-symbolic", "Zoom in (+)", lambda *_: self._zoom(1.25))
        self.copy_btn = self._label_btn("Copy", "Copy content (Ctrl+C)", lambda *_: self.copy_current())
        self.share_btn = self._label_btn("Share", "Send with SharePop (Ctrl+S)", lambda *_: self.share_current())
        self.open_btn = self._label_btn("Open", "Open in default app (Enter)", lambda *_: self.open_current())
        self.open_btn.get_style_context().add_class("suggested-action")
        self.close_btn = self._icon_btn("window-close-symbolic", "Close (Space / Esc)", lambda *_: self.close_preview())

        for w in (self.zoom_out_btn, self.zoom_fit_btn, self.zoom_in_btn, self.copy_btn, self.share_btn, self.open_btn, self.close_btn):
            actions.pack_start(w, False, False, 0)
        header.pack_end(actions, False, False, 0)
        outer.pack_start(header, False, False, 0)

        self.content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        outer.pack_start(self.content_box, True, True, 0)

        # Subtle keyboard hint / toast footer
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer.get_style_context().add_class("pp-footer")
        self.footer_lbl = Gtk.Label(
            label="Space / Esc close  ·  Enter open  ·  ← → browse folder  ·  Ctrl+C copy  ·  F fullscreen",
            xalign=0,
        )
        self.footer_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        footer.pack_start(self.footer_lbl, True, True, 0)
        outer.pack_end(footer, False, False, 0)

        self.connect("key-press-event", self._on_key_press)
        self.connect("delete-event", self._on_delete)
        self.connect("window-state-event", self._on_window_state)

    @staticmethod
    def _icon_btn(icon_name: str, tooltip: str, cb: Callable[..., object]) -> Gtk.Button:
        btn = Gtk.Button.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON)
        btn.set_tooltip_text(tooltip)
        btn.get_style_context().add_class("pp-action-btn")
        btn.connect("clicked", cb)
        return btn

    @staticmethod
    def _label_btn(label: str, tooltip: str, cb: Callable[..., object]) -> Gtk.Button:
        btn = Gtk.Button(label=label)
        btn.set_tooltip_text(tooltip)
        btn.get_style_context().add_class("pp-action-btn")
        btn.connect("clicked", cb)
        return btn

    def show_toast(self, msg: str) -> None:
        if self._toast_id is not None:
            GLib.source_remove(self._toast_id)
        self.footer_lbl.set_text(msg)
        self._toast_id = GLib.timeout_add(2200, self._reset_footer)

    def _reset_footer(self) -> bool:
        self._toast_id = None
        hint = "Space / Esc close  ·  Enter open  ·  ← → browse folder  ·  Ctrl+C copy  ·  F fullscreen"
        if self.current_viewer and self.current_viewer.media_toggle_fn:
            hint = "Space play/pause  ·  M mute  ·  Esc close  ·  Enter open  ·  ← → browse  ·  F fullscreen"
        elif self.current_viewer and self.current_viewer.supports_pages:
            hint = "Space / Esc close  ·  PgUp/PgDn pages  ·  +/- zoom  ·  Enter open  ·  ← → browse"
        self.footer_lbl.set_text(hint)
        return False

    def _set_subtitle(self, text: str) -> None:
        self.sub_lbl.set_text(text)

    def _place_on_active_monitor(self, parent_xid: int = 0) -> None:
        """Center PreviewPop on the monitor containing the parent Nemo window (or pointer)."""
        disp = self.get_display()
        if disp is None:
            return

        foreign_parent = None
        target_mon = None
        if parent_xid > 0:
            try:
                gi.require_version("GdkX11", "3.0")
                from gi.repository import GdkX11

                foreign_parent = GdkX11.X11Window.foreign_new_for_display(disp, int(parent_xid))
                if foreign_parent is not None:
                    ok, ox, oy = foreign_parent.get_origin()
                    fw, fh = foreign_parent.get_width(), foreign_parent.get_height()
                    if ok and fw > 0 and fh > 0:
                        target_mon = disp.get_monitor_at_point(ox + fw // 2, oy + fh // 2)
            except (ImportError, ValueError, GLib.Error, RuntimeError):
                foreign_parent = None

        if target_mon is None:
            seat = disp.get_default_seat()
            ptr = seat.get_pointer() if seat is not None else None
            if ptr is not None:
                _scr, px, py = ptr.get_position()
                target_mon = disp.get_monitor_at_point(px, py)
        if target_mon is None:
            target_mon = disp.get_primary_monitor() or disp.get_monitor(0)
        if target_mon is None:
            return

        geo = target_mon.get_workarea()
        win_w = min(920, max(520, int(geo.width * 0.84)))
        win_h = min(680, max(420, int(geo.height * 0.84)))
        tx = geo.x + max(0, (geo.width - win_w) // 2)
        ty = geo.y + max(0, (geo.height - win_h) // 2)

        if not self.is_maximized_state:
            self.resize(win_w, win_h)
            self.move(tx, ty)

        gdk_win = self.get_window()
        if gdk_win is not None and foreign_parent is not None:
            try:
                gdk_win.set_transient_for(foreign_parent)
            except (GLib.Error, RuntimeError):
                pass

    def _raise_and_focus(self) -> None:
        self.deiconify()
        gdk_win = self.get_window()
        if gdk_win is not None:
            try:
                gi.require_version("GdkX11", "3.0")
                from gi.repository import GdkX11

                if isinstance(gdk_win, GdkX11.X11Window):
                    ts = GdkX11.x11_get_server_time(gdk_win)
                    self.present_with_time(ts)
                    return
            except (ImportError, ValueError, GLib.Error, RuntimeError):
                pass
        self.present()

    def load_path(self, path: str, refresh_siblings: bool = True, parent_xid: int = 0) -> None:
        abs_path = os.path.abspath(path)
        if self.current_viewer is not None:
            self.current_viewer.cleanup()
            self.current_viewer = None
        for child in self.content_box.get_children():
            self.content_box.remove(child)

        if refresh_siblings:
            self.siblings = [abs_path]
            self.sibling_idx = 0
            self._sibling_gen += 1
            gen = self._sibling_gen

            def scan_siblings() -> None:
                found = list_sibling_files(abs_path)
                try:
                    idx = found.index(abs_path)
                except ValueError:
                    idx = 0

                def apply_siblings() -> bool:
                    if self._sibling_gen != gen or self.current_path != abs_path:
                        return False
                    self.siblings = found
                    self.sibling_idx = idx
                    has_nav_now = len(self.siblings) > 1
                    self.prev_btn.set_sensitive(has_nav_now)
                    self.next_btn.set_sensitive(has_nav_now)
                    return False

                GLib.idle_add(apply_siblings)

            threading.Thread(target=scan_siblings, daemon=True).start()

        self.current_path = abs_path
        self.set_title(f"{os.path.basename(abs_path)} — PreviewPop")
        self.title_lbl.set_markup(f"<b>{GLib.markup_escape_text(os.path.basename(abs_path) or abs_path)}</b>")

        if not os.path.exists(abs_path):
            dummy = FileSummary(abs_path, os.path.basename(abs_path), "binary", "", 0, 0.0, "", False, False)
            viewer = build_error_viewer(dummy, f"File not found: {abs_path}")
            self.current_summary = dummy
        else:
            try:
                summary = classify_file(abs_path)
                self.current_summary = summary
                viewer = build_viewer(summary, self.dark_mode, self._set_subtitle)
            except (OSError, GLib.Error, ValueError, RuntimeError) as exc:
                dummy = FileSummary(abs_path, os.path.basename(abs_path), "binary", "", 0, 0.0, "", False, False)
                viewer = build_error_viewer(dummy, f"Could not inspect file: {exc}")
                self.current_summary = dummy

        self.current_viewer = viewer
        self.sub_lbl.set_text(viewer.subtitle)
        self.content_box.pack_start(viewer.widget, True, True, 0)

        has_nav = len(self.siblings) > 1
        self.prev_btn.set_sensitive(has_nav)
        self.next_btn.set_sensitive(has_nav)
        for zb in (self.zoom_out_btn, self.zoom_fit_btn, self.zoom_in_btn):
            zb.set_visible(viewer.supports_zoom)
        self.copy_btn.set_sensitive(viewer.copy_fn is not None)
        can_share = self._has_sharepop and self.current_summary is not None and not self.current_summary.is_dir and os.path.isfile(abs_path)
        self.share_btn.set_visible(can_share)
        self._reset_footer()

        was_visible = self.get_visible()
        if not was_visible:
            self._place_on_active_monitor(parent_xid=parent_xid)

        self.show_all()
        # Re-apply conditional visibility after show_all
        for zb in (self.zoom_out_btn, self.zoom_fit_btn, self.zoom_in_btn):
            zb.set_visible(viewer.supports_zoom)
        self.share_btn.set_visible(can_share)
        if not was_visible:
            self._place_on_active_monitor(parent_xid=parent_xid)
        self._raise_and_focus()
        if viewer.on_attach_fn is not None:
            viewer.on_attach_fn()

    def step(self, delta: int) -> None:
        if len(self.siblings) <= 1:
            return
        self.sibling_idx = (self.sibling_idx + delta) % len(self.siblings)
        self.load_path(self.siblings[self.sibling_idx], refresh_siblings=False)

    def _zoom(self, factor: float | None) -> None:
        if self.current_viewer and self.current_viewer.zoom_fn:
            self.current_viewer.zoom_fn(factor)

    def copy_current(self) -> None:
        if not self.current_viewer or not self.current_viewer.copy_fn:
            return
        cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        msg = self.current_viewer.copy_fn(cb)
        if msg:
            self.show_toast(msg)

    def share_current(self) -> None:
        if self.current_path and os.path.isfile(self.current_path):
            if _share_via_sharepop(self.current_path):
                self.show_toast("Opening SharePop…")
            else:
                self.show_toast("SharePop not installed")

    def open_current(self) -> None:
        if self.current_path:
            _open_default(self.current_path)
            self.close_preview()

    def close_preview(self) -> None:
        if self.current_viewer is not None:
            self.current_viewer.cleanup()
            self.current_viewer = None
        for child in self.content_box.get_children():
            self.content_box.remove(child)
        self.current_path = None
        self.hide()
        if self.on_closed:
            self.on_closed()

    def _on_delete(self, *_args: object) -> bool:
        self.close_preview()
        return True

    def _on_window_state(self, _win: Gtk.Widget, ev: Gdk.EventWindowState) -> None:
        self.is_maximized_state = bool(ev.new_window_state & Gdk.WindowState.MAXIMIZED)

    def _on_key_press(self, _win: Gtk.Widget, ev: Gdk.EventKey) -> bool:
        key = ev.keyval
        ctrl = bool(ev.state & Gdk.ModifierType.CONTROL_MASK)
        alt = bool(ev.state & Gdk.ModifierType.MOD1_MASK)

        if key == Gdk.KEY_Escape and not ctrl and not alt:
            self.close_preview()
            return True
        if key == Gdk.KEY_space and not ctrl and not alt:
            if self.current_viewer and self.current_viewer.media_toggle_fn:
                self.current_viewer.media_toggle_fn()
            else:
                self.close_preview()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not ctrl and not alt:
            self.open_current()
            return True
        if ctrl and key in (Gdk.KEY_c, Gdk.KEY_C):
            self.copy_current()
            return True
        if ctrl and key in (Gdk.KEY_s, Gdk.KEY_S):
            self.share_current()
            return True
        if ctrl and key in (Gdk.KEY_o, Gdk.KEY_O):
            self.open_current()
            return True
        if key in (Gdk.KEY_Left, Gdk.KEY_bracketleft) and not ctrl and not alt:
            self.step(-1)
            return True
        if key in (Gdk.KEY_Right, Gdk.KEY_bracketright) and not ctrl and not alt:
            self.step(1)
            return True
        if self.current_viewer and self.current_viewer.page_fn:
            if key == Gdk.KEY_Page_Up:
                self.current_viewer.page_fn(-1)
                return True
            if key == Gdk.KEY_Page_Down:
                self.current_viewer.page_fn(1)
                return True
        if self.current_viewer and self.current_viewer.zoom_fn:
            if key in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
                self._zoom(1.25)
                return True
            if key in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
                self._zoom(0.8)
                return True
            if key in (Gdk.KEY_0, Gdk.KEY_KP_0):
                self._zoom(None)
                return True
        if self.current_viewer and self.current_viewer.media_toggle_fn and key in (Gdk.KEY_p, Gdk.KEY_P, Gdk.KEY_k, Gdk.KEY_K) and not ctrl:
            self.current_viewer.media_toggle_fn()
            return True
        if self.current_viewer and self.current_viewer.mute_toggle_fn and key in (Gdk.KEY_m, Gdk.KEY_M) and not ctrl and not alt:
            self.current_viewer.mute_toggle_fn()
            return True
        if key in (Gdk.KEY_f, Gdk.KEY_F, Gdk.KEY_F11) and not ctrl and not alt:
            if self.is_maximized_state:
                self.unmaximize()
            else:
                self.maximize()
            return True
        return False
