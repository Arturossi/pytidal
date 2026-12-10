"""Your own sounds: point pytidal at folders of audio files and play them by name.

.. code-block:: python

   samples("path/to/my_samples")        # in a song file, or --samples DIR / PYTIDAL_SAMPLES=DIR

A folder holds one sub-folder per sound; the files inside are the takes, in order, and ``n`` picks one::

   my_samples/
       kick/        0_soft.wav  1_hard.wav     ->  s("kick")  s("kick:1")
       snare/       a.wav b.wav
       vocal.wav                               ->  s("vocal")        (a single file is one sound)
       808_kick/    a.wav                      ->  s("kick").bank("808")  (a bank is a name prefix)

Controls that work on a sample: ``gain pan speed`` (negative plays it backwards) ``begin end`` (fractions of the
sample) ``cut`` (a group: a new sound cancels the previous one of the group) ``legato attack release cutoff hcutoff``,
every effect and fade, and ``note`` with ``root`` (the note at which the sample plays at its own pitch, default 60).
The methods :meth:`~pytidal.pattern.Pattern.slice` and :meth:`~pytidal.pattern.Pattern.splice` cut a sample into parts:
``s("break").slice(4, "0 2 1 3")`` plays the quarters in that order.

WAV files are read with the standard library; flac, ogg and the rest need the ``soundfile`` package.
"""
from __future__ import annotations

import os
import sys
import threading
from typing import TYPE_CHECKING

from .controls import as_params
from .pattern import Event, Pattern, Span, reify

if TYPE_CHECKING:                        # numpy is imported where audio is read, so "import pytidal" stays quick
    import numpy as np

EXTENSIONS = (".wav", ".flac", ".ogg", ".aif", ".aiff", ".mp3", ".opus")
_BANK: dict = {}                       # sound name -> sorted list of file paths
_FILES: dict = {}                      # path -> (data float32 (n,) or (n, 2), sample rate)
_RESAMPLED: dict = {}                  # (path, rate) -> data at that rate
_STATE = {"env_done": False}
_LOCK = threading.Lock()


# ---- registering folders --------------------------------------------------------------------------------------
def _audio_files(folder: str) -> list:
    return sorted(os.path.join(folder, f) for f in os.listdir(folder)
                  if f.lower().endswith(EXTENSIONS) and os.path.isfile(os.path.join(folder, f)))


def samples(path, quiet: bool = False, only=None, max_mb: float = 300) -> dict:
    """Register a folder of sounds, or download a pack and register that.

    Parameters
    ----------
    path : str, path-like or None
        A folder (each sub-folder is a sound and the files in it are its numbered takes; a loose file is a sound of its
        own), or a single audio file, or ``None`` to forget every registered sound. ``"github:user/repo"`` (or
        ``"github:user/repo/branch"``) and the address of a Strudel-style ``strudel.json`` download a pack into a cache
        folder first (only what is not there yet), then use it like a local folder. pytidal ships no samples, so check
        the licence of any pack you download; see :mod:`pytidal.library`.
    quiet : bool, default False
        Do not print how many sounds were found.
    only : iterable of str, optional
        With a download: take just these sounds, e.g. ``only=["bd", "sn", "hh"]``.
    max_mb : float, default 300
        With a download: refuse to fetch more than this many megabytes at once.

    Returns
    -------
    dict
        ``{sound name: number of files}`` for what was found (empty for ``None``).

    Raises
    ------
    FileNotFoundError
        If the folder does not exist.
    ValueError
        If it holds no audio files, or a download is written wrongly or too large.
    RuntimeError
        If a download is not possible (no network and no earlier copy).

    Examples
    --------
    >>> from pytidal import samples
    >>> samples("my_sounds")  # doctest: +SKIP
    [pytidal] samples: 3 sounds (7 files) from my_sounds
    {'kick': 3, 'snare': 2, 'vocal': 1}
    >>> samples("github:user/their-pack", only=["bd", "sn"])  # doctest: +SKIP
    """
    from . import library

    if library.is_remote(path):                           # the download happens before the lock is taken
        path = str(library.fetch(path, only=only, max_mb=max_mb, quiet=quiet))
    with _LOCK:
        if path is None:
            _BANK.clear()
            _FILES.clear()
            _RESAMPLED.clear()
            _STATE["env_done"] = True
            return {}
        path = os.fspath(path)
        if os.path.isfile(path):
            found = {os.path.splitext(os.path.basename(path))[0].lower(): [path]}
        elif os.path.isdir(path):
            found = {}
            for entry in sorted(os.listdir(path)):
                full = os.path.join(path, entry)
                if os.path.isdir(full):
                    files = _audio_files(full)
                    if files:
                        found[entry.lower()] = files
                elif entry.lower().endswith(EXTENSIONS):
                    found[os.path.splitext(entry)[0].lower()] = [full]
        else:
            raise FileNotFoundError(f"samples folder not found: {path}")
        if not found:
            raise ValueError(f"no audio files found in {path} (looked for {', '.join(EXTENSIONS)})")
        _BANK.update(found)
        _STATE["env_done"] = True
    if not quiet:
        total = sum(len(v) for v in found.values())
        print(f"[pytidal] samples: {len(found)} sounds ({total} files) from {path}")
    return {name: len(files) for name, files in found.items()}


def sample_names() -> list:
    """The names of the registered sounds.

    Folders named in the ``PYTIDAL_SAMPLES`` environment variable are registered the first time this is asked.

    Returns
    -------
    list of str
        The sound names, sorted.
    """
    _read_environment()
    return sorted(_BANK)


def _read_environment() -> None:
    if not _STATE["env_done"]:
        _STATE["env_done"] = True
        for folder in filter(None, os.environ.get("PYTIDAL_SAMPLES", "").split(os.pathsep)):
            try:
                samples(folder)
            except (OSError, ValueError) as err:
                print(f"[pytidal] PYTIDAL_SAMPLES ignored {folder!r}: {err}", file=sys.stderr)


# ---- reading files --------------------------------------------------------------------------------------------
def _read_wav(path: str):
    import numpy as np
    import wave

    with wave.open(path, "rb") as w:
        channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(frames)
    if width == 1:
        data = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif width == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int32)
        value = b[:, 0] | (b[:, 1] << 8) | (b[:, 2] << 16)
        data = (np.where(value >= 1 << 23, value - (1 << 24), value)).astype(np.float32) / 8388608.0
    elif width == 4:
        data = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"{path}: {8 * width}-bit WAV files are not supported")
    return data.reshape(-1, channels), rate


def load_file(path: str):
    """Read an audio file, once (the result is cached).

    Parameters
    ----------
    path : str
        The file.

    Returns
    -------
    tuple
        ``(samples, sample rate)``: float32 samples shaped ``(n,)`` for mono or ``(n, 2)`` for stereo (more channels are
        cut to two), read-only.

    Raises
    ------
    RuntimeError
        If the file is not a WAV and the ``soundfile`` package is not installed.
    ValueError
        If a WAV file uses an unsupported sample size.
    """
    import numpy as np
    hit = _FILES.get(path)
    if hit is not None:
        return hit
    try:
        import soundfile

        data, rate = soundfile.read(path, dtype="float32", always_2d=True)
    except ImportError:
        if not path.lower().endswith(".wav"):
            raise RuntimeError(f"{path}: reading {os.path.splitext(path)[1]} files needs the soundfile package "
                               "(pip install soundfile); WAV files work without it")
        data, rate = _read_wav(path)
    data = data[:, 0] if data.shape[1] == 1 else data[:, :2]
    data = np.ascontiguousarray(data, dtype=np.float32)
    data.flags.writeable = False
    _FILES[path] = (data, int(rate))
    return _FILES[path]


def _at_rate(path: str, sr: int) -> np.ndarray:
    import numpy as np
    key = (path, sr)
    out = _RESAMPLED.get(key)
    if out is None:
        data, rate = load_file(path)
        if rate != sr and len(data) > 1:
            pos = np.arange(0, len(data) - 1, rate / sr)
            grid = np.arange(len(data))
            out = (np.interp(pos, grid, data) if data.ndim == 1
                   else np.stack([np.interp(pos, grid, data[:, c]) for c in range(2)], axis=1)).astype(np.float32)
        else:
            out = data
        out.flags.writeable = False
        _RESAMPLED[key] = out
    return out


def find(name: str, params: dict):
    """Choose the file for a sound name.

    Parameters
    ----------
    name : str
        The sound name, as in ``s("kick")``.
    params : dict
        The controls of the note: ``n`` picks the take (counting round if it is too big) and ``bank`` selects a prefixed
        set (``808_kick``).

    Returns
    -------
    str or None
        The path of the file, or ``None`` when ``name`` is not one of the registered sounds.
    """
    _read_environment()
    if not _BANK:
        return None
    name = str(name).lower()
    bank = params.get("bank")
    if isinstance(bank, str) and f"{bank.lower()}_{name}" in _BANK:
        name = f"{bank.lower()}_{name}"
    elif isinstance(bank, (int, float)) and not isinstance(bank, bool) and f"{int(bank)}_{name}" in _BANK:
        name = f"{int(bank)}_{name}"
    files = _BANK.get(name)
    if not files:
        return None
    try:
        index = int(round(float(params.get("n") or 0)))
    except (TypeError, ValueError):
        index = 0
    return files[index % len(files)]


# ---- turning a sample into a voice ----------------------------------------------------------------------------
def sample_voice(name: str, params: dict, duration: float, sr: int):
    """Render one hit of a registered sample.

    Parameters
    ----------
    name : str
        The sound name.
    params : dict
        The controls of the note (``begin``, ``end``, ``speed``, ``note``, ``root``, ``splice``, ``legato``, ``release``,
        ``attack``, ``n``, ``bank``).
    duration : float
        The length of the event in seconds (used by ``legato`` and ``splice``).
    sr : int
        The sample rate to render at, in hertz.

    Returns
    -------
    numpy.ndarray or None
        The audio, mono ``(n,)`` or stereo ``(n, 2)``, with a click-free start and end; ``None`` if ``name`` is not a
        registered sample or the chosen part is empty.
    """
    import numpy as np
    path = find(name, params)
    if path is None:
        return None
    data = _at_rate(path, sr)
    n = len(data)
    if n == 0:
        return None
    pick = lambda key, default: default if params.get(key) is None else float(params[key])
    begin, end = pick("begin", 0.0), pick("end", 1.0)
    begin, end = min(max(begin, 0.0), 1.0), min(max(end, 0.0), 1.0)
    lo, hi = sorted((begin, end))
    a, b = int(round(lo * n)), int(round(hi * n))
    if b - a < 2:
        return None
    seg = data[a:b]
    backwards = end < begin
    speed = pick("speed", 1.0) or 1.0
    if params.get("note") is not None:                     # pitch: `note` relative to the sample's root note
        speed *= 2.0 ** ((float(params["note"]) - pick("root", 60.0)) / 12.0)
    if params.get("splice"):                               # fit the slice into the length of its event
        speed *= (len(seg) / sr) / max(duration, 1e-3)
    if speed < 0:
        backwards, speed = not backwards, -speed
    if backwards:
        seg = seg[::-1]
    if abs(speed - 1.0) > 1e-9:
        pos = np.arange(0, len(seg) - 1, speed)
        grid = np.arange(len(seg))
        seg = (np.interp(pos, grid, seg) if seg.ndim == 1
               else np.stack([np.interp(pos, grid, seg[:, c]) for c in range(2)], axis=1)).astype(np.float32)
    else:
        seg = np.array(seg, dtype=np.float32)
    if params.get("accelerate"):                           # a pitch slide over the length of the note
        from .audio import glide

        seg = glide(seg, float(params["accelerate"]), duration, sr)
    if params.get("legato") is not None:                   # hold only as long as the note, then let go
        keep = max(int(duration * float(params["legato"]) * sr), 1)
        rel = max(int(pick("release", 0.005) * sr), 1)
        if keep + rel < len(seg):
            seg = seg[: keep + rel].copy()
            ramp = np.linspace(1.0, 0.0, rel, dtype=np.float32)
            seg[-rel:] *= ramp if seg.ndim == 1 else ramp[:, None]
    fade = min(int(0.002 * sr), len(seg) // 2)             # a click-free start and end
    if fade > 1:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        ramp = ramp if seg.ndim == 1 else ramp[:, None]
        seg[:fade] *= ramp
        seg[-fade:] *= ramp[::-1]
    if params.get("attack"):
        k = min(int(float(params["attack"]) * sr), len(seg))
        ramp = np.linspace(0.0, 1.0, max(k, 1), dtype=np.float32)
        seg[:k] *= ramp if seg.ndim == 1 else ramp[:, None]
    return seg


# ---- patterns -------------------------------------------------------------------------------------------------
def _slice(self, n, indices):
    """Cut the sound into equal parts and play them in a chosen order.

    Parameters
    ----------
    n : int
        How many equal parts to cut each sample into.
    indices : str or Pattern
        Which part to play at each step (``"0 2 1 3"``); the rhythm comes from these indices.

    Returns
    -------
    Pattern
        The pattern with ``begin`` and ``end`` set to the chosen part.

    Raises
    ------
    ValueError
        If ``n`` is less than 1.

    Examples
    --------
    >>> from pytidal import s
    >>> [(e.value["begin"], e.value["end"]) for e in s("break").slice(4, "0 2").first_cycle()]
    [(0.0, 0.25), (0.5, 0.75)]
    """
    n = int(n)
    if n < 1:
        raise ValueError("slice needs at least one part")
    return reify(indices).app_left(self, lambda i, v: {**as_params(v), "begin": (int(i) % n) / n,
                                                          "end": (int(i) % n + 1) / n})


def _splice(self, n, indices):
    """Like ``slice``, but each part is sped up or slowed down to fit its event exactly.

    Parameters
    ----------
    n : int
        How many equal parts to cut each sample into.
    indices : str or Pattern
        Which part to play at each step.

    Returns
    -------
    Pattern
        The pattern with ``begin``, ``end`` and the ``splice`` flag set.
    """
    return _slice(self, n, indices).fmap(lambda v: {**v, "splice": 1})


def _chop(self, n):
    """Cut every event into equal parts, each playing the next piece of the sample.

    Parameters
    ----------
    n : int, str or Pattern
        How many parts each event is cut into.

    Returns
    -------
    Pattern
        ``n`` events in the time of each original one, with ``begin`` and ``end`` set so that together they play the
        sample from start to finish. An event that already has ``begin`` and ``end`` is cut within that stretch.

    See Also
    --------
    Pattern.striate : cut every sample and interlace the pieces over the whole pattern.
    Pattern.slice

    Examples
    --------
    >>> from pytidal import s
    >>> sorted((str(e.whole.begin), e.value["begin"], e.value["end"]) for e in s("break").chop(2).first_cycle())
    [('0', 0.0, 0.5), ('1/2', 0.5, 1.0)]
    """
    def one(count):
        count = int(count)
        if count < 1:
            raise ValueError("chop needs at least one part")

        def query(span):
            out = []
            for e in self.query(span):
                if e.whole is None:
                    out.append(e)
                    continue
                params = as_params(e.value)
                start = float(params.get("begin", 0.0))
                stop = float(params.get("end", 1.0))
                width = e.whole.end - e.whole.begin
                for i in range(count):
                    whole = Span(e.whole.begin + width * i / count, e.whole.begin + width * (i + 1) / count)
                    part = whole.subspan(e.part)
                    if part is None:
                        continue
                    out.append(Event(whole, part, {**params, "begin": start + (stop - start) * i / count,
                                                   "end": start + (stop - start) * (i + 1) / count}, e.context))
            return out

        return Pattern(query)

    return reify(n).fmap(one).inner_join()


def _striate(self, n):
    """Cut every sample into ``n`` parts and play the first part of everything, then the second, and so on.

    Parameters
    ----------
    n : int
        How many parts each sample is cut into (and how many times the cycle is repeated, once per part).

    Returns
    -------
    Pattern
        The pattern squeezed ``n`` times into a cycle, copy ``i`` playing part ``i`` of each sample, so the samples are
        interlaced.

    Raises
    ------
    ValueError
        If ``n`` is less than 1.

    See Also
    --------
    Pattern.chop

    Examples
    --------
    >>> from pytidal import s
    >>> sorted((str(e.whole.begin), e.value["s"], e.value["begin"]) for e in s("a b").striate(2).first_cycle())
    [('0', 'a', 0.0), ('1/2', 'a', 0.5), ('1/4', 'b', 0.0), ('3/4', 'b', 0.5)]
    """
    n = int(n)
    if n < 1:
        raise ValueError("striate needs at least one part")
    from .pattern import fastcat

    return fastcat(*[self.fmap(lambda v, i=i: {**as_params(v), "begin": i / n, "end": (i + 1) / n}) for i in range(n)])


def _loop_at(self, n):
    """Stretch each sample so that it fills ``n`` cycles exactly, and play it once per ``n`` cycles.

    Parameters
    ----------
    n : number
        The number of cycles one sample should last.

    Returns
    -------
    Pattern
        The pattern slowed by ``n`` with ``splice`` set, so a sample is sped up or down to the length of its (now longer)
        event. Also available as ``loopAt``.

    Examples
    --------
    >>> from pytidal import s
    >>> [(str(e.whole.end - e.whole.begin), e.value["splice"]) for e in s("break").loop_at(2).first_cycle()]
    [('2', 1)]
    """
    return self.slow(n).fmap(lambda v: {**as_params(v), "splice": 1})


Pattern.slice = _slice
Pattern.splice = _splice
Pattern.chop = _chop
Pattern.striate = _striate
Pattern.loop_at = _loop_at
Pattern.loopAt = _loop_at
