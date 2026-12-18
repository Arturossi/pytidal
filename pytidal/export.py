"""Exporting a song: one function that the command line and the browser page both use, so they do exactly the same.

:func:`export_song` takes the tracks and writes whatever was asked for: the mix, one file per track (stems), a MIDI
file, a piano roll, a waveform and a spectrogram. Mistakes in the request raise :class:`ExportError` with a message
that can be shown to the user as it is.

Examples
--------
>>> import os, tempfile
>>> from pytidal import s
>>> from pytidal.export import export_song
>>> folder = tempfile.mkdtemp()
>>> files = export_song({"d1": s("bd sn")}, 1.0, midi=os.path.join(folder, "song.mid"), cycles=2, log=lambda line: None)
>>> [os.path.basename(f) for f in files]
['song.mid']
"""
from __future__ import annotations

import math
import os
from fractions import Fraction


class ExportError(ValueError):
    """The export cannot be done as asked.

    The message says why and is meant to be shown to the user (an unknown format, no tracks, a section with no known
    length, a file that cannot be written, ...).
    """


def section_span(sections: list, section: str | None, cycles, names=()) -> tuple:
    """Find where to start and how long to render for a section of the song.

    Parameters
    ----------
    sections : list of tuple
        ``(name, start, end)`` as :meth:`Scheduler._sections` gives; ``end`` is ``None`` when the length is unknown.
    section : str or None
        The name of the section, or ``None``/empty to render from the start.
    cycles : number
        The number of cycles to render when no section is given.
    names : sequence of str, optional
        The section names, only used to make the error message more helpful.

    Returns
    -------
    tuple
        ``(first cycle, number of cycles)``: the section's start and length, or ``(0, cycles)``.

    Raises
    ------
    ExportError
        If there is no section with that name, or its length is unknown.

    Examples
    --------
    >>> from fractions import Fraction
    >>> from pytidal.export import section_span
    >>> section_span([("intro", Fraction(0), Fraction(4)), ("verse", Fraction(4), Fraction(12))], "verse", 99)
    (Fraction(4, 1), Fraction(8, 1))
    """
    if not section:
        return Fraction(0), cycles
    found = [s for s in sections if s[0] == section]
    if not found:
        raise ExportError(f"no section called {section!r}; sections: "
                          f"{', '.join(names) or 'none (name them in arrange(...))'}")
    _, begin, end = found[0]
    if end is None:
        raise ExportError("the length of that section is unknown (build the song with arrange(...))")
    return begin, end - begin


def range_span(start, end, cycles) -> tuple:
    """Find where to start and how long to render for a range of cycles given as ``--from`` and ``--to``.

    Parameters
    ----------
    start : number or None
        The first cycle, or ``None`` for the beginning of the song.
    end : number or None
        The cycle where the range ends, or ``None`` to use ``cycles`` from ``start``.
    cycles : number
        The length to use when ``end`` is not given.

    Returns
    -------
    tuple
        ``(first cycle, number of cycles)`` as fractions (to sixty-fourths of a cycle).

    Raises
    ------
    ExportError
        If ``start`` is negative or ``end`` is not after ``start``.

    Examples
    --------
    >>> from pytidal.export import range_span
    >>> range_span(4, 12, 99)
    (Fraction(4, 1), Fraction(8, 1))
    >>> range_span(None, 6.5, 99)
    (Fraction(0, 1), Fraction(13, 2))
    >>> range_span(3, None, 2)
    (Fraction(3, 1), 2)
    """
    begin = Fraction(0) if start is None else Fraction(float(start)).limit_denominator(64)
    if begin < 0:
        raise ExportError("--from cannot be negative")
    if end is None:
        return begin, cycles
    stop = Fraction(float(end)).limit_denominator(64)
    if stop <= begin:
        raise ExportError("--to must be after --from")
    return begin, stop - begin


def export_song(patterns: dict, cps: float, *, mix=None, stems=None, stems_format: str = "wav", midi=None, roll=None,
                waveform=None, spectrogram=None, cycles=8, begin=0, section_label=None, loop: bool = False,
                check_loop: bool = False, loop_tags: bool = True, float32: bool = False, quality: float = 6.0,
                samplerate: int = 44100, log=print, progress=None) -> list:
    """Render a song to files.

    Parameters
    ----------
    patterns : dict
        ``{track name: pattern}`` for the tracks to include.
    cps : float
        The tempo in cycles per second.
    mix : str, optional
        File name of the full mix; the extension picks the format (``.wav``, ``.ogg``, ``.flac``, ``.mp3``).
    stems : str, optional
        Folder for one file per track.
    stems_format : {'wav', 'ogg', 'flac', 'mp3'}, default 'wav'
        The format of the stem files.
    midi : str, optional
        File name of a Standard MIDI File.
    roll : str, optional
        File name of a piano roll: ``.png`` is an image, anything else is text.
    waveform, spectrogram : str, optional
        File names (``.png``) of pictures of the rendered mix.
    cycles : number, default 8
        How much of the song to render.
    begin : number, default 0
        The first cycle to render (the start of a section, for example).
    section_label : str, optional
        The name of the section, only used in the progress message.
    loop : bool, default False
        Render a seamless loop: the tails of the end are wrapped round over the start.
    check_loop : bool, default False
        Report clicks or level jumps at the loop seam (needs ``loop``).
    loop_tags : bool, default True
        Write the loop points into the files that can hold them.
    float32 : bool, default False
        Write 32-bit float wav (nothing is clipped) and 24-bit flac.
    quality : float, default 6.0
        Quality from 0 to 10 for ogg and mp3.
    samplerate : int, default 44100
        The sample rate in hertz, between 8000 and 192000.
    log : callable, default print
        Called with each progress line (``"[pytidal] wrote ..."``).
    progress : callable, optional
        Called as ``progress(fraction, text)`` with how far along the export is.

    Returns
    -------
    list of str
        The paths of the files written.

    Raises
    ------
    ExportError
        If the request makes no sense (no tracks, no outputs, a bad sample rate or format) or a file cannot be written.
    """
    from . import audio

    if not patterns:
        raise ExportError("there is nothing to export: no tracks")
    if not (mix or stems or midi or roll or waveform or spectrogram):
        raise ExportError("nothing to export: choose at least one output")
    if not 8000 <= samplerate <= 192000:
        raise ExportError("the sample rate must be between 8000 and 192000")
    if check_loop and not loop:
        raise ExportError("checking the loop seam needs loop to be on")
    if stems_format not in ("wav", "ogg", "flac", "mp3"):
        raise ExportError(f"unknown stem format {stems_format!r}; use wav, ogg, flac or mp3")
    if float(cycles) <= 0:
        raise ExportError("the length must be more than 0 cycles")
    sr, bits = samplerate, 32 if float32 else 16
    written: list = []
    tick = progress or (lambda fraction, text: None)
    log(f"[pytidal] rendering {float(cycles):g} cycles{f' (section {section_label!r})' if section_label else ''}"
        f" at {cps:.4f} cps ({float(cycles) / cps:.1f} s, {sr} Hz){' as a seamless loop' if loop else ''}...")
    tag_loop = lambda wav: (0, len(wav)) if loop and loop_tags else None

    def report_seam(label, wav):
        if check_loop:
            from .loopcheck import check_loop as check

            log(f"[pytidal] {label}: {check(wav, sr).describe()}")

    def save(path, wav, **kw):
        try:
            audio.write_audio(path, wav, sr, bits=bits, quality=quality, loop=tag_loop(wav), **kw)
        except (ValueError, RuntimeError, OSError) as err:
            raise ExportError(str(err)) from err

    def folder_of(path):
        folder = os.path.dirname(os.path.abspath(path))
        os.makedirs(folder, exist_ok=True)

    steps = sum(bool(x) for x in (midi, roll, waveform or spectrogram, mix)) + (len(patterns) if stems else 0)
    done = 0

    def step(text):
        nonlocal done
        done += 1
        tick(done / max(steps, 1), text)

    if midi:
        from .midi import write_midi

        folder_of(midi)
        try:
            count = write_midi(midi, patterns, cycles, cps, begin)
        except ValueError as err:
            raise ExportError(str(err)) from err
        log(f"[pytidal] wrote {midi} ({count} notes, {len(patterns)} tracks)")
        written.append(midi)
        step("MIDI file")
    rendered = None
    if roll:
        from . import viz

        folder_of(roll)
        if roll.lower().endswith(".png"):
            viz.write_png(roll, viz.piano_roll_image(patterns, float(cycles), begin))
        else:
            with open(roll, "w", encoding="utf-8") as fh:
                fh.write(viz.piano_roll_text(patterns, float(cycles), begin) + "\n")
        log(f"[pytidal] wrote {roll}")
        written.append(roll)
        step("piano roll")
    if waveform or spectrogram:
        from . import viz

        rendered = audio.render(patterns, cycles, cps, sr=sr, begin=begin, loop=loop)
        if waveform:
            folder_of(waveform)
            viz.write_png(waveform, viz.waveform_image(rendered))
            log(f"[pytidal] wrote {waveform}")
            written.append(waveform)
        if spectrogram:
            folder_of(spectrogram)
            viz.write_png(spectrogram, viz.spectrogram_image(rendered, sr))
            log(f"[pytidal] wrote {spectrogram}")
            written.append(spectrogram)
        step("waveform and spectrogram")
    scale = 1.0                                   # how far the full mix was turned down; the stems get the same
    if mix:
        rendered = audio.render(patterns, cycles, cps, sr=sr, begin=begin, loop=loop, limit=False)
        scale = audio.fit_gain(rendered)
        if scale < 1.0:
            rendered = rendered * scale
            log(f"[pytidal] turned the mix down {-20 * math.log10(scale):.1f} dB so it does not clip")
        folder_of(mix)
        save(mix, rendered)
        log(f"[pytidal] wrote {mix}")
        written.append(mix)
        report_seam("mix", rendered)
        step("mix")
    if stems:
        os.makedirs(stems, exist_ok=True)
        for name, wav in audio.iter_tracks(patterns, cycles, cps, sr=sr, begin=begin, loop=loop):
            path = os.path.join(stems, f"{name}.{stems_format}")
            wav = wav * scale
            peak = float(abs(wav).max())
            save(path, wav)
            keeps_over_one = bits == 32 and stems_format == "wav"
            warn = "  CLIPPED: use --float with wav, or lower the gains" if peak > 1.0 and not keeps_over_one else ""
            log(f"[pytidal] wrote {path} (peak {peak:.2f}){warn}")
            written.append(path)
            report_seam(name, wav)
            step(f"stem {name}")
    return written
