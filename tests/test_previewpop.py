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
        p = self._write("hello world.txt", "hi")
        self.assertEqual(insp.uri_to_path("file://" + p.replace(" ", "%20")), p)
        self.assertEqual(insp.uri_to_path("file://localhost" + p.replace(" ", "%20")), p)
        self.assertEqual(insp.uri_to_path(p), p)
        self.assertIsNone(insp.uri_to_path("https://example.com/file.png"))
        self.assertIsNone(insp.uri_to_path("file://remote-host/etc/passwd"))
        self.assertIsNone(insp.uri_to_path(""))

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
