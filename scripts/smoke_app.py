"""Start the built app once and check it: the page loads with a song in it and the song advances after pressing play.

Run after ``build_app.py``. It uses a temporary song folder, so yours is not touched. On a build machine without a sound
device the app plays to its log instead, so this does not check the sound.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

DIST = Path(__file__).resolve().parent.parent / "dist"


def program() -> Path:
    """The executable to check: the one in ``PYTIDAL_EXE`` (an installed copy), else the built one for this system."""
    if os.environ.get("PYTIDAL_EXE"):
        return Path(os.environ["PYTIDAL_EXE"])
    if sys.platform == "win32":
        return DIST / "pytidal" / "pytidal.exe"
    if sys.platform == "darwin":
        return DIST / "pytidal.app" / "Contents" / "MacOS" / "pytidal"
    return DIST / "pytidal" / "pytidal"


def version() -> str:
    """The version written in the package."""
    text = (DIST.parent / "pytidal" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'__version__ = "([^"]+)"', text).group(1)


def problems(found: dict) -> list:
    """What is wrong with the app's report, if anything."""
    wrong = []
    if found.get("error"):
        wrong.append(found["error"])
    if not found.get("file") or not found.get("code_chars"):
        wrong.append("the page did not load a song")
    if not found.get("playing") or not found.get("position"):
        wrong.append("the song did not advance")
    if found.get("version") != version():
        wrong.append(f"the page shows version {found.get('version')!r}, not {version()!r}")
    if found.get("ogg") is not True:
        wrong.append("Ogg export is missing")
    return wrong


def main() -> int:
    folder = Path(tempfile.mkdtemp())
    report = folder / "report.json"
    try:
        code = subprocess.run([str(program()), "--smoke", str(report)], timeout=180,
                              env=dict(os.environ, PYTIDAL_HOME=str(folder / "songs"))).returncode
    except subprocess.TimeoutExpired:
        code = "timed out"
    found = json.loads(report.read_text(encoding="utf-8")) if report.is_file() else {}
    wrong = problems(found) if found else [f"no report (exit: {code})"]
    log = folder / "songs" / "pytidal.log"
    tail = log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.is_file() else "(no log)"
    ci = os.environ.get("GITHUB_ACTIONS")                       # then also show the result on the run's summary page
    print(("::notice::" if ci else "") + f"report: {json.dumps(found)}")
    if wrong:
        message = "; ".join(wrong) + "\n" + tail
        print("::error::" + message.replace("%", "%25").replace("\n", "%0A") if ci else message)
        return 1
    print("the app works")
    return 0


if __name__ == "__main__":
    sys.exit(main())
