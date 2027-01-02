#!/usr/bin/env python3
"""Automated unit, security, CLI, D-Bus XML, and install/uninstall lifecycle tests for PreviewPop."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from previewpop_lib import DBUS_NAME, DBUS_PATH, VERSION
from previewpop_lib import inspect_file as insp


class InspectFileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="previewpop-test-")

    def tearDown(self) -> None:
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, rel: str, content: bytes | str) -> str:
        path = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        mode = "wb" if isinstance(content, bytes) else "w"
        with open(path, mode) as fh:
            fh.write(content)
        return path

    def test_uri_to_path(self) -> None:
        from unittest import mock

        p = self._write("hello world.txt", "hi")
        self.assertEqual(insp.uri_to_path("file://" + p.replace(" ", "%20")), p)
        self.assertEqual(insp.uri_to_path("file://localhost" + p.replace(" ", "%20")), p)
        self.assertEqual(insp.uri_to_path(p), p)
        self.assertIsNone(insp.uri_to_path("https://example.com/file.png"))
        self.assertIsNone(insp.uri_to_path("file://remote-host/etc/passwd"))
        self.assertIsNone(insp.uri_to_path(""))

        # GVfs / Nemo virtual URIs (recent:///, trash:///, x-nemo-desktop:///) resolve safely
        with mock.patch.object(insp, "_resolve_gvfs_uri", return_value=p) as m_gvfs:
            self.assertEqual(insp.uri_to_path("recent:///abc123"), p)
            self.assertEqual(insp.uri_to_path("trash:///deleted.txt"), p)
            self.assertEqual(insp.uri_to_path("x-nemo-desktop:///note.md"), p)
            self.assertEqual(m_gvfs.call_count, 3)
        # Non-GVfs web URIs never invoke GVfs resolver
        with mock.patch.object(insp, "_resolve_gvfs_uri") as m_gvfs2:
            self.assertIsNone(insp.uri_to_path("https://example.com/a.png"))
            m_gvfs2.assert_not_called()

    def test_classify_common_types(self) -> None:
        self.assertEqual(insp.classify_file(self._write("a.py", "print(1)\n")).kind, "code")
        self.assertEqual(insp.classify_file(self._write("README.md", "# Title\n")).kind, "markdown")
        self.assertEqual(insp.classify_file(self._write("data.csv", "a,b\n1,2\n")).kind, "csv")
        self.assertEqual(insp.classify_file(self._write("cfg.json", '{"x":1}')).kind, "json")
        self.assertEqual(insp.classify_file(self._write("photo.png", b"\x89PNG\r\n")).kind, "image")
        self.assertEqual(insp.classify_file(self._write("doc.pdf", b"%PDF-1.4")).kind, "pdf")
        self.assertEqual(insp.classify_file(self._write("clip.mp4", b"\x00\x00\x00")).kind, "video")
        self.assertEqual(insp.classify_file(self._write("song.mp3", b"ID3")).kind, "audio")
        self.assertEqual(insp.classify_file(self._write("raw.bin", b"\x00\x01\x02\x03")).kind, "binary")
        self.assertEqual(insp.classify_file(self.tmp).kind, "folder")

    def test_read_text_bounded_truncates_safely(self) -> None:
        p = self._write("big.log", "A" * 2048)
        text, truncated, total = insp.read_text_bounded(p, max_bytes=1024)
        self.assertTrue(truncated)
        self.assertEqual(len(text), 1024)
        self.assertEqual(total, 2048)

    def test_load_json_pretty_and_malformed(self) -> None:
        p1 = self._write("ok.json", '{"b":1,"a":2}')
        text, trunc, fmt = insp.load_json_preview(p1)
        self.assertFalse(trunc)
        self.assertTrue(fmt)
        self.assertIn('\n  "b": 1', text)

        p2 = self._write("bad.json", "{broken")
        text2, trunc2, fmt2 = insp.load_json_preview(p2)
        self.assertFalse(trunc2)
        self.assertFalse(fmt2)
        self.assertEqual(text2, "{broken")

    def test_load_csv_preview(self) -> None:
        p = self._write("table.csv", "name,score\nalice,95\nbob,88\n")
        headers, rows, trunc = insp.load_csv_preview(p, max_rows=10)
        self.assertEqual(headers, ["name", "score"])
        self.assertEqual(rows, [["alice", "95"], ["bob", "88"]])
        self.assertFalse(trunc)

    def test_archive_listing_never_extracts(self) -> None:
        zpath = os.path.join(self.tmp, "evil.zip")
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("../../outside.txt", "should never be written")
            zf.writestr("dir/inner.txt", "hello")
        rows, count, total_sz, trunc = insp.list_archive_contents(zpath)
        self.assertEqual(count, 2)
        self.assertGreater(total_sz, 0)
        self.assertFalse(trunc)
        self.assertEqual([r[0] for r in rows], ["../../outside.txt", "dir/inner.txt"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "outside.txt")))

        tpath = os.path.join(self.tmp, "sample.tar.gz")
        src_file = self._write("item.txt", "tar content")
        with tarfile.open(tpath, "w:gz") as tf:
            tf.add(src_file, arcname="item.txt")
        trows, tcount, _, ttrunc = insp.list_archive_contents(tpath)
        self.assertEqual(tcount, 1)
        self.assertFalse(ttrunc)
        self.assertEqual(trows[0][0], "item.txt")

    def test_folder_and_siblings_listing(self) -> None:
        os.makedirs(os.path.join(self.tmp, "alpha_dir"))
        f1 = self._write("beta.txt", "123")
        self._write(".hidden.txt", "secret")
        rows, fcount, dcount, total_b, trunc = insp.list_folder_contents(self.tmp)
        self.assertEqual(dcount, 1)
        self.assertEqual(fcount, 2)
        self.assertEqual(total_b, 9)
        self.assertFalse(trunc)
        self.assertEqual(rows[0][0], "alpha_dir")

        sibs = insp.list_sibling_files(f1)
        names = [os.path.basename(s) for s in sibs]
        self.assertEqual(names, ["alpha_dir", "beta.txt"])

    def test_markdown_blocks(self) -> None:
        md = "# Heading\n\n- item one\n> quote\n```py\nprint(1)\n```\n---\nParagraph"
        blocks = insp.parse_markdown_blocks(md)
        types = [b[0] for b in blocks]
        self.assertEqual(types, ["h1", "blank", "bullet", "quote", "code", "hr", "para"])

    def test_cli_version_and_dbus_xml(self) -> None:
        exe = os.path.join(SRC, "previewpop")
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True, check=True)
        self.assertEqual(proc.stdout.strip(), f"PreviewPop {VERSION}")

        # Verify NEMO_PREVIEW_XML is valid XML and matches org.nemo.Preview contract
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("previewpop_main", exe)
        spec = importlib.util.spec_from_loader("previewpop_main", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        root = ElementTree.fromstring(mod.NEMO_PREVIEW_XML)
        iface = root.find("interface")
        self.assertIsNotNone(iface)
        self.assertEqual(iface.get("name"), DBUS_NAME)
        methods = {m.get("name") for m in iface.findall("method")}
        self.assertEqual(methods, {"ShowFile", "Close"})
        self.assertEqual(DBUS_PATH, "/org/nemo/Preview")

    def test_isolated_install_and_uninstall_preserves_config(self) -> None:
        fake_home = tempfile.mkdtemp(prefix="previewpop-home-")
        try:
            env = dict(os.environ)
            env["HOME"] = fake_home
            env["XDG_BIN_HOME"] = os.path.join(fake_home, ".local/bin")
            env["XDG_LIB_HOME"] = os.path.join(fake_home, ".local/lib")
            env["XDG_CONFIG_HOME"] = os.path.join(fake_home, ".config")
            env["XDG_DATA_HOME"] = os.path.join(fake_home, ".local/share")

            subprocess.run([os.path.join(ROOT, "install.sh"), "--no-deps"], env=env, check=True, capture_output=True)
            installed_bin = os.path.join(fake_home, ".local/bin/previewpop")
            dbus_file = os.path.join(fake_home, ".local/share/dbus-1/services/org.nemo.Preview.service")
            self.assertTrue(os.path.isfile(installed_bin))
            self.assertTrue(os.path.isfile(dbus_file))
            with open(dbus_file, encoding="utf-8") as fh:
                self.assertIn(installed_bin, fh.read())

            ver = subprocess.run([installed_bin, "--version"], env=env, capture_output=True, text=True, check=True)
            self.assertEqual(ver.stdout.strip(), f"PreviewPop {VERSION}")

            # Create user config and confirm uninstall without --purge preserves it
            cfg_dir = os.path.join(fake_home, ".config/previewpop")
            os.makedirs(cfg_dir, exist_ok=True)
            cfg_file = os.path.join(cfg_dir, "config.json")
            with open(cfg_file, "w", encoding="utf-8") as fh:
                json.dump({"theme": "dark"}, fh)

            subprocess.run([os.path.join(ROOT, "uninstall.sh")], env=env, check=True, capture_output=True)
            self.assertFalse(os.path.exists(installed_bin))
            self.assertFalse(os.path.exists(dbus_file))
            self.assertTrue(os.path.isfile(cfg_file))

            # Uninstall with --purge removes saved config too
            subprocess.run([os.path.join(ROOT, "uninstall.sh"), "--purge"], env=env, check=True, capture_output=True)
            self.assertFalse(os.path.exists(cfg_dir))
        finally:
            import shutil
            shutil.rmtree(fake_home, ignore_errors=True)

    def test_video_viewer_defers_gst_start_until_attached_to_window(self) -> None:
        from types import SimpleNamespace
        from unittest import mock

        import gi
        from gi import repository as gi_repo

        from previewpop_lib import viewers

        clip = self._write("clip.mp4", b"\x00\x00\x00\x18ftypmp42")
        summary = insp.classify_file(clip)

        class FakeWindow:
            pass

        class FakeWidget:
            def __init__(self, *_a: object, **_kw: object) -> None:
                self.toplevel: object = self
                self.label = ""

            def get_toplevel(self) -> object:
                return self.toplevel

            def set_border_width(self, *_a: object) -> None:
                pass

            def set_hexpand(self, *_a: object) -> None:
                pass

            def set_vexpand(self, *_a: object) -> None:
                pass

            def set_size_request(self, *_a: object) -> None:
                pass

            def pack_start(self, *_a: object) -> None:
                pass

            def pack_end(self, *_a: object) -> None:
                pass

            def set_draw_value(self, *_a: object) -> None:
                pass

            def set_valign(self, *_a: object) -> None:
                pass

            def set_halign(self, *_a: object) -> None:
                pass

            def set_markup(self, *_a: object) -> None:
                pass

            def set_ellipsize(self, *_a: object) -> None:
                pass

            def get_style_context(self) -> FakeWidget:
                return self

            def add_class(self, *_a: object) -> None:
                pass

            def connect(self, *_a: object) -> int:
                return 1

            def set_label(self, txt: str) -> None:
                self.label = txt

            def set_can_focus(self, *_a: object) -> None:
                pass

            def set_tooltip_text(self, *_a: object) -> None:
                pass

        class FakeBus:
            def __init__(self) -> None:
                self.watches = 0
                self.connected = False

            def add_signal_watch(self) -> None:
                self.watches += 1

            def connect(self, _sig: str, _cb: object) -> int:
                self.connected = True
                return 7

            def disconnect(self, _hid: int) -> None:
                self.connected = False

            def remove_signal_watch(self) -> None:
                self.watches -= 1

        class FakePlaybin:
            def __init__(self) -> None:
                self.props: dict[str, object] = {}
                self.states: list[object] = []
                self.bus = FakeBus()

            def set_property(self, k: str, v: object) -> None:
                self.props[k] = v

            def set_state(self, st: object) -> None:
                self.states.append(st)

            def get_bus(self) -> FakeBus:
                return self.bus

        class FakeSink:
            def __init__(self, widget: FakeWidget | None) -> None:
                self._widget = widget
                self.props: dict[str, object] = {}

            def set_property(self, k: str, v: object) -> None:
                self.props[k] = v

            def get_property(self, name: str) -> object:
                return self._widget if name == "widget" else None

        fake_gtk = mock.MagicMock()
        fake_gtk.Window = FakeWindow
        fake_gtk.Box.side_effect = lambda *_a, **_kw: FakeWidget()
        fake_gtk.Button.side_effect = lambda *_a, **_kw: FakeWidget()
        fake_gtk.Label.side_effect = lambda *_a, **_kw: FakeWidget()
        fake_gtk.Scale.new_with_range.side_effect = lambda *_a, **_kw: FakeWidget()
        fake_gtk.Image.new_from_icon_name.side_effect = lambda *_a, **_kw: FakeWidget()

        playbin = FakePlaybin()
        video_widget = FakeWidget()
        sink = FakeSink(video_widget)

        def make_fake_gst(make_fn: object) -> SimpleNamespace:
            return SimpleNamespace(
                init=lambda *_a: None,
                ElementFactory=SimpleNamespace(make=make_fn),
                State=SimpleNamespace(NULL="NULL", PAUSED="PAUSED", PLAYING="PLAYING"),
                Format=SimpleNamespace(TIME="TIME"),
                SeekFlags=SimpleNamespace(FLUSH=1, KEY_UNIT=2),
                SECOND=1_000_000_000,
            )

        fake_gst = make_fake_gst(lambda factory, _name: playbin if factory == "playbin" else sink)

        with (
            mock.patch.object(viewers, "Gtk", fake_gtk),
            mock.patch.object(viewers, "probe_media", return_value={"duration": 5.0, "resolution": "1920×1080"}),
            mock.patch.object(viewers.GLib, "timeout_add", return_value=42),
            mock.patch.object(viewers.GLib, "source_remove"),
            mock.patch.object(gi, "require_version"),
            mock.patch.dict(sys.modules, {"gi.repository.Gst": fake_gst}),
            mock.patch.object(gi_repo, "Gst", fake_gst, create=True),
        ):
            res = viewers.build_media_viewer(summary)
            # Must NOT start GStreamer before widget is inside a Gtk.Window
            self.assertEqual(playbin.states, [])
            self.assertIsNotNone(res.on_attach_fn)

            # Still must NOT start if toplevel is not a Gtk.Window
            res.on_attach_fn()
            self.assertEqual(playbin.states, [])

            # Once attached to a Gtk.Window, on_attach_fn auto-plays video inline
            video_widget.toplevel = FakeWindow()
            res.on_attach_fn()
            self.assertEqual(playbin.states, [fake_gst.State.PLAYING])
            self.assertEqual(playbin.bus.watches, 1)

            # Space / toggle pauses and resumes playback; M toggles mute
            self.assertIsNotNone(res.media_toggle_fn)
            res.media_toggle_fn()
            self.assertEqual(playbin.states[-1], fake_gst.State.PAUSED)
            res.media_toggle_fn()
            self.assertEqual(playbin.states[-1], fake_gst.State.PLAYING)
            self.assertIsNotNone(res.mute_toggle_fn)
            res.mute_toggle_fn()
            self.assertTrue(playbin.props["mute"])
            res.mute_toggle_fn()
            self.assertFalse(playbin.props["mute"])

            # Cleanup tears down pipeline and bus watch
            res.cleanup()
            self.assertEqual(playbin.states[-1], fake_gst.State.NULL)
            self.assertEqual(playbin.bus.watches, 0)

        # Fallback: if gtksink widget is unavailable, pipeline must not run standalone
        playbin2 = FakePlaybin()
        sink_none = FakeSink(None)
        fake_gst2 = make_fake_gst(lambda factory, _name: playbin2 if factory == "playbin" else sink_none)
        with (
            mock.patch.object(viewers, "Gtk", fake_gtk),
            mock.patch.object(viewers, "probe_media", return_value={}),
            mock.patch.object(gi, "require_version"),
            mock.patch.dict(sys.modules, {"gi.repository.Gst": fake_gst2}),
            mock.patch.object(gi_repo, "Gst", fake_gst2, create=True),
        ):
            res2 = viewers.build_media_viewer(summary)
            self.assertIsNone(res2.on_attach_fn)
            self.assertIsNone(res2.media_toggle_fn)
            self.assertEqual(playbin2.states, [])

    def test_space_toggles_media_playback_and_esc_closes(self) -> None:
        from types import SimpleNamespace

        import gi

        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk

        from previewpop_lib.window import PreviewWindow

        toggles: list[str] = []
        closes: list[str] = []
        dummy_win = SimpleNamespace(
            current_viewer=SimpleNamespace(media_toggle_fn=lambda: toggles.append("toggle"), page_fn=None, zoom_fn=None),
            close_preview=lambda: closes.append("close"),
        )
        space_ev = SimpleNamespace(keyval=Gdk.KEY_space, state=0)
        esc_ev = SimpleNamespace(keyval=Gdk.KEY_Escape, state=0)

        # Media preview: Space pauses/resumes; Esc closes
        self.assertTrue(PreviewWindow._on_key_press(dummy_win, None, space_ev))
        self.assertEqual(toggles, ["toggle"])
        self.assertEqual(closes, [])

        self.assertTrue(PreviewWindow._on_key_press(dummy_win, None, esc_ev))
        self.assertEqual(closes, ["close"])

        # Non-media preview: Space still closes
        dummy_win.current_viewer = SimpleNamespace(media_toggle_fn=None, page_fn=None, zoom_fn=None)
        self.assertTrue(PreviewWindow._on_key_press(dummy_win, None, space_ev))
        self.assertEqual(closes, ["close", "close"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
