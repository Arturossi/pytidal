"""``python -m pytidal --doctor``: what is installed, what is missing, and how to fix it.

A first run is where most trouble is: no sound device, a missing package, a soundfont that was never found. The doctor looks at
each of those once, says what it found in plain words, and gives the command that fixes what is missing. Nothing is installed
or changed; it only looks.

Examples
--------
>>> from pytidal.doctor import check_all, summary
>>> checks = check_all()
>>> checks[0]["name"], checks[0]["status"]
('python', 'ok')
>>> {c["status"] for c in checks} <= {"missing", "ok", "warn"}
True
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import socket
import sys

OK, WARN, MISSING = "ok", "warn", "missing"


def _row(name: str, status: str, detail: str, hint: str = "") -> dict:
    return {"name": name, "status": status, "detail": detail, "hint": hint}


def check_python() -> dict:
    """Check the Python version.

    Returns
    -------
    dict
        ``{"name", "status", "detail", "hint"}``; ``missing`` below Python 3.10.
    """
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < (3, 10):
        return _row("python", MISSING, f"Python {version}", "pytidal needs Python 3.10 or newer")
    return _row("python", OK, f"Python {version}")


def check_numpy() -> dict:
    """Check that numpy, the one required package, can be imported.

    Returns
    -------
    dict
        The result row; ``missing`` when numpy cannot be imported.
    """
    try:
        import numpy
    except ImportError:
        return _row("numpy", MISSING, "not installed", "pip install numpy")
    return _row("numpy", OK, f"numpy {numpy.__version__}")


def check_live_audio() -> list:
    """Check the two ways of playing in real time: ``sounddevice`` (PortAudio) and ``pacat`` (PulseAudio).

    Returns
    -------
    list of dict
        Two rows. At least one of them should be ``ok`` to hear music live; if neither is, both say what to do (rendering to
        files still works).
    """
    rows = []
    try:
        import sounddevice
    except ImportError:
        rows.append(_row("live audio: sounddevice", WARN, "not installed", "pip install sounddevice"))
    except OSError as err:
        rows.append(_row("live audio: sounddevice", WARN, f"installed, but PortAudio is missing ({err})",
                         "Linux or WSL: sudo apt install libportaudio2"))
    except Exception as err:                       # PortAudio is there but cannot start
        rows.append(_row("live audio: sounddevice", WARN, f"installed, but PortAudio could not start ({err})",
                         "check that your sound server (PulseAudio or PipeWire) is running"))
    else:
        try:
            device = sounddevice.query_devices(kind="output")
            rows.append(_row("live audio: sounddevice", OK, f"output: {device.get('name', 'default device')}"))
        except Exception as err:                                      # noqa: BLE001 (whatever PortAudio says is the answer)
            rows.append(_row("live audio: sounddevice", WARN, f"no usable output device ({err})",
                             "WSL has no sound device by default: use WSLg (Windows 11) with pacat, or run from Windows Python"))
    if shutil.which("pacat"):
        rows.append(_row("live audio: pacat (PulseAudio)", OK, "found; used when PortAudio has no device (WSL)"))
    elif rows[0]["status"] == OK:
        rows.append(_row("live audio: pacat (PulseAudio)", OK, "not needed: sounddevice works"))
    else:
        rows.append(_row("live audio: pacat (PulseAudio)", WARN, "not found",
                         "only needed on Linux or WSL without PortAudio: sudo apt install pulseaudio-utils"))
    return rows


def check_export() -> list:
    """Check what is needed to write audio formats other than WAV.

    Returns
    -------
    list of dict
        Rows for ``soundfile`` and ``ffmpeg``; WAV export needs neither, and either one is enough for ogg, flac and mp3.
    """
    has_soundfile = importlib.util.find_spec("soundfile") is not None
    ffmpeg = shutil.which("ffmpeg")
    return [
        _row("export: soundfile", OK if has_soundfile else WARN, "installed" if has_soundfile else "not installed",
             "" if has_soundfile else "pip install soundfile (for ogg, flac and mp3; wav works without it)"),
        _row("export: ffmpeg", OK if (ffmpeg or has_soundfile) else WARN,
             ffmpeg or ("not needed: soundfile covers it" if has_soundfile else "not found"),
             "" if (ffmpeg or has_soundfile) else "an alternative to soundfile for ogg, flac and mp3"),
    ]


def check_midi() -> dict:
    """Check ``mido`` and the MIDI inputs and outputs it can see.

    Returns
    -------
    dict
        The result row. Windows plays MIDI without ``mido``; recording a keyboard always needs it.
    """
    if importlib.util.find_spec("mido") is None:
        return _row("midi: mido", WARN, "not installed",
                    "pip install mido python-rtmidi (to record a keyboard; live MIDI output works on Windows without it)")
    try:
        from .midi import input_names, output_names

        outputs = output_names()
        try:
            inputs = input_names()
        except RuntimeError:
            inputs = []
    except Exception as err:                                          # noqa: BLE001
        return _row("midi: mido", WARN, f"installed, but it could not list devices ({err})", "install python-rtmidi")
    detail = f"{len(inputs)} input{'s' if len(inputs) != 1 else ''}, {len(outputs)} output{'s' if len(outputs) != 1 else ''}"
    if inputs:
        detail += f" (keyboard: {inputs[0]})"
    return _row("midi: mido", OK if inputs else WARN, detail, "" if inputs else "plug in a MIDI keyboard to record it")


def check_soundfont() -> dict:
    """Check the soundfont named by ``PYTIDAL_SOUNDFONT`` (it is not loaded, only looked for).

    Returns
    -------
    dict
        ``ok`` when the file exists, ``missing`` when the variable names a file that is not there, ``warn`` when it is not set
        (the ``gm_*`` sounds then use the built-in approximations).
    """
    path = os.environ.get("PYTIDAL_SOUNDFONT")
    if not path:
        return _row("soundfont", WARN, "none set: gm_* sounds use the built-in approximations",
                    "set PYTIDAL_SOUNDFONT to a .sf2 file, or start with --soundfont FILE.sf2 "
                    "(Linux: sudo apt install fluid-soundfont-gm, then /usr/share/sounds/sf2/FluidR3_GM.sf2)")
    if not os.path.isfile(path):
        return _row("soundfont", MISSING, f"PYTIDAL_SOUNDFONT points to {path}, which is not a file",
                    "fix the path, or unset PYTIDAL_SOUNDFONT")
    return _row("soundfont", OK, f"{os.path.basename(path)} ({os.path.getsize(path) / 1e6:.0f} MB)")


def check_samples() -> dict:
    """Check the folders named by ``PYTIDAL_SAMPLES``.

    Returns
    -------
    dict
        ``ok`` when every folder exists (or none is named: samples are optional), ``missing`` listing the ones that do not.
    """
    folders = [f for f in os.environ.get("PYTIDAL_SAMPLES", "").split(os.pathsep) if f]
    if not folders:
        return _row("samples", OK, "none set (optional: samples(\"folder\") in a song, or PYTIDAL_SAMPLES)")
    gone = [f for f in folders if not os.path.exists(f)]
    if gone:
        return _row("samples", MISSING, "not found: " + ", ".join(gone), "fix PYTIDAL_SAMPLES")
    return _row("samples", OK, f"{len(folders)} folder{'s' if len(folders) != 1 else ''} set")


def check_port(port: int = 8765) -> dict:
    """Check that the browser view's usual port is free.

    Parameters
    ----------
    port : int, default 8765
        The port ``--gui`` tries first.

    Returns
    -------
    dict
        ``ok`` when it is free; ``warn`` when it is taken (pytidal then uses the next free one).
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return _row("browser port", WARN, f"port {port} is in use: --gui will take the next free one",
                        "or choose one with --port")
    return _row("browser port", OK, f"port {port} is free")


def check_all() -> list:
    """Run every check.

    Returns
    -------
    list of dict
        Each ``{"name", "status": "ok" | "warn" | "missing", "detail", "hint"}``, in the order they are printed.
    """
    rows = [check_python(), check_numpy()]
    rows += check_live_audio()
    rows += check_export()
    rows += [check_midi(), check_soundfont(), check_samples(), check_port()]
    return rows


def summary(rows: list) -> list:
    """What the checks mean for you, in a few lines.

    Parameters
    ----------
    rows : list of dict
        The result of :func:`check_all`.

    Returns
    -------
    list of str
        One line each for playing live, writing audio files and recording a keyboard.
    """
    by = {r["name"]: r for r in rows}
    live = [n for n in ("live audio: sounddevice", "live audio: pacat (PulseAudio)") if by.get(n, {}).get("status") == OK]
    required = all(by[n]["status"] == OK for n in ("python", "numpy"))
    lines = []
    if not required:
        lines.append("pytidal cannot run until the items marked MISSING are fixed.")
        return lines
    lines.append("Play live (--gui, --sink audio): " + ("yes, through " + live[0].split(": ")[1] if live else
                 "not yet: install sounddevice (or pacat on WSL); rendering to files works without it"))
    other = [n for n in ("export: soundfile", "export: ffmpeg") if by[n]["status"] == OK]
    lines.append("Write audio files: wav" + (", ogg, flac and mp3" if other else " (ogg, flac and mp3 need soundfile or ffmpeg)"))
    lines.append("Record a MIDI keyboard: " + ("yes" if by["midi: mido"]["status"] == OK else "not yet (see the midi line)"))
    return lines


def main() -> int:
    """Print the report.

    Returns
    -------
    int
        0 when nothing is missing, 1 otherwise (a warning, such as no soundfont, is not a failure).
    """
    rows = check_all()
    marks = {OK: "ok     ", WARN: "warn   ", MISSING: "MISSING"}
    width = max(len(r["name"]) for r in rows)
    print("pytidal doctor: what is installed and what is missing\n")
    for r in rows:
        print(f"  {marks[r['status']]} {r['name']:<{width}}  {r['detail']}")
        if r["hint"] and r["status"] != OK:
            print(f"  {'':7} {'':<{width}}  -> {r['hint']}")
    print()
    for line in summary(rows):
        print(line)
    return 1 if any(r["status"] == MISSING for r in rows) else 0
