"""Read-only file inspection, classification, and bounded preview data loaders.

All functions in this module are pure Python + safe bounded subprocesses so they
can be unit-tested headlessly without GTK or an X11 display.
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import mimetypes
import os
import re
import stat
import subprocess
import tarfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

MAX_TEXT_BYTES = 512 * 1024
MAX_CSV_ROWS = 500
MAX_CSV_COLS = 40
MAX_ARCHIVE_ENTRIES = 1000
MAX_FOLDER_ENTRIES = 500

IMAGE_EXTS = {
    ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg",
    ".tif", ".tiff", ".ico", ".avif", ".heic", ".ppm", ".pgm", ".pbm", ".xpm",
}
VIDEO_EXTS = {
    ".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".ogv", ".flv", ".wmv", ".ts",
}
AUDIO_EXTS = {
    ".mp3", ".flac", ".ogg", ".opus", ".wav", ".m4a", ".aac", ".wma", ".aiff",
}
MARKDOWN_EXTS = {".md", ".markdown", ".mdown", ".mkd"}
CSV_EXTS = {".csv", ".tsv"}
JSON_EXTS = {".json", ".jsonl", ".geojson"}
PDF_EXTS = {".pdf"}
ARCHIVE_EXTS = {".zip", ".tar", ".tgz", ".tbz2", ".txz", ".gz", ".bz2", ".xz", ".deb", ".jar", ".whl"}
CODE_EXTS = {
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".sh", ".bash", ".zsh",
    ".c", ".h", ".cpp", ".hpp", ".cc", ".rs", ".go", ".java", ".kt", ".rb", ".php",
    ".html", ".htm", ".css", ".scss", ".less", ".xml", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".conf", ".sql", ".lua", ".pl", ".r", ".swift", ".dart", ".vue",
    ".svelte", ".dockerfile", ".makefile", ".mk", ".cmake", ".diff", ".patch", ".txt",
    ".log", ".env", ".gitignore", ".desktop", ".service", ".nemo_action", ".rst", ".tex",
}
CODE_NAMES = {"makefile", "dockerfile", "cmakelists.txt", "license", "readme", "changelog", "procfile"}


@dataclass
class FileSummary:
    path: str
    name: str
    kind: str  # image, pdf, markdown, csv, json, code, archive, video, audio, folder, binary
    mime: str
    size: int
    mtime: float
    mode_str: str
    is_dir: bool
    is_symlink: bool
    target: str | None = None
    ext: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


GVFS_SCHEMES = {
    "recent",
    "trash",
    "x-nemo-desktop",
    "smb",
    "sftp",
    "mtp",
    "gphoto2",
    "dav",
    "davs",
    "afc",
    "google-drive",
}


def _resolve_gvfs_uri(uri: str) -> str | None:
    """Resolve Nemo/GVfs URIs (recent:///, trash:///, x-nemo-desktop:///, mtp://, smb://) to a local path."""
    try:
        from gi.repository import Gio, GLib
    except ImportError:
        return None
    try:
        gf = Gio.File.new_for_uri(uri)
        local = gf.get_path()
        if local:
            return os.path.abspath(local)
        info = gf.query_info("standard::target-uri", Gio.FileQueryInfoFlags.NONE, None)
        target = info.get_attribute_string("standard::target-uri") if info is not None else None
        if target:
            t_local = Gio.File.new_for_uri(target).get_path()
            if t_local:
                return os.path.abspath(t_local)
            if target.startswith("file://"):
                return uri_to_path(target)
    except (GLib.Error, OSError, ValueError):
        return None
    return None


def uri_to_path(uri_or_path: str) -> str | None:
    """Resolve a file:// URI, Nemo/GVfs URI, or local filesystem path to an absolute local path."""
    if not uri_or_path:
        return None
    s = uri_or_path.strip()
    if s.startswith("file://"):
        parsed = urlparse(s)
        if parsed.scheme != "file":
            return None
        if parsed.netloc and parsed.netloc not in ("", "localhost"):
            return None
        return os.path.abspath(unquote(parsed.path))
    if "://" in s:
        scheme = urlparse(s).scheme.lower()
        if scheme in GVFS_SCHEMES:
            return _resolve_gvfs_uri(s)
        return None
    return os.path.abspath(os.path.expanduser(s))


def human_size(n: int) -> str:
    val = float(max(0, n))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} {unit}" if unit == "B" else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{n} B"


def format_mtime(ts: float) -> str:
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "Unknown"


def format_duration(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return ""
    total = round(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _is_tar_name(name_lower: str) -> bool:
    return name_lower.endswith((".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz"))


def _looks_like_text(path: str, sample_size: int = 8192) -> bool:
    try:
        with open(path, "rb") as fh:
            chunk = fh.read(sample_size)
    except OSError:
        return False
    if not chunk:
        return True
    if b"\x00" in chunk:
        return False
    try:
        chunk.decode("utf-8")
        return True
    except UnicodeDecodeError:
        printable = sum(1 for b in chunk if b in (9, 10, 13) or 32 <= b <= 126 or b >= 160)
        return (printable / len(chunk)) > 0.85


def classify_file(path: str) -> FileSummary:
    """Inspect a path without modifying it and classify the best PreviewPop viewer."""
    abs_path = os.path.abspath(path)
    p = Path(abs_path)
    is_symlink = p.is_symlink()
    target = os.readlink(abs_path) if is_symlink else None
    st = os.stat(abs_path)
    is_dir = stat.S_ISDIR(st.st_mode)
    mode_str = stat.filemode(st.st_mode)
    name = p.name or abs_path
    ext = p.suffix.lower()
    name_lower = name.lower()

    if is_dir:
        return FileSummary(
            path=abs_path,
            name=name,
            kind="folder",
            mime="inode/directory",
            size=st.st_size,
            mtime=st.st_mtime,
            mode_str=mode_str,
            is_dir=True,
            is_symlink=is_symlink,
            target=target,
            ext="",
        )

    mime, _ = mimetypes.guess_type(abs_path)
    mime = mime or "application/octet-stream"

    if ext in PDF_EXTS or mime == "application/pdf":
        kind = "pdf"
    elif ext in IMAGE_EXTS or mime.startswith("image/"):
        kind = "image"
    elif ext in VIDEO_EXTS or mime.startswith("video/"):
        kind = "video"
    elif ext in AUDIO_EXTS or mime.startswith("audio/"):
        kind = "audio"
    elif ext in MARKDOWN_EXTS:
        kind = "markdown"
    elif ext in CSV_EXTS:
        kind = "csv"
    elif ext in JSON_EXTS or mime == "application/json":
        kind = "json"
    elif _is_tar_name(name_lower) or ext in (".zip", ".deb", ".jar", ".whl"):
        kind = "archive"
    elif ext in CODE_EXTS or name_lower in CODE_NAMES or mime.startswith("text/") or _looks_like_text(abs_path):
        kind = "code"
    else:
        kind = "binary"

    return FileSummary(
        path=abs_path,
        name=name,
        kind=kind,
        mime=mime,
        size=st.st_size,
        mtime=st.st_mtime,
        mode_str=mode_str,
        is_dir=False,
        is_symlink=is_symlink,
        target=target,
        ext=ext,
    )


def list_sibling_files(path: str, include_hidden: bool = False) -> list[str]:
    """Return sorted sibling entries in the same directory for Left/Right stepping."""
    abs_path = os.path.abspath(path)
    parent = os.path.dirname(abs_path)
    target_name = os.path.basename(abs_path)
    if not parent or not os.path.isdir(parent):
        return [abs_path]
    show_hidden = include_hidden or target_name.startswith(".")
    entries: list[tuple[int, str, str]] = []
    try:
        for entry in os.scandir(parent):
            if not show_hidden and entry.name.startswith("."):
                continue
            try:
                is_dir = entry.is_dir()
            except OSError:
                is_dir = False
            entries.append((0 if is_dir else 1, entry.name.lower(), entry.path))
    except OSError:
        return [abs_path]
    entries.sort(key=lambda item: (item[0], item[1]))
    paths = [item[2] for item in entries]
    if abs_path not in paths:
        paths.append(abs_path)
    return paths


def read_text_bounded(path: str, max_bytes: int = MAX_TEXT_BYTES) -> tuple[str, bool, int]:
    """Read up to max_bytes of UTF-8/latin text. Returns (text, truncated, total_bytes)."""
    total = os.path.getsize(path)
    with open(path, "rb") as fh:
        raw = fh.read(max_bytes + 1)
    truncated = len(raw) > max_bytes
    if truncated:
        raw = raw[:max_bytes]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return text, truncated, total


def load_json_preview(path: str, max_bytes: int = MAX_TEXT_BYTES) -> tuple[str, bool, bool]:
    """Load JSON (pretty-printed if valid & bounded). Returns (text, truncated, formatted)."""
    text, truncated, _ = read_text_bounded(path, max_bytes=max_bytes)
    if truncated:
        return text, True, False
    try:
        obj = json.loads(text)
        pretty = json.dumps(obj, indent=2, ensure_ascii=False)
        return pretty, False, True
    except ValueError:
        return text, False, False


def load_csv_preview(path: str, max_rows: int = MAX_CSV_ROWS) -> tuple[list[str], list[list[str]], bool]:
    """Read CSV/TSV into (headers, rows, truncated)."""
    text, text_truncated, _ = read_text_bounded(path, max_bytes=MAX_TEXT_BYTES)
    delim = "\t" if path.lower().endswith(".tsv") else ","
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;|")
        delim = dialect.delimiter
    except csv.Error:
        pass
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    all_rows: list[list[str]] = []
    truncated = text_truncated
    for idx, row in enumerate(reader):
        if idx > max_rows:
            truncated = True
            break
        all_rows.append([cell[:300] for cell in row[:MAX_CSV_COLS]])
    if not all_rows:
        return [], [], False
    max_cols = max(len(r) for r in all_rows)
    headers = all_rows[0] + [""] * (max_cols - len(all_rows[0]))
    body = [r + [""] * (max_cols - len(r)) for r in all_rows[1:]]
    return headers, body, truncated


def list_archive_contents(path: str, max_entries: int = MAX_ARCHIVE_ENTRIES) -> tuple[list[tuple[str, int, str]], int, int, bool]:
    """Safely list archive members without extracting anything.

    Returns (rows[(name, size, type)], total_count, total_uncompressed_bytes, truncated).
    """
    low = path.lower()
    rows: list[tuple[str, int, str]] = []
    total_count = 0
    total_size = 0
    truncated = False

    if low.endswith((".zip", ".jar", ".whl")):
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            total_count = len(infos)
            for info in infos:
                total_size += info.file_size
                if len(rows) < max_entries:
                    kind = "Folder" if info.is_dir() else "File"
                    rows.append((info.filename, info.file_size, kind))
                else:
                    truncated = True
        return rows, total_count, total_size, truncated

    if _is_tar_name(low):
        with tarfile.open(path, "r:*") as tf:
            for member in tf:
                total_count += 1
                total_size += member.size
                if len(rows) < max_entries:
                    kind = "Folder" if member.isdir() else ("Link" if member.issym() else "File")
                    rows.append((member.name, member.size, kind))
                else:
                    truncated = True
        return rows, total_count, total_size, truncated

    if low.endswith(".deb"):
        proc = subprocess.run(
            ["dpkg-deb", "-c", "--", path],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            lines = proc.stdout.splitlines()
            total_count = len(lines)
            for line in lines:
                parts = line.split(None, 5)
                if len(parts) < 6:
                    continue
                perms, _, size_s, _, _, name = parts
                size = int(size_s) if size_s.isdigit() else 0
                total_size += size
                if len(rows) < max_entries:
                    kind = "Folder" if perms.startswith("d") else ("Link" if perms.startswith("l") else "File")
                    rows.append((name, size, kind))
                else:
                    truncated = True
        return rows, total_count, total_size, truncated

    return rows, 0, 0, False


def list_folder_contents(path: str, max_entries: int = MAX_FOLDER_ENTRIES) -> tuple[list[tuple[str, int, str, str]], int, int, int, bool]:
    """List immediate directory entries safely.

    Returns (rows[(name, size, kind, mtime)], file_count, dir_count, total_bytes, truncated).
    """
    raw: list[tuple[int, str, int, str, str]] = []
    file_count = 0
    dir_count = 0
    total_bytes = 0
    with os.scandir(path) as it:
        for entry in it:
            try:
                st = entry.stat(follow_symlinks=False)
                is_dir = stat.S_ISDIR(st.st_mode)
                size = 0 if is_dir else st.st_size
                mtime = format_mtime(st.st_mtime)
            except OSError:
                is_dir = False
                size = 0
                mtime = ""
            if is_dir:
                dir_count += 1
            else:
                file_count += 1
                total_bytes += size
            raw.append((0 if is_dir else 1, entry.name, size, "Folder" if is_dir else "File", mtime))
    raw.sort(key=lambda item: (item[0], item[1].lower()))
    truncated = len(raw) > max_entries
    rows = [(name, size, kind, mtime) for _, name, size, kind, mtime in raw[:max_entries]]
    return rows, file_count, dir_count, total_bytes, truncated


def pdf_page_count(path: str) -> int:
    """Query total page count of a PDF using pdfinfo."""
    try:
        proc = subprocess.run(
            ["pdfinfo", "--", path],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return 1
    m = re.search(r"^Pages:\s*(\d+)", proc.stdout, re.MULTILINE)
    return max(1, int(m.group(1))) if m else 1


def render_pdf_page(path: str, page: int, out_prefix: str, dpi: int = 150) -> str | None:
    """Render a single 1-indexed PDF page to PNG via pdftoppm. Returns PNG path or None."""
    try:
        proc = subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi), "-f", str(page), "-l", str(page), "-singlefile", "--", path, out_prefix],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    out_png = out_prefix + ".png"
    if proc.returncode == 0 and os.path.isfile(out_png):
        return out_png
    return None


def probe_media(path: str) -> dict[str, Any]:
    """Inspect audio/video metadata via ffprobe."""
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", "--", path],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout:
            return {}
        data = json.loads(proc.stdout)
    except (FileNotFoundError, ValueError, subprocess.TimeoutExpired):
        return {}

    fmt = data.get("format") or {}
    streams = data.get("streams") or []
    info: dict[str, Any] = {}
    if fmt.get("duration"):
        try:
            info["duration"] = float(fmt["duration"])
        except ValueError:
            pass
    if fmt.get("bit_rate"):
        try:
            info["bitrate_kbps"] = int(fmt["bit_rate"]) // 1000
        except ValueError:
            pass
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    for key in ("title", "artist", "album"):
        if tags.get(key):
            info[key] = str(tags[key])
    for st in streams:
        ctype = st.get("codec_type")
        if ctype == "video" and "video_codec" not in info:
            info["video_codec"] = st.get("codec_name", "")
            if st.get("width") and st.get("height"):
                info["resolution"] = f"{st['width']}×{st['height']}"
        elif ctype == "audio" and "audio_codec" not in info:
            info["audio_codec"] = st.get("codec_name", "")
            if st.get("sample_rate"):
                info["sample_rate"] = f"{int(st['sample_rate']) / 1000:.1f} kHz"
    return info


def describe_binary(path: str) -> str:
    """Return a concise human-readable file type via `file -b`."""
    try:
        proc = subprocess.run(
            ["file", "-b", "--", path],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()[:240]
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return "Binary file"


def parse_markdown_blocks(text: str) -> list[tuple[str, str]]:
    """Parse Markdown into lightweight (block_type, content) tuples for native Pango rendering."""
    blocks: list[tuple[str, str]] = []
    in_code = False
    code_lines: list[str] = []

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                blocks.append(("code", "\n".join(code_lines)))
                code_lines = []
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_lines.append(line)
            continue
        if not stripped:
            blocks.append(("blank", ""))
        elif re.match(r"^#{1}\s+", stripped):
            blocks.append(("h1", re.sub(r"^#\s+", "", stripped)))
        elif re.match(r"^#{2}\s+", stripped):
            blocks.append(("h2", re.sub(r"^##\s+", "", stripped)))
        elif re.match(r"^#{3,6}\s+", stripped):
            blocks.append(("h3", re.sub(r"^#{3,6}\s+", "", stripped)))
        elif re.match(r"^([-*_])\1{2,}$", stripped):
            blocks.append(("hr", ""))
        elif stripped.startswith("> "):
            blocks.append(("quote", stripped[2:]))
        elif re.match(r"^[-*+]\s+", stripped):
            blocks.append(("bullet", "•  " + re.sub(r"^[-*+]\s+", "", stripped)))
        else:
            blocks.append(("para", line))

    if in_code and code_lines:
        blocks.append(("code", "\n".join(code_lines)))
    return blocks
