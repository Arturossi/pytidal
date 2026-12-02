"""A minimal OSC 1.0 encoder (no dependencies) and a SuperDirt output sink.

OSC (Open Sound Control) is the message format SuperDirt listens to. Only the argument types pytidal needs are
supported: ints, floats, strings and blobs.

Examples
--------
>>> from pytidal.osc import encode_message, decode_message
>>> decode_message(encode_message("/hello", ["bd", 2, 0.5]))
('/hello', ['bd', 2, 0.5])
"""
from __future__ import annotations

import socket
import struct
import time

NTP_EPOCH_OFFSET = 2208988800  # seconds between 1900-01-01 and 1970-01-01


def _pad(b: bytes) -> bytes:
    return b + b"\0" * (-len(b) % 4)


def _osc_string(s: str) -> bytes:
    return _pad(s.encode("utf-8") + b"\0")


def encode_message(address: str, args) -> bytes:
    """Encode one OSC message.

    Parameters
    ----------
    address : str
        The address pattern, for example ``"/dirt/play"``.
    args : iterable
        The arguments: ``int`` (and ``bool``), ``float``, ``str`` or ``bytes``.

    Returns
    -------
    bytes
        The message, padded to a multiple of four bytes as OSC requires.

    Raises
    ------
    TypeError
        If an argument has a type OSC cannot carry here.
    """
    tags, data = ",", b""
    for a in args:
        if isinstance(a, bool):
            a = int(a)
        if isinstance(a, int):
            tags += "i"
            data += struct.pack(">i", a)
        elif isinstance(a, float):
            tags += "f"
            data += struct.pack(">f", a)
        elif isinstance(a, str):
            tags += "s"
            data += _osc_string(a)
        elif isinstance(a, (bytes, bytearray)):
            tags += "b"
            data += struct.pack(">i", len(a)) + _pad(bytes(a))
        else:
            raise TypeError(f"cannot encode {type(a).__name__} as OSC")
    return _osc_string(address) + _osc_string(tags) + data


def ntp_timetag(unix_time: float) -> bytes:
    """Convert a Unix time to an OSC (NTP) time tag.

    Parameters
    ----------
    unix_time : float
        Seconds since 1970-01-01.

    Returns
    -------
    bytes
        The 8-byte time tag: seconds since 1900 and a 32-bit fraction.
    """
    secs = int(unix_time)
    frac = int((unix_time - secs) * (1 << 32))
    return struct.pack(">II", secs + NTP_EPOCH_OFFSET, frac)


def encode_bundle(unix_time: float, messages) -> bytes:
    """Wrap messages in an OSC bundle that is to be played at a given time.

    Parameters
    ----------
    unix_time : float
        When the messages are due, in seconds since 1970-01-01.
    messages : iterable of bytes
        Messages made with :func:`encode_message`.

    Returns
    -------
    bytes
        The bundle.
    """
    out = b"#bundle\0" + ntp_timetag(unix_time)
    for m in messages:
        out += struct.pack(">i", len(m)) + m
    return out


def decode_message(data: bytes):
    """Read an OSC message back into an address and its arguments.

    A tiny decoder, used by the tests and handy for debugging. It understands ints, floats and strings.

    Parameters
    ----------
    data : bytes
        A message made by :func:`encode_message`.

    Returns
    -------
    tuple
        ``(address, [arguments])``.
    """

    def read_string(buf, pos):
        end = buf.index(b"\0", pos)
        return buf[pos:end].decode("utf-8"), (end + 4) & ~3

    address, pos = read_string(data, 0)
    tags, pos = read_string(data, pos)
    args = []
    for t in tags[1:]:
        if t == "i":
            args.append(struct.unpack_from(">i", data, pos)[0])
            pos += 4
        elif t == "f":
            args.append(struct.unpack_from(">f", data, pos)[0])
            pos += 4
        elif t == "s":
            s, pos = read_string(data, pos)
            args.append(s)
    return address, args


class SuperDirtSink:
    """Send events to SuperDirt (``/dirt/play``) the way TidalCycles does.

    Start SuperDirt in SuperCollider (``SuperDirt.start``); it listens on 127.0.0.1:57120.

    Parameters
    ----------
    host : str, default "127.0.0.1"
        Where SuperDirt runs.
    port : int, default 57120
        The port SuperDirt listens on.
    latency : float, default 0.1
        Seconds added to every time stamp so the messages arrive before they are due.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 57120, latency: float = 0.1):
        self.addr = (host, port)
        self.latency = latency
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def handle(self, ev) -> None:
        """Send one scheduled event to SuperDirt.

        Parameters
        ----------
        ev : SchedEvent
            The event; its controls are sent as name/value pairs together with the cycle, tempo and duration.
        """
        from .controls import as_params, is_control_only

        params = as_params(ev.value)
        if is_control_only(params):                       # a MIDI message (nrpn): SuperDirt would play a default sound for it
            return
        args = ["cps", float(ev.cps), "cycle", float(ev.cycle), "delta", float(ev.duration),
                "orbit", int(params.pop("orbit", 0))]
        for k, v in params.items():
            if isinstance(v, bool):
                v = int(v)
            args += [k, float(v) if isinstance(v, (int, float)) else str(v)]
        wall = ev.time + (time.time() - time.perf_counter()) + self.latency
        msg = encode_message("/dirt/play", args)
        self.sock.sendto(encode_bundle(wall, [msg]), self.addr)

    def close(self) -> None:
        """Close the network socket."""
        self.sock.close()
