# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 EdgePad contributors
"""Stage only package-owned files. Neither install nor run the app here."""
from pathlib import Path
import runpy
import sys

def stage(root):
    if root.resolve() == Path("/"):
        raise ValueError("Use a package staging directory.")
    app = runpy.run_path("edgepad.py")
    ident = app["APP_ID"]
    path = Path("/usr/lib/edgepad/edgepad.py")
    def put(dest, content, mode=0o644):
        target = root / dest.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        target.chmod(mode)
    put(str(path), Path("edgepad.py").read_bytes())
    put("usr/bin/edgepad", b'#!/bin/sh\nif [ "$#" -eq 0 ]; then set -- --gui; fi\nexec /usr/bin/python3 -I /usr/lib/edgepad/edgepad.py "$@"\n', 0o755)
    put(f"usr/share/applications/{ident}.desktop", app["desktop_file"](path, False).encode())
    put(f"usr/share/icons/hicolor/scalable/apps/{ident}.svg", app["ICON_SVG"].encode())
    put("usr/share/doc/edgepad/README.md", Path("README.md").read_bytes())
    notice = (
        b"EdgePad\nCopyright (C) 2026 EdgePad contributors\n"
        b"SPDX-License-Identifier: GPL-3.0-only\n"
        b"Source: https://github.com/V4nQu15h3r/EdgePad\n\n"
    )
    put("usr/share/doc/edgepad/copyright", notice + Path("LICENSE").read_bytes())

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 stage.py PACKAGE_ROOT")
    stage(Path(sys.argv[1]))
