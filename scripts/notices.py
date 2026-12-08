"""Collect the licenses of everything a build of the app carries into one THIRD_PARTY_NOTICES.txt.

It reads the license files of the packages installed in the Python that builds, so run it (``build_app.py`` does) with
the same one. What has no license file there is named with a link, so the gap is visible.
"""
import re
import sys
import sysconfig
from importlib import metadata
from pathlib import Path

#: The packages the app is built from; what they need at run time is followed from here.
ROOTS = ["numpy", "sounddevice", "soundfile", "mido", "python-rtmidi", "pywebview", "PySide6", "qtpy"]
#: Only their start-up code ends up in the app, not what they need for building.
BUILDERS = ["pyinstaller", "pyinstaller-hooks-contrib"]
LICENSE_NAMES = ("LICEN", "COPYING", "NOTICE")

PORTAUDIO = """PortAudio (http://www.portaudio.com/), Copyright (c) 1999-2006 Ross Bencina and Phil Burk.
Released under the MIT license: the same permission and warranty text as in the sounddevice license above, with
this copyright line."""
WEBVIEW2 = """Windows builds carry the Microsoft Edge WebView2 loader and .NET assemblies that pywebview ships.
Their terms: https://www.nuget.org/packages/Microsoft.Web.WebView2/ (License)."""


def runtime_packages() -> list:
    """The installed distributions that go into the app, by name."""
    from packaging.requirements import Requirement

    found, todo = {}, list(ROOTS)
    while todo:
        name = todo.pop()
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:             # not used on this system
            continue
        key = re.sub(r"[-_.]+", "-", dist.metadata["Name"]).lower()
        if key in found:
            continue
        found[key] = dist
        for line in dist.requires or []:
            need = Requirement(line)
            if need.marker is None or need.marker.evaluate({"extra": ""}):
                todo.append(need.name)
    for name in BUILDERS:
        found[name] = metadata.distribution(name)
    return [found[key] for key in sorted(found)]


def license_texts(dist) -> list:
    """``(file name, text)`` for each license file a distribution installed."""
    texts = []
    for entry in dist.files or []:
        upper = str(entry).replace("\\", "/").upper()
        if upper.endswith((".PY", ".PYC")) or "/_VENDOR/" in upper:
            continue
        if any(word in upper.rsplit("/", 1)[-1] for word in LICENSE_NAMES) or "/LICENSES/" in upper:
            path = Path(dist.locate_file(entry))
            if path.is_file():
                texts.append((str(entry), path.read_text(encoding="utf-8", errors="replace")))
    return texts


def python_license() -> str:
    """The license of the Python that is packed into the app."""
    for path in (Path(sys.base_prefix) / "LICENSE.txt", Path(sysconfig.get_paths()["stdlib"]) / "LICENSE.txt"):
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace")
    return "Python Software Foundation License: https://docs.python.org/3/license.html"


def build_notices() -> str:
    """The whole notices document."""
    parts = ["Third-party software in this build of pytidal. Each part stays under its own license, below."]

    def section(title: str, body: str) -> None:
        parts.append(f"{'=' * 100}\n{title}\n{'=' * 100}\n\n{body.strip()}")

    section(f"Python {sys.version.split()[0]}", python_license())
    packages = runtime_packages()
    for dist in packages:
        name = dist.metadata["Name"]
        declared = dist.metadata.get("License-Expression") or (dist.metadata.get("License") or "").strip().split("\n")[0]
        texts = license_texts(dist)
        body = "\n\n".join(f"--- {file} ---\n{text.strip()}" for file, text in texts)
        link = f"https://pypi.org/project/{name}/"
        section(f"{name} {dist.version}  {declared}".strip(), body or f"No license file is installed with it; see {link}")
    section("PortAudio", PORTAUDIO)
    if sys.platform == "win32":
        section("Microsoft Edge WebView2", WEBVIEW2)
    if any(dist.metadata["Name"].lower().startswith("pyside6") for dist in packages):
        found = [Path("/usr/share/common-licenses") / name for name in ("LGPL-3", "GPL-3")]
        text = "\n\n".join(path.read_text(encoding="utf-8") for path in found if path.is_file())
        section("Qt and PySide6 (GNU LGPL version 3; source: https://code.qt.io/)",
                text or "https://www.gnu.org/licenses/lgpl-3.0.html")
    return "\n\n\n".join(parts) + "\n"


if __name__ == "__main__":
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "THIRD_PARTY_NOTICES.txt")
    target.write_text(build_notices(), encoding="utf-8")
    print(f"wrote {target}")
