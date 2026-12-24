# Contributing to PreviewPop

Thanks for helping improve PreviewPop!

## Philosophy

- Keep PreviewPop lightweight, native to Linux (Python 3 + GTK 3), read-only, and zero-idle-RAM.
- Avoid heavy webviews (Electron/WebKit2) or unnecessary dependencies.
- Never claim compatibility with untested distributions, desktop environments, or Wayland without verification evidence.

## Verification Checklist

```bash
python3 -B tests/test_previewpop.py
ruff check src/previewpop src/previewpop_lib tests/test_previewpop.py
shellcheck install.sh uninstall.sh build-deb.sh
desktop-file-validate data/previewpop.desktop
./build-deb.sh
```
