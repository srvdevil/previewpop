# Security Policy

## Security Model

- PreviewPop is strictly read-only and local-only: it makes zero network requests and never modifies or executes previewed files.
- Archives (`.zip`, `.tar.*`, `.deb`) are inspected in memory without extracting files to disk (zip-slip safe).
- Large text/CSV/archive/folder inputs are strictly bounded to prevent memory exhaustion.
- Temporary rendered PDF pages are written to a private `0700` directory and deleted automatically when switching files or closing the window.
- All helper subprocesses (`pdftoppm`, `pdfinfo`, `ffprobe`, `file`, `dpkg-deb`) pass `--` before user file paths and never invoke a shell.

## Reporting a Vulnerability

Please report security issues privately via GitHub Security Advisories (**Security → Advisories → Report a vulnerability**) rather than opening a public issue.
