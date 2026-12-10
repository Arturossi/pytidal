"""Build the Windows installer ``dist/pytidal-setup-<version>.exe`` from the app built by ``build_app.py``.

Needs Inno Setup 6 (https://jrsoftware.org/isinfo.php); it is found on the PATH or in its usual folders.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def find_compiler() -> str:
    """The Inno Setup command line compiler, or an error saying where to get it."""
    found = shutil.which("ISCC")
    candidates = [found] if found else []
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates += [str(Path(base) / "Inno Setup 6" / "ISCC.exe"), str(Path(base) / "Programs" / "Inno Setup 6" / "ISCC.exe")]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    raise SystemExit("build_installer: Inno Setup 6 was not found; install it from https://jrsoftware.org/isinfo.php")


def main() -> int:
    source = ROOT / "dist" / "pytidal"
    if not (source / "pytidal.exe").is_file():
        raise SystemExit("build_installer: run scripts/build_app.py first")
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "pytidal" / "__init__.py").read_text(encoding="utf-8")).group(1)
    code = subprocess.run([find_compiler(), f"/DAppVersion={version}", f"/DSourceDir={source}",
                           f"/DOutputDir={ROOT / 'dist'}", str(ROOT / "installer" / "pytidal.iss")]).returncode
    if code == 0:
        made = ROOT / "dist" / f"pytidal-setup-{version}.exe"
        print(f"\nbuilt {made} ({made.stat().st_size / 1e6:.0f} MB)")
    return code


if __name__ == "__main__":
    sys.exit(main())
