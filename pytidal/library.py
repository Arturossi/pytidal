"""Download a sample pack from the internet into a cache folder, so ``samples("github:user/repo")`` can use it.

pytidal ships no samples. This module only fetches a pack that you name in your own song, and only audio files: nothing it
downloads is ever run. Check the licence of a pack before you use it for anything beyond your own listening.

Two kinds of source are understood:

* ``github:user/repo`` or ``github:user/repo/branch``: a public repository whose top-level folders are the sounds and
  whose files in them are the numbered takes (the layout of the TidalCycles ``Dirt-Samples`` pack).
* ``https://host/path/strudel.json``: a list of sounds in the JSON form Strudel uses, ``{"_base": "https://host/files/",
  "bd": ["bd/one.wav", "bd/two.wav"], "sn": "sn.wav"}``.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

API_BASE = "https://api.github.com"
RAW_BASE = "https://raw.githubusercontent.com"
EXTENSIONS = (".wav", ".flac", ".ogg", ".aif", ".aiff", ".mp3", ".opus")
TIMEOUT = 30
WORKERS = 8
_NAME = re.compile(r"[A-Za-z0-9_.-]+")


def cache_folder() -> Path:
    """Where downloaded packs are kept.

    Returns
    -------
    pathlib.Path
        ``PYTIDAL_CACHE/samples`` if that variable is set, else a ``pytidal/samples`` folder in your user cache
        (``%LOCALAPPDATA%`` on Windows, ``~/.cache`` elsewhere).
    """
    given = os.environ.get("PYTIDAL_CACHE")
    if given:
        return Path(given) / "samples"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "pytidal" / "samples"


def is_remote(spec) -> bool:
    """Whether ``spec`` names a pack to download rather than a local folder.

    Parameters
    ----------
    spec : object
        What was given to :func:`pytidal.samples`.

    Returns
    -------
    bool
        True for ``github:...`` and ``http(s)://...`` strings.
    """
    return isinstance(spec, str) and spec.startswith(("github:", "http://", "https://"))


def _open(url: str):
    """Open a URL; only https is allowed (plain http only for this computer, which the tests use)."""
    parts = urllib.parse.urlparse(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in ("127.0.0.1", "localhost")):
        raise ValueError(f"only https:// addresses are used for downloads, not {url!r}")
    request = urllib.request.Request(url, headers={"User-Agent": "pytidal"})
    return urllib.request.urlopen(request, timeout=TIMEOUT)


def _get_json(url: str):
    with _open(url) as response:
        return json.loads(response.read().decode("utf-8"))


def _sound_name(name: str) -> str | None:
    """A safe folder name for a sound, or None if the name should be skipped."""
    name = str(name).strip().lower()
    return name if _NAME.fullmatch(name) and name not in (".", "..") else None


def _safe_file(name: str) -> str | None:
    """A safe file name (no folders, an audio extension), or None."""
    name = str(name).replace("\\", "/").rsplit("/", 1)[-1]
    return name if _NAME.fullmatch(name) and name.lower().endswith(EXTENSIONS) and not name.startswith(".") else None


def plan(spec: str) -> tuple:
    """Work out what a source holds, without downloading any audio.

    Parameters
    ----------
    spec : str
        ``github:user/repo[/branch]`` or the address of a ``strudel.json``.

    Returns
    -------
    tuple
        ``(slug, files)``: a folder name for the cache and a list of ``(sound, file name, address, size or None)``.

    Raises
    ------
    ValueError
        If the source is written wrongly or holds no audio files.
    RuntimeError
        If it cannot be read (no network, no such repository).
    """
    files = []
    try:
        if spec.startswith("github:"):
            parts = spec[len("github:"):].strip("/").split("/", 2)
            if len(parts) < 2 or not all(_NAME.fullmatch(p) for p in parts[:2]):
                raise ValueError(f"write it as github:user/repo or github:user/repo/branch, not {spec!r}")
            user, repo = parts[0], parts[1]
            branch = parts[2] if len(parts) == 3 and _NAME.fullmatch(parts[2]) else None
            if branch is None:
                branch = _get_json(f"{API_BASE}/repos/{user}/{repo}")["default_branch"]
            tree = _get_json(f"{API_BASE}/repos/{user}/{repo}/git/trees/{branch}?recursive=1")
            if tree.get("truncated"):
                raise ValueError("that repository is too large to list; use a strudel.json for it instead")
            for entry in tree.get("tree", []):
                path = entry.get("path", "")
                folders = path.split("/")
                if entry.get("type") != "blob" or len(folders) != 2:      # sounds are the top-level folders
                    continue
                sound, file = _sound_name(folders[0]), _safe_file(folders[1])
                if sound and file:
                    files.append((sound, file, f"{RAW_BASE}/{user}/{repo}/{branch}/{urllib.parse.quote(path)}",
                                  entry.get("size")))
            slug = f"github-{user}-{repo}-{branch}".lower()
        else:
            manifest = _get_json(spec)
            base = manifest.get("_base", "") if isinstance(manifest, dict) else ""
            if not isinstance(manifest, dict):
                raise ValueError("a sample list must be a JSON object of sound names")
            if not base:
                base = spec.rsplit("/", 1)[0] + "/"
            for sound_raw, value in manifest.items():
                sound = _sound_name(sound_raw)
                if sound_raw.startswith("_") or not sound:
                    continue
                for path in value if isinstance(value, list) else [value]:
                    file = _safe_file(path) if isinstance(path, str) else None
                    if file:
                        files.append((sound, file, urllib.parse.urljoin(base, urllib.parse.quote(path)), None))
            slug = "url-" + hashlib.sha1(spec.encode()).hexdigest()[:12]
    except OSError as err:
        if hasattr(err, "close"):
            err.close()
        raise RuntimeError(f"could not read {spec}: {err}") from err
    except (KeyError, json.JSONDecodeError) as err:
        raise RuntimeError(f"{spec} did not answer the way a sample pack should ({err!r})") from err
    if not files:
        raise ValueError(f"no audio files ({', '.join(EXTENSIONS)}) found in {spec}")
    return slug, files


def _cached(spec: str) -> Path | None:
    """The cache folder of a pack that was downloaded before, if there is one."""
    if spec.startswith("github:"):
        parts = spec[len("github:"):].strip("/").split("/")
        if len(parts) >= 2:
            prefix = f"github-{parts[0]}-{parts[1]}-".lower()
            for folder in sorted(cache_folder().glob(prefix + "*")) if cache_folder().is_dir() else []:
                if folder.is_dir():
                    return folder
        return None
    folder = cache_folder() / ("url-" + hashlib.sha1(spec.encode()).hexdigest()[:12])
    return folder if folder.is_dir() else None


def fetch(spec: str, only=None, max_mb: float = 300, quiet: bool = False) -> Path:
    """Download a pack (what is not in the cache yet) and return its folder.

    Parameters
    ----------
    spec : str
        ``github:user/repo[/branch]`` or the address of a ``strudel.json``.
    only : iterable of str, optional
        Download just these sounds.
    max_mb : float, default 300
        Refuse to download more than this many megabytes in one go (the size is known beforehand for GitHub packs).
    quiet : bool, default False
        Do not print progress.

    Returns
    -------
    pathlib.Path
        The cache folder holding one sub-folder per sound, ready for :func:`pytidal.samples`.

    Raises
    ------
    ValueError
        If the source is wrong, holds none of the sounds in ``only``, or is bigger than ``max_mb``.
    RuntimeError
        If nothing could be downloaded and nothing is cached.
    """
    try:
        slug, files = plan(spec)
    except RuntimeError:                                  # offline? use what an earlier download left, if anything
        found = _cached(spec)
        if found is None:
            raise
        if not quiet:
            print(f"[pytidal] could not reach {spec}; using the copy in {found}")
        return found
    if only is not None:
        wanted = {str(name).lower() for name in only}
        files = [item for item in files if item[0] in wanted]
        if not files:
            raise ValueError(f"none of {sorted(wanted)} are in {spec}")
    root = cache_folder() / slug
    todo = [item for item in files
            if not (root / item[0] / item[1]).is_file() or (item[3] is not None and (root / item[0] / item[1]).stat().st_size != item[3])]
    known = sum(item[3] or 0 for item in todo)
    if known > max_mb * 1e6:
        raise ValueError(f"that would download {known / 1e6:.0f} MB, more than max_mb={max_mb:g}; "
                         f"pass only=[...] with the sounds you want, or a bigger max_mb")
    if todo and not quiet:
        print(f"[pytidal] downloading {len(todo)} files ({known / 1e6:.0f} MB) from {spec} to {root}")
    budget = {"left": max_mb * 1e6 - known}

    def one(item):
        sound, file, url, size = item
        target = root / sound / file
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        try:
            with _open(url) as response, open(part, "wb") as out:
                while True:
                    block = response.read(1 << 16)
                    if not block:
                        break
                    if size is None:                                  # a manifest does not say how big files are
                        budget["left"] -= len(block)
                        if budget["left"] < 0:
                            raise ValueError("over max_mb")
                    out.write(block)
            os.replace(part, target)
            return True
        except (OSError, ValueError) as err:
            if hasattr(err, "close"):                         # an HTTP error keeps its connection open until closed
                err.close()
            if part.exists():
                part.unlink()
            return False

    failed = 0
    if todo:
        with concurrent.futures.ThreadPoolExecutor(WORKERS) as pool:
            failed = sum(not ok for ok in pool.map(one, todo))
    have = sum(1 for item in files if (root / item[0] / item[1]).is_file())
    if not have:
        raise RuntimeError(f"nothing could be downloaded from {spec}")
    if failed and not quiet:
        print(f"[pytidal] {failed} of {len(todo)} files could not be downloaded (offline, over max_mb, or removed); "
              f"using the {have} that are here")
    return root
