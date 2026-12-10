"""Check the Windows installer end to end: install it quietly, start the installed app once, uninstall, check it is gone.

Run after ``build_installer.py``. It installs for the current user into a temporary folder and removes it again; your own
songs folder is not touched (the check starts the app with a temporary one).
"""
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CI = bool(os.environ.get("GITHUB_ACTIONS"))


def say(text: str, bad: bool = False) -> None:
    print(("::error::" if bad else "::notice::") + text.replace("\n", "%0A") if CI else text)


def main() -> int:
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "pytidal" / "__init__.py").read_text(encoding="utf-8")).group(1)
    setup = ROOT / "dist" / f"pytidal-setup-{version}.exe"
    if not setup.is_file():
        say(f"{setup} does not exist; run build_installer.py first", bad=True)
        return 1
    target = Path(tempfile.mkdtemp()) / "pytidal"
    log = target.parent / "setup.log"
    silent = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/MERGETASKS=desktopicon"]
    problems = []
    done = subprocess.run([str(setup), *silent, f"/DIR={target}", f"/LOG={log}"], timeout=300)
    exe, uninstaller = target / "pytidal.exe", target / "unins000.exe"
    if done.returncode != 0:
        problems.append(f"the installer exited with {done.returncode}")
    for name in ("pytidal.exe", "LICENSE.txt", "THIRD_PARTY_NOTICES.txt", "unins000.exe"):
        if not (target / name).is_file():
            problems.append(f"{name} was not installed")
    if exe.is_file():
        run = subprocess.run([sys.executable, str(ROOT / "scripts" / "smoke_app.py")], env=dict(os.environ, PYTIDAL_EXE=str(exe)))
        if run.returncode != 0:
            problems.append("the installed app did not pass the launch check")
    if uninstaller.is_file():
        subprocess.run([str(uninstaller), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=300)
        # the uninstaller copies itself to a temporary place and finishes there, so give it a moment
        for _ in range(60):
            if not exe.exists():
                break
            subprocess.run([sys.executable, "-c", "import time; time.sleep(0.5)"])
        if exe.exists():
            problems.append("the uninstaller left pytidal.exe behind")
    if problems:
        tail = log.read_text(encoding="utf-8", errors="replace")[-1500:] if log.is_file() else "(no setup log)"
        say("; ".join(problems) + "\n" + tail, bad=True)
        return 1
    say(f"the installer works: installed, started, and removed pytidal {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
