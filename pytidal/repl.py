"""Command line: an interactive REPL, or a file that is re-run whenever you save it.

.. code-block:: console

   python -m pytidal                         # REPL, prints events
   python -m pytidal --sink osc              # REPL, plays through SuperDirt
   python -m pytidal song.py --watch --sink audio
   python -m pytidal song.py --gui           # editor, piano roll and player in the browser
   python -m pytidal song.py --render out.wav --cycles 16
"""
from __future__ import annotations

import argparse
import code
import os
import signal
import time
import traceback

from . import __version__


def make_sink(name: str, midi_port: str | None = None, midi_clock: bool = False):
    """Make the output that notes are sent to.

    Parameters
    ----------
    name : {'print', 'osc', 'audio', 'pulse', 'midi'}
        ``print`` writes the events to the terminal, ``osc`` plays through SuperDirt, ``audio`` through the built-in synth
        (PortAudio, falling back to PulseAudio), ``pulse`` through PulseAudio, ``midi`` to a MIDI port.
    midi_port : str, optional
        The MIDI port to open when ``name`` is ``midi``.
    midi_clock : bool, default False
        With ``midi``: also send MIDI clock, start, stop and song position.

    Returns
    -------
    object
        A sink: something with ``handle(event)`` and ``close()``.

    Raises
    ------
    SystemExit
        With a message, if the sink cannot be opened or the name is unknown.
    """
    if name == "print":
        from .scheduler import PrintSink

        return PrintSink()
    if name == "osc":
        from .osc import SuperDirtSink

        return SuperDirtSink()
    if name == "audio":
        from .audio import LiveAudioSink, PulseSink

        try:
            return LiveAudioSink()
        except RuntimeError as first:
            try:  # e.g. WSL: no PortAudio device, but WSLg gives us PulseAudio
                sink = PulseSink()
                print("[pytidal] PortAudio unavailable, playing through PulseAudio (pacat)")
                return sink
            except RuntimeError as second:
                raise SystemExit(f"pytidal: {first}\npytidal: PulseAudio fallback also failed: {second}")
    if name == "midi":
        from .midi import MidiSink

        try:
            sink = MidiSink(midi_port, clock=midi_clock)
        except RuntimeError as err:
            raise SystemExit(f"pytidal: {err}")
        print(f"[pytidal] MIDI output: {sink.out.name}")
        return sink
    if name == "pulse":
        from .audio import PulseSink

        try:
            return PulseSink()
        except RuntimeError as e:
            raise SystemExit(f"pytidal: {e}")
    raise SystemExit(f"unknown sink {name!r}")


def build_namespace(sched) -> dict:
    """Make the names a song file can use.

    Parameters
    ----------
    sched : Scheduler
        The scheduler the tracks (``d1`` ... ``d12``) and the commands belong to.

    Returns
    -------
    dict
        The namespace: everything exported by ``pytidal``, ``d1`` to ``d12`` (set a track), ``hush``, ``goto``, ``loop``,
        ``unloop``, ``where``, ``sections``, ``mute``, ``unmute``, ``solo``, ``unsolo``, ``tracks``, ``cps``/``setcps``,
        ``play``, ``render``, ``write_wav`` and ``scheduler``.

    Examples
    --------
    >>> from pytidal import ListSink, Scheduler
    >>> from pytidal.repl import build_namespace
    >>> sched = Scheduler(ListSink(), cps=1.0)
    >>> ns = build_namespace(sched)
    >>> ns["d1"](ns["s"]("bd")); sorted(sched.patterns)
    ['d1']
    """
    from . import __all__ as names
    from . import audio
    import pytidal

    ns = {n: getattr(pytidal, n) for n in names}
    for i in range(1, 13):
        ns[f"d{i}"] = lambda pattern, _name=f"d{i}": sched.set(_name, pattern)
        ns[f"d{i}"].__name__ = f"d{i}"
    ns.update(
        hush=sched.hush,
        goto=sched.goto,
        loop=sched.loop,
        unloop=sched.unloop,
        where=lambda: print(sched.where()),
        sections=lambda: print(sched.sections()),
        mute=sched.mute,
        unmute=sched.unmute,
        solo=sched.solo,
        unsolo=sched.unsolo,
        tracks=lambda: print(sched.tracks()),
        cps=sched.set_cps,
        setcps=sched.set_cps,
        play=audio.play,
        render=audio.render,
        write_wav=audio.write_wav,
        scheduler=sched,
    )
    return ns


def run_file(path: str, ns: dict) -> None:
    """Run a song file in a namespace, printing any error instead of raising it.

    Parameters
    ----------
    path : str
        The file.
    ns : dict
        The namespace to run it in (see :func:`build_namespace`). If it holds a ``scheduler``, the section names are cleared
        first, because the file names its sections afresh every time it runs.
    """
    sched = ns.get("scheduler")
    if sched is not None:
        sched.clear_marks()          # the file names its sections afresh every time it runs
    try:
        with open(path, encoding="utf-8") as fh:
            exec(compile(fh.read(), path, "exec"), ns)
        print(f"[pytidal] ran {path}")
    except Exception:
        traceback.print_exc()


def main(argv=None) -> int:
    """The ``pytidal`` command.

    Parameters
    ----------
    argv : list of str, optional
        The command line without the program name (``sys.argv[1:]`` by default).

    Returns
    -------
    int
        The exit status.
    """
    ap = argparse.ArgumentParser(prog="pytidal", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file", nargs="?", help="python file defining d1(...), d2(...) patterns")
    ap.add_argument("--sink", choices=["print", "osc", "audio", "pulse", "midi"], default=None,
                    help="where the notes go (default print; audio with --gui)")
    ap.add_argument("--gui", action="store_true",
                    help="open the browser front end: code editor, piano roll and player (needs a song file or starts empty)")
    ap.add_argument("--port", type=int, default=8765, help="with --gui: the port of the local web page (default 8765)")
    ap.add_argument("--no-browser", action="store_true", help="with --gui: print the link but do not open the browser")
    ap.add_argument("--play", action="store_true", help="with --gui: start playing at once (default: wait for play)")
    ap.add_argument("--samples", metavar="DIR", action="append",
                    help="a folder of your own sounds (subfolders are sound names); can be given more than once")
    ap.add_argument("--midi", metavar="OUT.mid", help="write the song as a Standard MIDI File (one track per dN)")
    ap.add_argument("--piano-roll", metavar="OUT", help="draw the notes: OUT.png is an image, OUT.txt a text piano roll")
    ap.add_argument("--waveform", metavar="OUT.png", help="draw the waveform of the rendered mix")
    ap.add_argument("--spectrogram", metavar="OUT.png", help="draw the spectrogram (frequencies over time) of the mix")
    ap.add_argument("--midi-clock", action="store_true",
                    help="with --sink midi: also send MIDI clock, start, stop and song position, so drum machines and other gear follow the tempo")
    ap.add_argument("--midi-in", nargs="?", const="", metavar="NAME",
                    help="listen to a MIDI controller (part of its name; the first when omitted) so cc(74) and the like follow its knobs")
    ap.add_argument("--midi-clock-in", nargs="?", const="", metavar="NAME",
                    help="follow the tempo and Start/Stop of other MIDI gear (part of its name; the first when omitted)")
    ap.add_argument("--version", action="version", version=f"pytidal {__version__}")
    ap.add_argument("--keep-playing", action="store_true",
                    help="with --gui: keep playing after the browser window is closed (by default it pauses after 5 seconds)")
    ap.add_argument("--link", action="store_true",
                    help="join an Ableton Link session: follow its tempo and start on its next bar (needs LinkPython-extern)")
    ap.add_argument("--midi-port", metavar="NAME", help="with --sink midi: the MIDI output to play on (part of its name)")
    ap.add_argument("--cps", type=float, default=0.5, help="cycles per second (default 0.5)")
    ap.add_argument("--watch", action="store_true", help="re-run FILE every time it is saved")
    ap.add_argument("--render", metavar="OUT.wav", help="render FILE offline to a WAV instead of playing")
    ap.add_argument("--cycles", type=float, default=8, help="cycles to render with --render/--stems (default 8)")
    ap.add_argument("--stems", metavar="DIR", help="also write one WAV per track (d1, d2, ...) into DIR")
    ap.add_argument("--loop", action="store_true",
                    help="render a seamless loop: tails from the end wrap round over the start")
    ap.add_argument("--check-loop", action="store_true",
                    help="with --loop: report clicks or level jumps where the end joins the start")
    ap.add_argument("--float", action="store_true",
                    help="write 32-bit float WAVs (no clipping) instead of 16-bit; 24-bit for FLAC")
    ap.add_argument("--format", choices=["wav", "ogg", "flac", "mp3"], default="wav",
                    help="file type for --stems (--render uses the extension of its file name)")
    ap.add_argument("--quality", type=float, default=6.0,
                    help="0..10 for ogg and mp3 (10 = best, default 6)")
    ap.add_argument("--samplerate", type=int, default=44100, metavar="HZ",
                    help="sample rate of the files, e.g. 48000 (default 44100); rendered natively, not resampled")
    ap.add_argument("--mute", metavar="d3,d4", help="with --render/--stems: leave these tracks out")
    ap.add_argument("--solo", metavar="d1", help="with --render/--stems: render only these tracks")
    ap.add_argument("--section", metavar="NAME",
                    help="with --render/--stems: render only this named section of the song (see arrange)")
    ap.add_argument("--from", dest="range_from", type=float, metavar="CYCLE",
                    help="with --render/--stems: start at this cycle (with --to, render that range of cycles)")
    ap.add_argument("--to", dest="range_to", type=float, metavar="CYCLE",
                    help="with --render/--stems: stop at this cycle (a range like --from 8 --to 16)")
    ap.add_argument("--doctor", action="store_true",
                    help="check what is installed (audio output, mido, soundfile, soundfont, ...) and how to fix what is missing")
    ap.add_argument("--no-loop-tags", action="store_true",
                    help="with --loop, do not store loop points in wav/ogg/flac files")
    ap.add_argument("--soundfont", metavar="FILE.sf2",
                    help="play the gm_* sounds from this General MIDI soundfont instead of the built-in synthesis")
    ap.add_argument("--soundfont-mono", action="store_true",
                    help="with --soundfont: mix each soundfont note to mono before panning (default keeps the stereo image)")
    args = ap.parse_args(argv)
    if args.doctor:
        from .doctor import main as doctor

        return doctor()
    for folder in args.samples or []:
        from .samples import samples

        try:
            samples(folder)
        except (OSError, ValueError) as err:
            raise SystemExit(f"pytidal: {err}")
    if args.soundfont:
        from .audio import set_soundfont
        from .sf2 import SoundFontError

        try:
            set_soundfont(args.soundfont, stereo=not args.soundfont_mono)
        except SoundFontError as err:
            raise SystemExit(f"pytidal: {err}")

    from .scheduler import PrintSink, Scheduler

    drawings = args.piano_roll or args.waveform or args.spectrogram
    if args.render or args.stems or args.midi or drawings:
        if not args.file:
            raise SystemExit("--render / --stems / --midi / --piano-roll / --waveform / --spectrogram need a FILE")
        sched = Scheduler(PrintSink(), cps=args.cps)
        run_file(args.file, build_namespace(sched))
        if not sched.patterns:
            raise SystemExit("pytidal: the file did not set any d1(...), d2(...) pattern")
        cps = sched.clock.cps
        names = sorted(sched.patterns, key=lambda k: (len(k), k))      # d1, d2, ..., d10
        split = lambda text: [n.strip() for n in text.split(",") if n.strip()]
        if args.mute:
            sched.mute(*split(args.mute))
        if args.solo:
            sched.solo(*split(args.solo))
        names = [n for n in names if sched.audible(n)]                # also honours mute(...) lines in the file
        if not names:
            raise SystemExit("pytidal: every track is muted (check --mute / --solo and mute(...) in the file)")
        from .export import ExportError, export_song, range_span, section_span

        patterns = {n: sched.patterns[n] for n in names}
        try:
            if args.range_from is not None or args.range_to is not None:
                if args.section:
                    raise ExportError("use either --section or --from/--to, not both")
                begin, cycles = range_span(args.range_from, args.range_to, args.cycles)
                label = f"cycles {float(begin):g} to {float(begin + cycles):g}"
            else:
                begin, cycles = section_span(sched._sections(), args.section, args.cycles, list(sched.marks))
                label = args.section
            export_song(patterns, cps, mix=args.render, stems=args.stems, stems_format=args.format, midi=args.midi,
                        roll=args.piano_roll, waveform=args.waveform, spectrogram=args.spectrogram, cycles=cycles,
                        begin=begin, section_label=label, loop=args.loop, check_loop=args.check_loop,
                        loop_tags=not args.no_loop_tags, float32=args.float, quality=args.quality,
                        samplerate=args.samplerate)
        except ExportError as err:
            raise SystemExit(f"pytidal: {err}")
        return 0

    sched = Scheduler(make_sink(args.sink or ("audio" if args.gui else "print"), args.midi_port, args.midi_clock), cps=args.cps)
    ns = build_namespace(sched)
    if args.link:
        from .linksync import LinkSync

        try:
            LinkSync(sched)                       # registers itself as sched.link
        except RuntimeError as err:
            raise SystemExit(f"pytidal: {err}")
        print("[pytidal] Ableton Link: following the shared tempo; the song starts on the next bar")
    if args.midi_clock_in is not None:
        from .midi import MidiClockIn

        try:
            clock_in = MidiClockIn(sched, args.midi_clock_in or None)
        except RuntimeError as err:
            raise SystemExit(f"pytidal: {err}")
        print(f"[pytidal] following the MIDI clock from: {clock_in.name}")
    if args.midi_in is not None:
        from .midi import MidiControlIn

        try:
            control_in = MidiControlIn(args.midi_in or None)
        except RuntimeError as err:
            raise SystemExit(f"pytidal: {err}")
        print(f"[pytidal] MIDI controls from: {control_in.name} (use cc(number) in your patterns)")

    def on_sigterm(*_):  # `kill` / closing the terminal: shut the sound sink down cleanly
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, on_sigterm)
    except (ValueError, OSError):  # not the main thread (e.g. under test)
        pass
    sched.start()
    try:
        if args.gui:
            from .web import Gui

            gui = Gui(sched, ns, args.file, port=args.port, idle_pause=None if args.keep_playing else 5.0)
            try:
                link = gui.start()
            except OSError as err:
                raise SystemExit(f"pytidal: {err}")
            if args.file:                      # run it through the page's own runner, so playing notes can be traced to the text
                result = gui.run_file()
                if result.get("output"):
                    print(result["output"], end="")
                if result["ok"]:
                    print(f"[pytidal] ran {args.file}")
                else:
                    print(f"[pytidal] {args.file}: {result['error']['message']} (line {result['error']['line']})")
            if not args.play:                  # the page opens with the song loaded and waiting: press play (or Space)
                sched.rewind()
                sched.pause()
            print(f"[pytidal] open {link}")
            print("[pytidal] the link carries a secret token; keep it to yourself. Ctrl+C stops everything.")
            if not args.no_browser:
                import webbrowser

                webbrowser.open(link)
            while True:
                time.sleep(1)
        elif args.file:
            run_file(args.file, ns)
            if args.watch:
                mtime = os.path.getmtime(args.file)
                while True:
                    time.sleep(0.25)
                    now = os.path.getmtime(args.file)
                    if now != mtime:
                        mtime = now
                        run_file(args.file, ns)
            else:
                while True:
                    time.sleep(1)
        else:
            banner = ("pytidal live coding. Try:  d1(s('bd sn').fast(2))   hush()   cps(0.6)\n"
                      "mute('d1')   unmute()   solo('d2')   unsolo()   tracks()\n"
                      "goto('chorus')   loop('chorus')   unloop()   where()   sections()\n"
                      "Ctrl+Z then Enter (Windows) / Ctrl+D quits.")
            code.interact(banner=banner, local=ns)
    except KeyboardInterrupt:
        pass
    finally:
        sched.stop()
        close = getattr(sched.sink, "close", None)
        if close:
            close()
    return 0
