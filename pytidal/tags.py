r"""Loop-point metadata for exported files, written without any extra dependency.

=====  =====================================================================================
WAV    a standard ``smpl`` chunk with one forward loop (sample loop start and end)
OGG    Vorbis comments ``LOOPSTART=<first sample>`` and ``LOOPLENGTH=<number of samples>``
FLAC   the same two Vorbis comments, in the FLAC metadata block
MP3    no widely used loop tag exists, so nothing is written
=====  =====================================================================================

Game engines and samplers read these to repeat a piece without a gap; :func:`mark_loop` is the one entry point.

Examples
--------
>>> import os, tempfile, wave
>>> from pytidal.tags import add_wav_loop, read_wav_loop
>>> path = os.path.join(tempfile.mkdtemp(), "loop.wav")
>>> with wave.open(path, "wb") as w:
...     w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\0\0" * 800)
>>> add_wav_loop(path, 0, 800, 8000)
>>> read_wav_loop(path)
(0, 799)
"""
from __future__ import annotations

import struct
from pathlib import Path


# ---- WAV ---------------------------------------------------------------------------------------------------
def _wav_chunks(raw: bytes):
    """Yield (id, start_of_chunk_header, data_start, size) for every chunk of a RIFF/WAVE file."""
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    pos = 12
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack_from("<I", raw, pos + 4)[0]
        yield cid, pos, pos + 8, size
        pos += 8 + size + (size & 1)


def add_wav_loop(path: str, start: int, length: int, sample_rate: int) -> None:
    """Mark a stretch of a WAV file as a loop.

    Parameters
    ----------
    path : str
        The WAV file; it is rewritten with a ``smpl`` chunk (an old one is replaced, the audio is not touched).
    start : int
        The first sample of the loop.
    length : int
        The number of samples in the loop.
    sample_rate : int
        The sample rate of the file, in hertz.

    Raises
    ------
    ValueError
        If the file is not a WAV file.
    """
    raw = Path(path).read_bytes()
    keep = bytearray(raw[:12])
    for cid, head, data, size in _wav_chunks(raw):
        if cid != b"smpl":
            keep += raw[head: data + size + (size & 1)]
    body = struct.pack("<9I", 0, 0, int(round(1e9 / sample_rate)), 60, 0, 0, 0, 1, 0)
    body += struct.pack("<6I", 0, 0, int(start), int(start + length - 1), 0, 0)   # id, forward, start, end, -, endless
    keep += b"smpl" + struct.pack("<I", len(body)) + body
    keep[4:8] = struct.pack("<I", len(keep) - 8)
    Path(path).write_bytes(bytes(keep))


def read_wav_loop(path: str):
    """Read the loop points of a WAV file.

    Parameters
    ----------
    path : str
        The WAV file.

    Returns
    -------
    tuple of int or None
        ``(first sample, last sample)`` of the first loop in the ``smpl`` chunk, or ``None`` if there is none.

    Raises
    ------
    ValueError
        If the file is not a WAV file.
    """
    raw = Path(path).read_bytes()
    for cid, head, data, size in _wav_chunks(raw):
        if cid == b"smpl":
            count = struct.unpack_from("<I", raw, data + 28)[0]
            if count:
                _id, _kind, first, last = struct.unpack_from("<IIII", raw, data + 36)
                return first, last
    return None


# ---- Vorbis comments (shared by Ogg and FLAC) ------------------------------------------------------------------
def _parse_comments(data: bytes):
    """(vendor, [comment strings]) from the body of a Vorbis comment block."""
    vendor_len = struct.unpack_from("<I", data, 0)[0]
    vendor = data[4:4 + vendor_len]
    pos = 4 + vendor_len
    count = struct.unpack_from("<I", data, pos)[0]
    pos += 4
    items = []
    for _ in range(count):
        n = struct.unpack_from("<I", data, pos)[0]
        items.append(data[pos + 4: pos + 4 + n].decode("utf-8", "replace"))
        pos += 4 + n
    return vendor, items


def _merge(items: list, new: dict) -> list:
    """Replace comments whose key matches (ignoring case), then add the new ones."""
    drop = {k.upper() for k in new}
    kept = [c for c in items if c.split("=", 1)[0].upper() not in drop]
    return kept + [f"{k}={v}" for k, v in new.items()]


def _build_comments(vendor: bytes, items: list) -> bytes:
    out = struct.pack("<I", len(vendor)) + vendor + struct.pack("<I", len(items))
    for c in items:
        b = c.encode("utf-8")
        out += struct.pack("<I", len(b)) + b
    return out


# ---- FLAC ---------------------------------------------------------------------------------------------------
def _flac_blocks(raw: bytes):
    if raw[:4] != b"fLaC":
        raise ValueError("not a FLAC file")
    pos, blocks = 4, []
    while True:
        header = raw[pos]
        size = int.from_bytes(raw[pos + 1: pos + 4], "big")
        blocks.append([header & 0x7F, raw[pos + 4: pos + 4 + size]])
        pos += 4 + size
        if header & 0x80:
            return blocks, raw[pos:]


def set_flac_comments(path: str, comments: dict) -> None:
    """Set Vorbis comments in a FLAC file.

    Parameters
    ----------
    path : str
        The FLAC file; it is rewritten with the comments, the audio frames are kept bit for bit.
    comments : dict
        ``{key: value}``; a comment with the same key (ignoring case) is replaced.

    Raises
    ------
    ValueError
        If the file is not a FLAC file.
    """
    raw = Path(path).read_bytes()
    blocks, audio = _flac_blocks(raw)
    for block in blocks:
        if block[0] == 4:
            vendor, items = _parse_comments(block[1])
            block[1] = _build_comments(vendor, _merge(items, comments))
            break
    else:
        blocks.insert(1, [4, _build_comments(b"pytidal", _merge([], comments))])
    out = bytearray(b"fLaC")
    for i, (kind, data) in enumerate(blocks):
        out += bytes([kind | (0x80 if i == len(blocks) - 1 else 0)]) + len(data).to_bytes(3, "big") + data
    Path(path).write_bytes(bytes(out) + audio)


def read_flac_comments(path: str) -> list:
    """Read the Vorbis comments of a FLAC file.

    Parameters
    ----------
    path : str
        The FLAC file.

    Returns
    -------
    list of str
        The comments as ``"KEY=value"`` strings (empty if there are none).
    """
    blocks, _ = _flac_blocks(Path(path).read_bytes())
    for kind, data in blocks:
        if kind == 4:
            return _parse_comments(data)[1]
    return []


# ---- Ogg Vorbis ---------------------------------------------------------------------------------------------
def _crc_table():
    table = []
    for i in range(256):
        r = i << 24
        for _ in range(8):
            r = ((r << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if r & 0x80000000 else (r << 1) & 0xFFFFFFFF
        table.append(r)
    return table


_CRC = _crc_table()


def _ogg_crc(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC[((crc >> 24) & 0xFF) ^ b]
    return crc


def _read_pages(raw: bytes) -> list:
    pages, pos = [], 0
    while pos < len(raw):
        if raw[pos:pos + 4] != b"OggS":
            raise ValueError("not an Ogg file")
        nseg = raw[pos + 26]
        table = list(raw[pos + 27: pos + 27 + nseg])
        end = pos + 27 + nseg + sum(table)
        pages.append({"raw": raw[pos:end], "type": raw[pos + 5], "granule": raw[pos + 6: pos + 14],
                      "serial": raw[pos + 14: pos + 18], "seq": struct.unpack_from("<I", raw, pos + 18)[0],
                      "table": table, "body": raw[pos + 27 + nseg: end]})
        pos = end
    return pages


def _make_page(serial: bytes, seq: int, kind: int, granule: bytes, table: list, body: bytes) -> bytes:
    head = (b"OggS\0" + bytes([kind]) + granule + serial + struct.pack("<I", seq) + b"\0\0\0\0"
            + bytes([len(table)]) + bytes(table))
    page = head + body
    return page[:22] + struct.pack("<I", _ogg_crc(page)) + page[26:]


def _paginate(packets: list, serial: bytes, seq0: int) -> list:
    """Lay packets out on pages of at most 255 segments; a packet may continue onto the next page."""
    segments = []                           # (bytes, ends a packet)
    for pkt in packets:
        n = len(pkt) // 255
        for i in range(n):
            segments.append((pkt[i * 255:(i + 1) * 255], False))
        segments.append((pkt[n * 255:], True))
    pages, seq, continued = [], seq0, False
    for i in range(0, len(segments), 255):
        chunk = segments[i:i + 255]
        table = [len(s) for s, _ in chunk]
        completes = any(done for _, done in chunk)
        granule = b"\0" * 8 if completes else b"\xff" * 8
        pages.append(_make_page(serial, seq, 0x01 if continued else 0, granule, table,
                                b"".join(s for s, _ in chunk)))
        continued = not chunk[-1][1]
        seq += 1
    return pages


def _ogg_header_packets(pages: list):
    """The three Vorbis header packets and how many pages they occupy."""
    packets, current, used = [], b"", 0
    for page in pages:
        used += 1
        pos = 0
        for size in page["table"]:
            current += page["body"][pos: pos + size]
            pos += size
            if size < 255:
                packets.append(current)
                current = b""
        if len(packets) >= 3:
            if current:
                raise ValueError("unexpected Ogg layout: audio starts mid-page")
            return packets[:3], used
    raise ValueError("no Vorbis headers found")


def set_ogg_comments(path: str, comments: dict) -> None:
    """Set Vorbis comments on an Ogg Vorbis file, keeping the audio bit for bit.

    Parameters
    ----------
    path : str
        The Ogg Vorbis file; it is rewritten (page numbers and checksums are redone when the header grows).
    comments : dict
        ``{key: value}``; a comment with the same key (ignoring case) is replaced.

    Raises
    ------
    ValueError
        If the file is not an Ogg Vorbis file.
    """
    raw = Path(path).read_bytes()
    pages = _read_pages(raw)
    (ident, comment, setup), used = _ogg_header_packets(pages)
    if comment[:7] != b"\x03vorbis":
        raise ValueError("not an Ogg Vorbis file")
    vendor, items = _parse_comments(comment[7:-1])      # the last byte is the framing bit
    new_comment = b"\x03vorbis" + _build_comments(vendor, _merge(items, comments)) + b"\x01"
    serial = pages[0]["serial"]
    header_pages = _paginate([new_comment, setup], serial, 1)
    audio = pages[used:]
    shift = 1 + len(header_pages) - used
    out = [pages[0]["raw"]] + header_pages
    for page in audio:
        if shift == 0:
            out.append(page["raw"])
        else:                                           # page numbers changed: renumber and redo the checksum
            data = bytearray(page["raw"])
            data[18:22] = struct.pack("<I", page["seq"] + shift)
            data[22:26] = b"\0\0\0\0"
            data[22:26] = struct.pack("<I", _ogg_crc(bytes(data)))
            out.append(bytes(data))
    Path(path).write_bytes(b"".join(out))


def read_ogg_comments(path: str) -> list:
    """Read the Vorbis comments of an Ogg Vorbis file.

    Parameters
    ----------
    path : str
        The Ogg Vorbis file.

    Returns
    -------
    list of str
        The comments as ``"KEY=value"`` strings.
    """
    pages = _read_pages(Path(path).read_bytes())
    (_, comment, _), _ = _ogg_header_packets(pages)
    return _parse_comments(comment[7:-1])[1]


# ---- one entry point ----------------------------------------------------------------------------------------
def mark_loop(path: str, extension: str, start: int, length: int, sample_rate: int) -> bool:
    """Write loop points into a file that was just created.

    Parameters
    ----------
    path : str
        The file.
    extension : str
        Its type, with the dot (``".wav"``, ``".ogg"``, ``".flac"``); the case does not matter.
    start : int
        The first sample of the loop.
    length : int
        The number of samples in the loop.
    sample_rate : int
        The sample rate in hertz (only the WAV chunk needs it).

    Returns
    -------
    bool
        ``True`` if the loop points were written; ``False`` if that type has no loop tag (mp3).
    """
    ext = extension.lower()
    if ext == ".wav":
        add_wav_loop(path, start, length, sample_rate)
    elif ext == ".ogg":
        set_ogg_comments(path, {"LOOPSTART": start, "LOOPLENGTH": length})
    elif ext == ".flac":
        set_flac_comments(path, {"LOOPSTART": start, "LOOPLENGTH": length})
    else:
        return False
    return True
