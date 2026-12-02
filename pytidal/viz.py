"""See the music: a piano roll of a pattern (text or PNG), and the waveform and spectrogram of a render.

.. code-block:: python

   print(piano_roll_text({"d1": pattern}, cycles=4))              # in the terminal
   write_png("roll.png", piano_roll_image({"d1": pattern}, 8))     # an image of the notes
   write_png("wave.png", waveform_image(audio))                    # the shape of the sound
   write_png("spec.png", spectrogram_image(audio, 44100))          # which frequencies, when

From the command line: ``python -m pytidal song.py --cycles 16 --piano-roll roll.png --waveform wave.png
--spectrogram spec.png``.

The images are written by pytidal itself (a few lines of zlib), so no imaging package is needed.

Examples
--------
>>> from pytidal import note
>>> from pytidal.viz import piano_roll_text
>>> print(piano_roll_text({"d1": note("c3 e3")}, 1, per_cycle=8))
       |.......
    e3     1---
    c3 1---
       cycles 0..1, 8 columns per cycle
"""
from __future__ import annotations

import struct
import zlib

import numpy as np

from .controls import as_params, is_control_only
from .pattern import reify

PALETTE = [(80, 160, 255), (255, 140, 60), (90, 200, 120), (230, 90, 140), (180, 130, 255), (240, 210, 70),
           (70, 200, 210), (200, 110, 90), (150, 200, 70), (120, 120, 240), (240, 160, 190), (140, 140, 140)]
BACKGROUND = (22, 24, 30)
GRID = (40, 44, 54)
GRID_STRONG = (62, 68, 84)
NOTE_NAMES = ["c", "c#", "d", "d#", "e", "f", "f#", "g", "g#", "a", "a#", "b"]


def _name(key: int) -> str:
    return f"{NOTE_NAMES[key % 12]}{key // 12 - 1}"


# ---- collecting notes -----------------------------------------------------------------------------------------
def collect_notes(tracks: dict, cycles: float, begin=0) -> list:
    """List the notes of some tracks in a stretch of time.

    Parameters
    ----------
    tracks : dict
        ``{track name: pattern}``.
    cycles : float
        How many cycles to look at.
    begin : number, default 0
        The first cycle.

    Returns
    -------
    list of tuple
        ``(track index, track name, row key, start cycle, end cycle, is_drum)`` for each note that starts in the span, with
        times counted from ``begin``. The row key is the MIDI note, or the drum's key for drums.
    """
    from .midi import drum_key, key_for

    notes = []
    for index, (name, pattern) in enumerate(tracks.items()):
        for e in reify(pattern).query_arc(begin, begin + cycles):
            if e.whole is None or not e.has_onset():
                continue
            params = as_params(e.value)
            if is_control_only(params):                       # a MIDI message (nrpn), not a note
                continue
            drum = drum_key(params)
            key = drum if drum is not None else key_for(params)
            notes.append((index, name, key, float(e.whole.begin - begin), float(e.whole.end - begin), drum is not None))
    return notes


# ---- text piano roll ------------------------------------------------------------------------------------------
def piano_roll_text(tracks: dict, cycles: float, begin=0, per_cycle: int = 16, max_width: int = 160) -> str:
    """Draw a piano roll in plain text.

    Parameters
    ----------
    tracks : dict or Pattern
        ``{track name: pattern}``, or one pattern (shown as ``d1``).
    cycles : float
        How many cycles to draw.
    begin : number, default 0
        The first cycle.
    per_cycle : int, default 16
        Columns per cycle (reduced if the picture would be wider than ``max_width``).
    max_width : int, default 160
        The widest the picture may be, in characters.

    Returns
    -------
    str
        One row per pitch (and per drum), time to the right. A note starts with its track number (1 for ``d1``, 2 for
        ``d2``, ...) and ``-`` holds it; ``+`` marks two notes in the same place. ``"(no notes)"`` if there are none.
    """
    if not isinstance(tracks, dict):
        tracks = {"d1": tracks}
    notes = collect_notes(tracks, cycles, begin)
    if not notes:
        return "(no notes)"
    per_cycle = max(1, min(per_cycle, max_width // max(int(np.ceil(cycles)), 1)))
    width = int(np.ceil(cycles * per_cycle))
    rows: dict = {}
    for index, _track, key, start, end, drum in notes:
        row = rows.setdefault((drum, key), [" "] * width)
        a = min(int(round(start * per_cycle)), width - 1)
        b = max(a + 1, min(int(round(end * per_cycle)), width))
        for i in range(a, b):
            ch = str((index + 1) % 10) if i == a else "-"
            row[i] = ch if row[i] == " " else ("+" if row[i] != ch else ch)
    from .sf2 import PIECES

    drum_names = {v: k for k, v in PIECES.items()}
    label = lambda drum, key: (drum_names.get(key, f"k{key}") if drum else _name(key)).rjust(6)
    ruler = "".join("|" if i % per_cycle == 0 else "." for i in range(width))
    lines = [" " * 7 + ruler]
    for drum, key in sorted(rows, key=lambda r: (r[0], -r[1])):        # melody high to low, then the drums
        lines.append(f"{label(drum, key)} " + "".join(rows[(drum, key)]))
    lines.append(" " * 7 + f"cycles {float(begin):g}..{float(begin) + cycles:g}, {per_cycle} columns per cycle")
    return "\n".join(lines)


# ---- images ---------------------------------------------------------------------------------------------------
def piano_roll_image(tracks: dict, cycles: float, begin=0, px_per_cycle: int = 64, row: int = 6) -> np.ndarray:
    """Draw a piano roll as an image.

    Parameters
    ----------
    tracks : dict or Pattern
        ``{track name: pattern}``, or one pattern.
    cycles : float
        How many cycles to draw.
    begin : number, default 0
        The first cycle.
    px_per_cycle : int, default 64
        Pixels per cycle (the width).
    row : int, default 6
        Pixels per pitch row (the height).

    Returns
    -------
    numpy.ndarray
        An RGB image of shape ``(height, width, 3)`` and type ``uint8``: time to the right, pitch up, one colour per track,
        drums in a band of their own at the bottom.

    Examples
    --------
    >>> from pytidal import note
    >>> from pytidal.viz import piano_roll_image
    >>> piano_roll_image({"d1": note("c3 e3")}, 2).shape
    (44, 128, 3)
    """
    if not isinstance(tracks, dict):
        tracks = {"d1": tracks}
    notes = collect_notes(tracks, cycles, begin)
    width = max(int(np.ceil(cycles * px_per_cycle)), 1)
    melodic = [n for n in notes if not n[5]]
    drums = sorted({n[2] for n in notes if n[5]}, reverse=True)
    lo, hi = (min(n[2] for n in melodic), max(n[2] for n in melodic)) if melodic else (60, 60)
    lo, hi = max(lo - 1, 0), min(hi + 1, 127)
    rows_melodic = hi - lo + 1
    gap = 6 if drums and melodic else 0
    height = (rows_melodic if melodic else 0) * row + gap + len(drums) * row + 2
    img = np.empty((max(height, 8), width, 3), dtype=np.uint8)
    img[:] = BACKGROUND
    for c in range(int(np.ceil(cycles)) + 1):                                   # bar lines
        x = min(int(c * px_per_cycle), width - 1)
        img[:, x] = GRID_STRONG
    if melodic:
        for k in range(lo, hi + 1):
            y = (hi - k) * row
            if k % 12 == 0:
                img[y + row - 1, :] = GRID_STRONG                               # a line under every C
            elif k % 12 in (1, 3, 6, 8, 10):
                img[y: y + row, :] = np.minimum(img[y: y + row, :].astype(int) + 6, 255).astype(np.uint8)
    for index, _name_, key, start, end, drum in notes:
        a = min(int(round(start * px_per_cycle)), width - 1)
        b = max(a + 2, min(int(round(end * px_per_cycle)), width))
        if drum:
            y = (rows_melodic * row if melodic else 0) + gap + drums.index(key) * row
            b = min(a + max(3, row), width)
        else:
            y = (hi - key) * row
        colour = PALETTE[index % len(PALETTE)]
        img[y + 1: y + row - 1, a:b] = colour
        img[y + 1: y + row - 1, a] = tuple(min(c + 70, 255) for c in colour)       # a bright edge marks the onset
    return img


def waveform_image(audio, width: int = 1200, height: int = 160) -> np.ndarray:
    """Draw the outline of a sound.

    Parameters
    ----------
    audio : array_like
        Samples, mono or stereo (stereo is averaged).
    width, height : int
        The size of the image in pixels.

    Returns
    -------
    numpy.ndarray
        An RGB image ``(height, width, 3)``: for each column the lowest and highest sample as a bar around the centre line,
        red where the sound goes past full scale.
    """
    a = np.asarray(audio, dtype=np.float64)
    if a.ndim == 2:
        a = a.mean(axis=1)
    img = np.empty((height, width, 3), dtype=np.uint8)
    img[:] = BACKGROUND
    mid = height // 2
    img[mid, :] = GRID_STRONG
    if len(a) == 0:
        return img
    edges = np.linspace(0, len(a), width + 1).astype(int)
    scale = max(float(np.abs(a).max()), 1.0)
    for x in range(width):
        seg = a[edges[x]: max(edges[x + 1], edges[x] + 1)]
        top = int(round(mid - float(seg.max()) / scale * (mid - 2)))
        bottom = int(round(mid - float(seg.min()) / scale * (mid - 2)))
        img[min(top, bottom): max(top, bottom) + 1, x] = (120, 190, 255)
        clipped = float(np.abs(seg).max()) > 1.0
        if clipped:
            img[min(top, bottom): max(top, bottom) + 1, x] = (255, 90, 90)
    return img


def _heat(v: np.ndarray) -> np.ndarray:
    """0..1 -> an RGB heat map (dark purple, red, orange, pale yellow)."""
    stops = np.array([0.0, 0.25, 0.55, 0.8, 1.0])
    colours = np.array([[10, 8, 30], [90, 20, 110], [220, 60, 70], [250, 170, 50], [255, 250, 200]], dtype=np.float64)
    v = np.clip(v, 0.0, 1.0)
    return np.stack([np.interp(v, stops, colours[:, c]) for c in range(3)], axis=-1).astype(np.uint8)


def spectrogram_image(audio, sr: int, width: int = 1200, height: int = 320, floor_db: float = -90.0,
                      low_hz: float = 30.0, high_hz: float = 16000.0) -> np.ndarray:
    """Draw which frequencies are loud, and when.

    Parameters
    ----------
    audio : array_like
        Samples, mono or stereo (stereo is averaged).
    sr : int
        The sample rate in hertz.
    width, height : int
        The size of the image in pixels.
    floor_db : float, default -90
        The level shown as black.
    low_hz, high_hz : float
        The lowest and highest frequency shown (the top is limited by the sample rate).

    Returns
    -------
    numpy.ndarray
        An RGB image ``(height, width, 3)``: frequency on a log scale with low at the bottom, brighter is louder.
    """
    a = np.asarray(audio, dtype=np.float64)
    if a.ndim == 2:
        a = a.mean(axis=1)
    if len(a) < 2048:
        a = np.concatenate([a, np.zeros(2048 - len(a))])
    frame = 2048
    hops = np.linspace(0, len(a) - frame, width).astype(int)
    window = np.hanning(frame)
    freqs = np.fft.rfftfreq(frame, 1 / sr)
    targets = np.geomspace(low_hz, min(high_hz, sr / 2 - 1), height)[::-1]            # top row = highest
    bins = np.clip(np.searchsorted(freqs, targets), 0, len(freqs) - 1)
    out = np.empty((height, width), dtype=np.float64)
    for i, start in enumerate(hops):
        mag = np.abs(np.fft.rfft(a[start: start + frame] * window)) / (frame / 4)
        out[:, i] = 20 * np.log10(np.maximum(mag[bins], 1e-9))
    return _heat((out - floor_db) / -floor_db)


# ---- PNG ------------------------------------------------------------------------------------------------------
def write_png(path, image: np.ndarray) -> None:
    """Write an image as a PNG file.

    Parameters
    ----------
    path : str or path-like
        Where to write the file.
    image : array_like
        An RGB image of shape ``(height, width, 3)``; converted to ``uint8``.

    Raises
    ------
    ValueError
        If the array does not have the shape ``(height, width, 3)``.
    """
    img = np.ascontiguousarray(image, dtype=np.uint8)
    if img.ndim != 3 or img.shape[2] != 3:
        raise ValueError("write_png needs an array of shape (height, width, 3)")
    h, w, _ = img.shape
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(h))

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


def read_png(path) -> np.ndarray:
    """Read back a PNG written by :func:`write_png`.

    Only the files pytidal writes (8-bit RGB, no filtering) are understood; it is meant for checking them.

    Parameters
    ----------
    path : str or path-like
        The file.

    Returns
    -------
    numpy.ndarray
        The image, ``(height, width, 3)``, ``uint8``.

    Raises
    ------
    ValueError
        If the file is not a PNG.
    """
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    pos, idat, w, h = 8, b"", 0, 0
    while pos < len(data):
        size = struct.unpack(">I", data[pos: pos + 4])[0]
        kind, body = data[pos + 4: pos + 8], data[pos + 8: pos + 8 + size]
        if kind == b"IHDR":
            w, h = struct.unpack(">II", body[:8])
        elif kind == b"IDAT":
            idat += body
        pos += 12 + size
    raw = zlib.decompress(idat)
    stride = 1 + w * 3
    rows = [np.frombuffer(raw[y * stride + 1: (y + 1) * stride], dtype=np.uint8).reshape(w, 3) for y in range(h)]
    return np.stack(rows)
