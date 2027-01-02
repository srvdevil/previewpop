"""Native GTK 3 file viewers for PreviewPop.

Each viewer returns a ViewerResult containing a GTK widget, subtitle metadata,
optional zoom/page/copy/cleanup callbacks, and zero external webview bloat.
"""

from __future__ import annotations

import os
import re
import shutil
import tarfile
import tempfile
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib, Gtk, Pango

from previewpop_lib.inspect_file import (
    FileSummary,
    describe_binary,
    format_duration,
    format_mtime,
    human_size,
    list_archive_contents,
    list_folder_contents,
    load_csv_preview,
    load_json_preview,
    parse_markdown_blocks,
    pdf_page_count,
    probe_media,
    read_text_bounded,
    render_pdf_page,
)


@dataclass
class ViewerResult:
    widget: Gtk.Widget
    subtitle: str
    copy_fn: Callable[[Gtk.Clipboard], str | None] | None = None
    zoom_fn: Callable[[float | None], None] | None = None
    page_fn: Callable[[int], None] | None = None
    media_toggle_fn: Callable[[], None] | None = None
    mute_toggle_fn: Callable[[], None] | None = None
    on_attach_fn: Callable[[], None] | None = None
    cleanup_fns: list[Callable[[], None]] = field(default_factory=list)
    supports_zoom: bool = False
    supports_pages: bool = False

    def cleanup(self) -> None:
        for fn in self.cleanup_fns:
            try:
                fn()
            except (OSError, GLib.Error, RuntimeError):
                continue


def _scrolled(child: Gtk.Widget) -> Gtk.ScrolledWindow:
    sc = Gtk.ScrolledWindow()
    sc.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    sc.add(child)
    return sc


def _banner(text: str) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=0)
    lbl.get_style_context().add_class("pp-banner")
    return lbl


def _fit_size(w: int, h: int, max_w: int, max_h: int) -> tuple[int, int]:
    if w <= 0 or h <= 0:
        return max(1, max_w), max(1, max_h)
    scale = min(max_w / w, max_h / h, 1.0)
    return max(1, int(w * scale)), max(1, int(h * scale))


def build_image_viewer(summary: FileSummary, on_subtitle: Callable[[str], None] | None = None) -> ViewerResult:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    img_widget = Gtk.Image()
    img_widget.set_halign(Gtk.Align.CENTER)
    img_widget.set_valign(Gtk.Align.CENTER)
    sc = _scrolled(img_widget)
    box.pack_start(sc, True, True, 0)

    state: dict[str, object] = {"pixbuf": None, "zoom": 1.0, "fit": True, "anim": False, "alive": True}
    ext_lbl = summary.ext.lstrip(".").upper() or "Image"
    initial_sub = f"{ext_lbl} · {human_size(summary.size)}"

    def render_scaled() -> None:
        if not state["alive"] or state["anim"] or state["pixbuf"] is None:
            return
        pb: GdkPixbuf.Pixbuf = state["pixbuf"]  # type: ignore[assignment]
        w, h = pb.get_width(), pb.get_height()
        if state["fit"]:
            alloc = sc.get_allocation()
            avail_w = max(480, alloc.width - 24)
            avail_h = max(360, alloc.height - 24)
            tw, th = _fit_size(w, h, avail_w, avail_h)
        else:
            z = float(state["zoom"])  # type: ignore[arg-type]
            tw, th = max(16, int(w * z)), max(16, int(h * z))
        if tw == w and th == h:
            img_widget.set_from_pixbuf(pb)
        else:
            scaled = pb.scale_simple(tw, th, GdkPixbuf.InterpType.BILINEAR)
            img_widget.set_from_pixbuf(scaled)

    def load_worker() -> None:
        try:
            if summary.ext in (".gif", ".webp", ".avif"):
                anim = GdkPixbuf.PixbufAnimation.new_from_file(summary.path)
                if not state["alive"]:
                    return
                if not anim.is_static_image():
                    pb = anim.get_static_image()
                    sub = f"{pb.get_width()}×{pb.get_height()} · Animated · {human_size(summary.size)}"

                    def apply_anim() -> bool:
                        if not state["alive"]:
                            return False
                        state["anim"] = True
                        state["pixbuf"] = pb
                        img_widget.set_from_animation(anim)
                        if on_subtitle is not None:
                            on_subtitle(sub)
                        return False

                    GLib.idle_add(apply_anim)
                    return
                pb = anim.get_static_image()
            else:
                pb = GdkPixbuf.Pixbuf.new_from_file(summary.path)
            if not state["alive"]:
                return
            pb = pb.apply_embedded_orientation() or pb
            sub = f"{pb.get_width()}×{pb.get_height()} · {ext_lbl} · {human_size(summary.size)}"

            def apply_static() -> bool:
                if not state["alive"]:
                    return False
                state["pixbuf"] = pb
                if on_subtitle is not None:
                    on_subtitle(sub)
                render_scaled()
                return False

            GLib.idle_add(apply_static)
        except (GLib.Error, OSError, ValueError) as exc:
            err_msg = f"Could not render image: {exc}"

            def apply_err() -> bool:
                if not state["alive"]:
                    return False
                if on_subtitle is not None:
                    on_subtitle(err_msg)
                return False

            GLib.idle_add(apply_err)

    def on_zoom(delta: float | None) -> None:
        if state["anim"] or state["pixbuf"] is None:
            return
        if delta is None:
            state["fit"] = True
            state["zoom"] = 1.0
        else:
            if state["fit"]:
                pb: GdkPixbuf.Pixbuf = state["pixbuf"]  # type: ignore[assignment]
                alloc = sc.get_allocation()
                tw, _ = _fit_size(pb.get_width(), pb.get_height(), max(480, alloc.width - 24), max(360, alloc.height - 24))
                state["zoom"] = max(0.1, tw / max(1, pb.get_width()))
                state["fit"] = False
            state["zoom"] = min(5.0, max(0.1, float(state["zoom"]) * delta))  # type: ignore[arg-type]
        render_scaled()

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        pb = state.get("pixbuf")
        if pb is not None:
            clipboard.set_image(pb)  # type: ignore[arg-type]
            clipboard.store()
            return "Image copied to clipboard"
        return None

    def cleanup() -> None:
        state["alive"] = False

    threading.Thread(target=load_worker, daemon=True).start()

    return ViewerResult(
        widget=box,
        subtitle=initial_sub,
        copy_fn=on_copy,
        zoom_fn=on_zoom,
        cleanup_fns=[cleanup],
        supports_zoom=summary.ext not in (".gif",),
    )


def build_pdf_viewer(summary: FileSummary, on_subtitle: Callable[[str], None]) -> ViewerResult:
    total_pages = pdf_page_count(summary.path)
    tmpdir = tempfile.mkdtemp(prefix="previewpop-pdf-")
    os.chmod(tmpdir, 0o700)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    img_widget = Gtk.Image()
    img_widget.set_halign(Gtk.Align.CENTER)
    img_widget.set_valign(Gtk.Align.CENTER)
    sc = _scrolled(img_widget)
    box.pack_start(sc, True, True, 0)

    bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    bar.get_style_context().add_class("pp-subbar")
    prev_btn = Gtk.Button(label="◀ Previous")
    next_btn = Gtk.Button(label="Next ▶")
    page_lbl = Gtk.Label(label=f"Page 1 of {total_pages}")
    page_lbl.set_hexpand(True)
    bar.pack_start(prev_btn, False, False, 0)
    bar.pack_start(page_lbl, True, True, 0)
    bar.pack_start(next_btn, False, False, 0)
    if total_pages > 1:
        box.pack_end(bar, False, False, 0)

    state: dict[str, object] = {
        "page": 1,
        "zoom": 1.0,
        "fit": True,
        "pixbuf": None,
        "gen": 0,
        "alive": True,
    }

    def draw_current() -> None:
        pb = state["pixbuf"]
        if pb is None:
            return
        w, h = pb.get_width(), pb.get_height()  # type: ignore[attr-defined]
        if state["fit"]:
            alloc = sc.get_allocation()
            avail_w = max(560, alloc.width - 28)
            avail_h = max(460, alloc.height - 28)
            tw, th = _fit_size(w, h, avail_w, avail_h)
        else:
            z = float(state["zoom"])  # type: ignore[arg-type]
            tw, th = max(32, int(w * z)), max(32, int(h * z))
        if tw == w and th == h:
            img_widget.set_from_pixbuf(pb)  # type: ignore[arg-type]
        else:
            img_widget.set_from_pixbuf(pb.scale_simple(tw, th, GdkPixbuf.InterpType.BILINEAR))  # type: ignore[attr-defined]

    def load_page(page_num: int) -> None:
        page_num = max(1, min(total_pages, page_num))
        state["page"] = page_num
        state["gen"] = int(state["gen"]) + 1  # type: ignore[arg-type]
        gen = state["gen"]
        prev_btn.set_sensitive(page_num > 1)
        next_btn.set_sensitive(page_num < total_pages)
        page_lbl.set_text(f"Page {page_num} of {total_pages}  ·  Rendering…")
        on_subtitle(f"PDF · Page {page_num}/{total_pages} · {human_size(summary.size)}")

        def worker() -> None:
            prefix = os.path.join(tmpdir, f"page-{page_num}")
            png = prefix + ".png"
            if not os.path.isfile(png):
                png = render_pdf_page(summary.path, page_num, prefix, dpi=150) or ""
            if not state["alive"] or state["gen"] != gen:
                return
            if not png:
                GLib.idle_add(lambda: (page_lbl.set_text("Could not render PDF page (pdftoppm failed)"), False)[1])
                return
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file(png)
            except (GLib.Error, OSError):
                return

            def apply_ui() -> bool:
                if not state["alive"] or state["gen"] != gen:
                    return False
                state["pixbuf"] = pb
                page_lbl.set_text(f"Page {page_num} of {total_pages}")
                draw_current()
                return False

            GLib.idle_add(apply_ui)

        threading.Thread(target=worker, daemon=True).start()

    def on_page(delta: int) -> None:
        load_page(int(state["page"]) + delta)  # type: ignore[arg-type]

    def on_zoom(delta: float | None) -> None:
        if delta is None:
            state["fit"] = True
            state["zoom"] = 1.0
        else:
            state["fit"] = False
            state["zoom"] = min(3.0, max(0.3, float(state["zoom"]) * delta))  # type: ignore[arg-type]
        draw_current()

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        pb = state.get("pixbuf")
        if pb is not None:
            clipboard.set_image(pb)  # type: ignore[arg-type]
            clipboard.store()
            return f"PDF page {state['page']} copied as image"
        return None

    def cleanup() -> None:
        state["alive"] = False
        shutil.rmtree(tmpdir, ignore_errors=True)

    prev_btn.connect("clicked", lambda *_: on_page(-1))
    next_btn.connect("clicked", lambda *_: on_page(1))
    GLib.idle_add(lambda: (load_page(1), False)[1])

    return ViewerResult(
        widget=box,
        subtitle=f"PDF · Page 1/{total_pages} · {human_size(summary.size)}",
        copy_fn=on_copy,
        zoom_fn=on_zoom,
        page_fn=on_page,
        cleanup_fns=[cleanup],
        supports_zoom=True,
        supports_pages=total_pages > 1,
    )


def build_code_viewer(summary: FileSummary, dark_mode: bool, pretty_json: bool = False) -> ViewerResult:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    try:
        if pretty_json:
            text, truncated, formatted = load_json_preview(summary.path)
            total = summary.size
        else:
            text, truncated, total = read_text_bounded(summary.path)
            formatted = False
    except OSError as exc:
        return build_error_viewer(summary, f"Could not read file: {exc}")

    if truncated:
        box.pack_start(_banner(f"Showing first {human_size(len(text.encode('utf-8')))} of {human_size(total)}"), False, False, 0)

    line_count = text.count("\n") + (1 if text else 0)
    lang_label = "JSON (formatted)" if formatted else (summary.ext.lstrip(".").upper() or "Text")

    view: Gtk.TextView
    try:
        gi.require_version("GtkSource", "4")
        from gi.repository import GtkSource

        buf = GtkSource.Buffer()
        lm = GtkSource.LanguageManager.get_default()
        lang = lm.guess_language(summary.name, summary.mime)
        if lang is not None:
            buf.set_language(lang)
            lang_label = lang.get_name()
        sm = GtkSource.StyleSchemeManager.get_default()
        preferred = ("oblivion", "solarized-dark", "cobalt") if dark_mode else ("solarized-light", "classic", "tango")
        for scheme_id in preferred:
            scheme = sm.get_scheme(scheme_id)
            if scheme is not None:
                buf.set_style_scheme(scheme)
                break
        buf.set_text(text)
        sview = GtkSource.View.new_with_buffer(buf)
        sview.set_show_line_numbers(True)
        sview.set_highlight_current_line(False)
        view = sview
    except (ImportError, ValueError, GLib.Error):
        view = Gtk.TextView()
        view.get_buffer().set_text(text)

    view.set_editable(False)
    view.set_cursor_visible(False)
    view.set_wrap_mode(Gtk.WrapMode.NONE)
    view.set_left_margin(12)
    view.set_right_margin(12)
    view.set_top_margin(10)
    view.set_bottom_margin(10)
    view.get_style_context().add_class("pp-code")

    box.pack_start(_scrolled(view), True, True, 0)

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        buf = view.get_buffer()
        bounds = buf.get_selection_bounds()
        if bounds:
            selected = buf.get_text(bounds[0], bounds[1], True)
            clipboard.set_text(selected, -1)
            clipboard.store()
            return "Selected text copied"
        clipboard.set_text(text, -1)
        clipboard.store()
        return "File text copied to clipboard"

    return ViewerResult(
        widget=box,
        subtitle=f"{lang_label} · {line_count} lines · {human_size(summary.size)}",
        copy_fn=on_copy,
    )


def build_markdown_viewer(summary: FileSummary, dark_mode: bool) -> ViewerResult:
    try:
        text, truncated, total = read_text_bounded(summary.path)
    except OSError as exc:
        return build_error_viewer(summary, f"Could not read Markdown: {exc}")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    if truncated:
        box.pack_start(_banner(f"Showing first {human_size(len(text.encode('utf-8')))} of {human_size(total)}"), False, False, 0)

    tv = Gtk.TextView()
    tv.set_editable(False)
    tv.set_cursor_visible(False)
    tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    tv.set_left_margin(22)
    tv.set_right_margin(22)
    tv.set_top_margin(18)
    tv.set_bottom_margin(18)
    tv.get_style_context().add_class("pp-markdown")

    buf = tv.get_buffer()
    code_bg = "#2c2c2e" if dark_mode else "#eceef2"
    quote_fg = "#aeaeb2" if dark_mode else "#57606a"
    buf.create_tag("h1", weight=Pango.Weight.BOLD, scale=1.55, pixels_above_lines=10, pixels_below_lines=6)
    buf.create_tag("h2", weight=Pango.Weight.BOLD, scale=1.3, pixels_above_lines=10, pixels_below_lines=4)
    buf.create_tag("h3", weight=Pango.Weight.BOLD, scale=1.12, pixels_above_lines=8, pixels_below_lines=3)
    buf.create_tag("bold", weight=Pango.Weight.BOLD)
    buf.create_tag("italic", style=Pango.Style.ITALIC)
    buf.create_tag("inline_code", family="monospace", background=code_bg)
    buf.create_tag("code_block", family="monospace", background=code_bg, left_margin=16, right_margin=16, pixels_above_lines=4, pixels_below_lines=4)
    buf.create_tag("quote", style=Pango.Style.ITALIC, foreground=quote_fg, left_margin=18)
    buf.create_tag("bullet", left_margin=14, pixels_below_lines=2)
    buf.create_tag("hr", foreground=quote_fg)

    inline_rx = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*)")

    def insert_inline(line: str, base_tag: str | None = None) -> None:
        pos = 0
        for m in inline_rx.finditer(line):
            if m.start() > pos:
                chunk = line[pos:m.start()]
                if base_tag:
                    buf.insert_with_tags_by_name(buf.get_end_iter(), chunk, base_tag)
                else:
                    buf.insert(buf.get_end_iter(), chunk)
            tok = m.group(0)
            tags = [base_tag] if base_tag else []
            if tok.startswith("`"):
                buf.insert_with_tags_by_name(buf.get_end_iter(), tok[1:-1], *([*tags, "inline_code"]))
            elif tok.startswith("**"):
                buf.insert_with_tags_by_name(buf.get_end_iter(), tok[2:-2], *([*tags, "bold"]))
            else:
                buf.insert_with_tags_by_name(buf.get_end_iter(), tok[1:-1], *([*tags, "italic"]))
            pos = m.end()
        if pos < len(line):
            tail = line[pos:]
            if base_tag:
                buf.insert_with_tags_by_name(buf.get_end_iter(), tail, base_tag)
            else:
                buf.insert(buf.get_end_iter(), tail)

    for btype, content in parse_markdown_blocks(text):
        if btype == "blank":
            buf.insert(buf.get_end_iter(), "\n")
        elif btype in ("h1", "h2", "h3"):
            buf.insert_with_tags_by_name(buf.get_end_iter(), content + "\n", btype)
        elif btype == "code":
            buf.insert_with_tags_by_name(buf.get_end_iter(), content + "\n", "code_block")
        elif btype == "hr":
            buf.insert_with_tags_by_name(buf.get_end_iter(), "─" * 48 + "\n", "hr")
        elif btype == "quote":
            insert_inline(content + "\n", "quote")
        elif btype == "bullet":
            insert_inline(content + "\n", "bullet")
        else:
            insert_inline(content + "\n")

    box.pack_start(_scrolled(tv), True, True, 0)

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        bounds = buf.get_selection_bounds()
        if bounds:
            clipboard.set_text(buf.get_text(bounds[0], bounds[1], True), -1)
            clipboard.store()
            return "Selected text copied"
        clipboard.set_text(text, -1)
        clipboard.store()
        return "Markdown copied to clipboard"

    line_count = text.count("\n") + (1 if text else 0)
    return ViewerResult(
        widget=box,
        subtitle=f"Markdown · {line_count} lines · {human_size(summary.size)}",
        copy_fn=on_copy,
    )


def build_csv_viewer(summary: FileSummary) -> ViewerResult:
    try:
        headers, rows, truncated = load_csv_preview(summary.path)
    except OSError as exc:
        return build_error_viewer(summary, f"Could not read table: {exc}")

    if not headers:
        return build_error_viewer(summary, "Empty CSV/TSV file.")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    if truncated:
        box.pack_start(_banner(f"Showing first {len(rows)} rows"), False, False, 0)

    store = Gtk.ListStore(*([str] * len(headers)))
    for row in rows:
        store.append(row)

    tree = Gtk.TreeView(model=store)
    tree.set_grid_lines(Gtk.TreeViewGridLines.BOTH)
    for idx, title in enumerate(headers):
        renderer = Gtk.CellRendererText()
        renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        col = Gtk.TreeViewColumn(title or f"Col {idx + 1}", renderer, text=idx)
        col.set_resizable(True)
        col.set_max_width(280)
        col.set_sort_column_id(idx)
        tree.append_column(col)

    box.pack_start(_scrolled(tree), True, True, 0)

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        text, _, _ = read_text_bounded(summary.path)
        clipboard.set_text(text, -1)
        clipboard.store()
        return "Table data copied to clipboard"

    kind_name = "TSV" if summary.ext == ".tsv" else "CSV"
    return ViewerResult(
        widget=box,
        subtitle=f"{kind_name} · {len(rows)}{'+' if truncated else ''} rows × {len(headers)} cols · {human_size(summary.size)}",
        copy_fn=on_copy,
    )


def build_archive_viewer(summary: FileSummary) -> ViewerResult:
    try:
        rows, total_count, total_size, truncated = list_archive_contents(summary.path)
    except (OSError, zipfile.BadZipFile, tarfile.TarError, ValueError) as exc:
        return build_error_viewer(summary, f"Could not inspect archive: {exc}")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    if truncated:
        box.pack_start(_banner(f"Showing first {len(rows)} of {total_count} archive entries (read-only)"), False, False, 0)

    store = Gtk.ListStore(str, str, str)
    for name, size, kind in rows:
        store.append([name, "" if kind == "Folder" else human_size(size), kind])

    tree = Gtk.TreeView(model=store)
    for idx, (title, expand) in enumerate([("Path", True), ("Size", False), ("Type", False)]):
        renderer = Gtk.CellRendererText()
        if expand:
            renderer.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
        col = Gtk.TreeViewColumn(title, renderer, text=idx)
        col.set_resizable(True)
        col.set_expand(expand)
        tree.append_column(col)

    box.pack_start(_scrolled(tree), True, True, 0)

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        clipboard.set_text("\n".join(name for name, _, _ in rows), -1)
        clipboard.store()
        return "Archive file list copied"

    return ViewerResult(
        widget=box,
        subtitle=f"Archive · {total_count} items ({human_size(total_size)} uncompressed) · {human_size(summary.size)}",
        copy_fn=on_copy,
    )


def build_folder_viewer(summary: FileSummary) -> ViewerResult:
    try:
        rows, file_count, dir_count, total_bytes, truncated = list_folder_contents(summary.path)
    except OSError as exc:
        return build_error_viewer(summary, f"Could not inspect folder: {exc}")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    if truncated:
        box.pack_start(_banner(f"Showing first {len(rows)} items in folder"), False, False, 0)

    store = Gtk.ListStore(str, str, str, str)
    for name, size, kind, mtime in rows:
        store.append([name, kind, "" if kind == "Folder" else human_size(size), mtime])

    tree = Gtk.TreeView(model=store)
    for idx, (title, expand) in enumerate([("Name", True), ("Type", False), ("Size", False), ("Modified", False)]):
        renderer = Gtk.CellRendererText()
        if expand:
            renderer.set_property("ellipsize", Pango.EllipsizeMode.END)
        col = Gtk.TreeViewColumn(title, renderer, text=idx)
        col.set_resizable(True)
        col.set_expand(expand)
        tree.append_column(col)

    box.pack_start(_scrolled(tree), True, True, 0)

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        clipboard.set_text(summary.path, -1)
        clipboard.store()
        return "Folder path copied"

    parts = []
    if dir_count:
        parts.append(f"{dir_count} folder" + ("s" if dir_count != 1 else ""))
    if file_count:
        parts.append(f"{file_count} file" + ("s" if file_count != 1 else ""))
    count_str = ", ".join(parts) or "Empty folder"
    return ViewerResult(
        widget=box,
        subtitle=f"Folder · {count_str} · {human_size(total_bytes)}",
        copy_fn=on_copy,
    )


def build_media_viewer(
    summary: FileSummary,
    on_subtitle: Callable[[str], None] | None = None,
) -> ViewerResult:
    is_video = summary.kind == "video"

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.set_border_width(14)

    pipeline = None
    video_widget: Gtk.Widget | None = None
    bus = None
    eos_hid: list[int | None] = [None]
    tick_id: list[int | None] = [None]
    playing = [False]
    seeking = [False]
    started = [False]
    cleaned = [False]
    detail_lbl: Gtk.Label | None = None
    title_lbl: Gtk.Label | None = None

    try:
        gi.require_version("Gst", "1.0")
        from gi.repository import Gio, Gst

        Gst.init(None)
        playbin = Gst.ElementFactory.make("playbin", "player")
        if playbin is not None:
            playbin.set_property("uri", Gio.File.new_for_path(summary.path).get_uri())
            for audio_factory in ("pulsesink", "pipewiresink", "autoaudiosink"):
                asink = Gst.ElementFactory.make(audio_factory, "audiosink")
                if asink is not None:
                    playbin.set_property("audio-sink", asink)
                    break
            playbin.set_property("volume", 1.0)
            playbin.set_property("mute", False)
            if is_video:
                # Prefer GPU-accelerated OpenGL sink (glsinkbin + gtkglsink) to avoid
                # CPU readback/Cairo frame drops on 1080p/4K VA-API decoded streams.
                glbin = Gst.ElementFactory.make("glsinkbin", "videosink")
                glsink = Gst.ElementFactory.make("gtkglsink", "glvideosink")
                widget = glsink.get_property("widget") if (glbin is not None and glsink is not None) else None
                if glbin is not None and glsink is not None and widget is not None:
                    glbin.set_property("sink", glsink)
                    playbin.set_property("video-sink", glbin)
                    video_widget = widget
                else:
                    sink = Gst.ElementFactory.make("gtksink", "videosink")
                    widget = sink.get_property("widget") if sink is not None else None
                    if sink is not None and widget is not None:
                        playbin.set_property("video-sink", sink)
                        video_widget = widget
                if video_widget is not None:
                    video_widget.set_hexpand(True)
                    video_widget.set_vexpand(True)
                    video_widget.set_size_request(480, 320)
                    box.pack_start(video_widget, True, True, 0)
                    pipeline = playbin
            else:
                pipeline = playbin
    except (ImportError, ValueError, GLib.Error, RuntimeError):
        pipeline = None

    if not is_video or pipeline is None:
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.set_valign(Gtk.Align.CENTER)
        card.set_halign(Gtk.Align.CENTER)
        icon_name = "video-x-generic" if is_video else "audio-x-generic"
        card.pack_start(Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.DIALOG), False, False, 0)
        title_lbl = Gtk.Label()
        title_lbl.set_markup(f"<b><big>{GLib.markup_escape_text(summary.name)}</big></b>")
        title_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        card.pack_start(title_lbl, False, False, 0)
        detail_lbl = Gtk.Label(label=human_size(summary.size))
        detail_lbl.get_style_context().add_class("dim-label")
        card.pack_start(detail_lbl, False, False, 0)
        box.pack_start(card, True, True, 0)

    controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    play_btn = Gtk.Button(label="⏸ Pause" if (is_video and pipeline is not None) else "▶ Play")
    play_btn.set_can_focus(False)
    mute_btn = Gtk.Button(label="🔊")
    mute_btn.set_can_focus(False)
    mute_btn.set_tooltip_text("Mute / unmute (M)")
    muted = [False]
    scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100.0, 1.0)
    scale.set_can_focus(False)
    scale.set_draw_value(False)
    scale.set_hexpand(True)
    time_lbl = Gtk.Label(label="0:00 / --:--")
    time_lbl.get_style_context().add_class("dim-label")
    controls.pack_start(play_btn, False, False, 0)
    controls.pack_start(mute_btn, False, False, 0)
    controls.pack_start(scale, True, True, 0)
    controls.pack_start(time_lbl, False, False, 0)
    if pipeline is not None:
        box.pack_end(controls, False, False, 0)

    def on_eos(_bus: object, _msg: object) -> None:
        if pipeline is None or cleaned[0]:
            return
        from gi.repository import Gst

        playing[0] = False
        play_btn.set_label("▶ Play")
        pipeline.set_state(Gst.State.PAUSED)
        pipeline.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, 0)

    def start_media() -> None:
        nonlocal bus
        if pipeline is None or cleaned[0] or started[0]:
            return
        # gtksink spawns a standalone "Gtk+ Cairo renderer" window if transitioned to
        # READY/PAUSED before its widget is attached to a real Gtk.Window toplevel.
        if is_video and (video_widget is None or not isinstance(video_widget.get_toplevel(), Gtk.Window)):
            return
        from gi.repository import Gst

        started[0] = True
        bus = pipeline.get_bus()
        if bus is not None:
            bus.add_signal_watch()
            eos_hid[0] = bus.connect("message::eos", on_eos)
        tick_id[0] = GLib.timeout_add(300, update_position)
        if is_video:
            playing[0] = True
            play_btn.set_label("⏸ Pause")
            pipeline.set_state(Gst.State.PLAYING)
        else:
            pipeline.set_state(Gst.State.PAUSED)

    def toggle_play(*_args: object) -> None:
        if pipeline is None or cleaned[0]:
            return
        if not started[0]:
            start_media()
            if not started[0]:
                return
        from gi.repository import Gst

        if playing[0]:
            pipeline.set_state(Gst.State.PAUSED)
            playing[0] = False
            play_btn.set_label("▶ Play")
        else:
            pipeline.set_state(Gst.State.PLAYING)
            playing[0] = True
            play_btn.set_label("⏸ Pause")

    def on_seek(_scale: Gtk.Range) -> None:
        if pipeline is None or seeking[0] or not started[0] or cleaned[0]:
            return
        from gi.repository import Gst

        pos = int(scale.get_value() * Gst.SECOND)
        pipeline.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, pos)

    def update_position() -> bool:
        if pipeline is None or cleaned[0]:
            return False
        from gi.repository import Gst

        ok_p, pos = pipeline.query_position(Gst.Format.TIME)
        ok_d, dur = pipeline.query_duration(Gst.Format.TIME)
        if ok_d and dur > 0:
            dur_sec = dur / Gst.SECOND
            seeking[0] = True
            scale.set_range(0, max(1.0, dur_sec))
            if ok_p and pos >= 0:
                pos_sec = pos / Gst.SECOND
                scale.set_value(min(dur_sec, pos_sec))
                time_lbl.set_text(f"{format_duration(pos_sec)} / {format_duration(dur_sec)}")
            seeking[0] = False
        return True

    def cleanup() -> None:
        nonlocal bus
        cleaned[0] = True
        if tick_id[0] is not None:
            GLib.source_remove(tick_id[0])
            tick_id[0] = None
        if bus is not None:
            if eos_hid[0] is not None:
                bus.disconnect(eos_hid[0])
                eos_hid[0] = None
            bus.remove_signal_watch()
            bus = None
        if pipeline is not None:
            from gi.repository import Gst

            pipeline.set_state(Gst.State.NULL)

    def toggle_mute(*_args: object) -> None:
        if pipeline is None or cleaned[0]:
            return
        muted[0] = not muted[0]
        pipeline.set_property("mute", muted[0])
        mute_btn.set_label("🔇" if muted[0] else "🔊")

    play_btn.connect("clicked", toggle_play)
    mute_btn.connect("clicked", toggle_mute)
    scale.connect("value-changed", on_seek)

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        clipboard.set_text(summary.path, -1)
        clipboard.store()
        return "File path copied"

    def _probe_async() -> None:
        meta = probe_media(summary.path)
        if cleaned[0] or not meta:
            return
        dur_val = meta.get("duration")
        dur_str = format_duration(dur_val)
        res_str = str(meta.get("resolution") or "")

        def apply_meta() -> bool:
            if cleaned[0]:
                return False
            parts = ["Video" if is_video else "Audio"]
            if res_str:
                parts.append(res_str)
            if dur_str:
                parts.append(dur_str)
            parts.append(human_size(summary.size))
            if on_subtitle is not None:
                on_subtitle(" · ".join(parts))
            if dur_val and dur_val > 0 and time_lbl.get_text().endswith("--:--"):
                seeking[0] = True
                scale.set_range(0, max(1.0, float(dur_val)))
                time_lbl.set_text(f"0:00 / {dur_str}")
                seeking[0] = False
            if title_lbl is not None and meta.get("title"):
                title_lbl.set_markup(f"<b><big>{GLib.markup_escape_text(str(meta['title']))}</big></b>")
            if detail_lbl is not None:
                details = [
                    str(x)
                    for x in (
                        meta.get("artist"),
                        meta.get("album"),
                        res_str,
                        dur_str,
                        meta.get("video_codec"),
                        meta.get("audio_codec"),
                        meta.get("sample_rate"),
                    )
                    if x
                ]
                if details:
                    detail_lbl.set_text(" · ".join(details))
            return False

        GLib.idle_add(apply_meta)

    threading.Thread(target=_probe_async, daemon=True).start()

    return ViewerResult(
        widget=box,
        subtitle=f"{'Video' if is_video else 'Audio'} · {human_size(summary.size)}",
        copy_fn=on_copy,
        media_toggle_fn=toggle_play if pipeline is not None else None,
        mute_toggle_fn=toggle_mute if pipeline is not None else None,
        on_attach_fn=start_media if pipeline is not None else None,
        cleanup_fns=[cleanup],
    )


def build_binary_viewer(summary: FileSummary) -> ViewerResult:
    ftype = describe_binary(summary.path)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    box.set_valign(Gtk.Align.CENTER)
    box.set_halign(Gtk.Align.CENTER)
    box.set_border_width(28)

    box.pack_start(Gtk.Image.new_from_icon_name("text-x-generic", Gtk.IconSize.DIALOG), False, False, 0)
    title = Gtk.Label()
    title.set_markup(f"<b><big>{GLib.markup_escape_text(summary.name)}</big></b>")
    title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
    title.set_max_width_chars(52)
    box.pack_start(title, False, False, 0)

    desc = Gtk.Label(label=ftype)
    desc.set_line_wrap(True)
    desc.set_max_width_chars(56)
    desc.set_justify(Gtk.Justification.CENTER)
    desc.get_style_context().add_class("dim-label")
    box.pack_start(desc, False, False, 0)

    grid = Gtk.Grid(column_spacing=18, row_spacing=6)
    grid.set_halign(Gtk.Align.CENTER)
    rows = [
        ("Size", human_size(summary.size)),
        ("Modified", format_mtime(summary.mtime)),
        ("MIME", summary.mime),
        ("Permissions", summary.mode_str),
    ]
    if summary.is_symlink and summary.target:
        rows.append(("Symlink target", summary.target))
    for r_idx, (k, v) in enumerate(rows):
        kl = Gtk.Label(label=k, xalign=1)
        kl.get_style_context().add_class("dim-label")
        vl = Gtk.Label(label=v, xalign=0)
        vl.set_selectable(True)
        grid.attach(kl, 0, r_idx, 1, 1)
        grid.attach(vl, 1, r_idx, 1, 1)
    box.pack_start(grid, False, False, 0)

    def on_copy(clipboard: Gtk.Clipboard) -> str | None:
        clipboard.set_text(summary.path, -1)
        clipboard.store()
        return "File path copied"

    return ViewerResult(
        widget=box,
        subtitle=f"{summary.mime} · {human_size(summary.size)}",
        copy_fn=on_copy,
    )


def build_error_viewer(summary: FileSummary, message: str) -> ViewerResult:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    box.set_valign(Gtk.Align.CENTER)
    box.set_halign(Gtk.Align.CENTER)
    box.set_border_width(24)
    box.pack_start(Gtk.Image.new_from_icon_name("dialog-warning", Gtk.IconSize.DIALOG), False, False, 0)
    lbl = Gtk.Label(label=message)
    lbl.set_line_wrap(True)
    lbl.set_max_width_chars(54)
    box.pack_start(lbl, False, False, 0)
    return ViewerResult(widget=box, subtitle=human_size(summary.size))


def build_viewer(summary: FileSummary, dark_mode: bool, on_subtitle: Callable[[str], None]) -> ViewerResult:
    if summary.kind == "image":
        return build_image_viewer(summary, on_subtitle)
    if summary.kind == "pdf":
        return build_pdf_viewer(summary, on_subtitle)
    if summary.kind == "markdown":
        return build_markdown_viewer(summary, dark_mode)
    if summary.kind == "csv":
        return build_csv_viewer(summary)
    if summary.kind == "json":
        return build_code_viewer(summary, dark_mode, pretty_json=True)
    if summary.kind == "code":
        return build_code_viewer(summary, dark_mode, pretty_json=False)
    if summary.kind == "archive":
        return build_archive_viewer(summary)
    if summary.kind == "folder":
        return build_folder_viewer(summary)
    if summary.kind in ("video", "audio"):
        return build_media_viewer(summary, on_subtitle)
    return build_binary_viewer(summary)
