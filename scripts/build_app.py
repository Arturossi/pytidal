"""Build the standalone desktop app into ``dist/pytidal`` with PyInstaller.

Run it with a Python that has the build packages, for example::

    py -3.12 -m venv .venv-build
    .venv-build\\Scripts\\python -m pip install pyinstaller pywebview numpy sounddevice soundfile mido python-rtmidi
    .venv-build\\Scripts\\python scripts\\build_app.py

Python 3.12 is used because ``python-rtmidi`` (MIDI input) has no ready-made Windows package for newer versions yet.
Ableton Link is left out on purpose: it is GPL, and bundling it would put those terms on the whole program.
Build on the system the app is for; a Windows build runs only on Windows.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
#: Standard-library modules a song file may import even though pytidal itself does not (a bundle only has what it is told).
FOR_SONGS = ["bisect", "collections", "colorsys", "copy", "csv", "datetime", "fractions", "functools", "heapq",
             "itertools", "json", "math", "operator", "pathlib", "random", "re", "statistics", "string"]


def legal_files() -> list:
    """Write the notices and return them with the license: every build carries both."""
    folder = ROOT / "build" / "legal"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE.txt")
    subprocess.run([sys.executable, str(ROOT / "scripts" / "notices.py"), str(folder / "THIRD_PARTY_NOTICES.txt")],
                   check=True)
    return [folder / "LICENSE.txt", folder / "THIRD_PARTY_NOTICES.txt"]


def version() -> str:
    """The version written in the package."""
    return re.search(r'__version__ = "([^"]+)"', (ROOT / "pytidal" / "__init__.py").read_text(encoding="utf-8")).group(1)


def windows_version_file() -> Path:
    """What Windows shows under the exe's Properties, Details: name, version and copyright."""
    from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
                                                      VarStruct, VSVersionInfo)

    numbers = [int(part) for part in version().split(".")[:3]] + [0] * 4
    numbers = tuple(numbers[:4])
    info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0),
        kids=[StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Arturossi"), StringStruct("FileDescription", "pytidal live coding"),
            StringStruct("FileVersion", version()), StringStruct("InternalName", "pytidal"),
            StringStruct("LegalCopyright", "Copyright (c) 2026 Arturossi. All rights reserved."),
            StringStruct("OriginalFilename", "pytidal.exe"), StringStruct("ProductName", "pytidal"),
            StringStruct("ProductVersion", version())])]), VarFileInfo([VarStruct("Translation", [1033, 1200])])])
    path = ROOT / "build" / "version_info.txt"
    path.write_text(str(info), encoding="utf-8")
    return path


def command() -> list:
    """The PyInstaller command line for this project."""
    data = [(ROOT / "pytidal" / "webui", "pytidal/webui"), (ROOT / "docs" / "GUIDE.md", "docs"),
            (ROOT / "examples", "examples")]
    data += [(path, ".") for path in legal_files()]       # inside the bundle too: the macOS app is sealed once built
    args = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--name", "pytidal",
            "--paths", str(ROOT), "--specpath", str(ROOT / "build"), "--workpath", str(ROOT / "build"),
            "--distpath", str(ROOT / "dist"), "--collect-submodules", "pytidal", "--exclude-module", "link",
            "--exclude-module", "tkinter", "--hidden-import", "mido.backends.rtmidi"]
    if sys.platform == "win32":
        args += ["--icon", str(ROOT / "assets" / "icon.ico"), "--version-file", str(windows_version_file())]
    elif sys.platform == "darwin":
        args += ["--icon", str(ROOT / "assets" / "icon.icns"), "--osx-bundle-identifier", "io.github.arturossi.pytidal"]
    for source, target in data:
        args += ["--add-data", f"{source}{os.pathsep}{target}"]
    for module in FOR_SONGS:
        args += ["--hidden-import", module]
    return args + [str(ROOT / "scripts" / "app_main.py")]


def main() -> int:
    code = subprocess.run(command(), cwd=ROOT).returncode
    if code == 0:
        folder = ROOT / "dist" / "pytidal"
        # PortAudio builds with Steinberg's ASIO have their own terms, and pytidal does not use them
        for asio in folder.rglob("libportaudio*-asio.dll"):
            asio.unlink()
        for path in (ROOT / "build" / "legal").iterdir():      # and next to the program, where people look
            shutil.copyfile(path, folder / path.name)
        size = sum(f.stat().st_size for f in folder.rglob("*") if f.is_file())
        print(f"\nbuilt {folder} ({size / 1e6:.0f} MB)")
    return code


if __name__ == "__main__":
    sys.exit(main())
