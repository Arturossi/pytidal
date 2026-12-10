"""Downloading sample packs: against a small web server on this computer, never the real internet."""
import http.server
import io
import json
import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest import mock

from pytidal import library, samples as samples_function


def wav(seconds=0.05):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(b"\x01\x00" * int(44100 * seconds))
    return out.getvalue()


class Server:
    """Serves a dict of path -> bytes and counts the requests."""

    def __init__(self, routes):
        self.routes, self.hits = routes, []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                owner.hits.append(self.path)
                body = owner.routes.get(self.path.split("?")[0])
                if body is None:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def github_routes(files, branch="main"):
    tree = [{"path": path, "type": "blob", "size": len(data)} for path, data in files.items()]
    tree.append({"path": "bd", "type": "tree"})
    routes = {"/repos/me/pack": json.dumps({"default_branch": branch}).encode(),
              f"/repos/me/pack/git/trees/{branch}": json.dumps({"tree": tree}).encode()}
    routes.update({f"/me/pack/{branch}/{path}": data for path, data in files.items()})
    return routes


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.cache = tempfile.mkdtemp()
        self.patches = [mock.patch.dict(os.environ, {"PYTIDAL_CACHE": self.cache})]
        for p in self.patches:
            p.start()
        samples_function(None)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        samples_function(None)

    def serve(self, routes):
        server = Server(routes)
        self.addCleanup(server.close)
        for name in ("API_BASE", "RAW_BASE"):
            patch = mock.patch.object(library, name, server.base)
            patch.start()
            self.addCleanup(patch.stop)
        return server

    def test_a_github_pack_is_downloaded_and_registered(self):
        files = {"bd/a.wav": wav(), "bd/b.wav": wav(), "sn/x.wav": wav(), "readme.md": b"hi", "bd/notes.txt": b"x",
                 "deep/er/c.wav": wav()}
        self.serve(github_routes(files))
        found = samples_function("github:me/pack", quiet=True)
        self.assertEqual(found, {"bd": 2, "sn": 1})                      # text files and deeper folders are ignored
        self.assertTrue((library.cache_folder() / "github-me-pack-main" / "bd" / "a.wav").is_file())

    def test_a_second_call_downloads_nothing_again(self):
        server = self.serve(github_routes({"bd/a.wav": wav(), "sn/x.wav": wav()}))
        samples_function("github:me/pack", quiet=True)
        before = len([h for h in server.hits if h.endswith(".wav")])
        samples_function("github:me/pack", quiet=True)
        self.assertEqual(before, 2)
        self.assertEqual(len([h for h in server.hits if h.endswith(".wav")]), before)

    def test_only_takes_just_those_sounds(self):
        self.serve(github_routes({"bd/a.wav": wav(), "sn/x.wav": wav(), "hh/y.wav": wav()}))
        self.assertEqual(samples_function("github:me/pack/main", only=["sn"], quiet=True), {"sn": 1})
        with self.assertRaises(ValueError):
            samples_function("github:me/pack/main", only=["nothing"], quiet=True)

    def test_a_pack_over_the_limit_is_refused_before_downloading(self):
        server = self.serve(github_routes({"bd/a.wav": wav(2)}))
        with self.assertRaisesRegex(ValueError, "max_mb"):
            samples_function("github:me/pack", max_mb=0.01, quiet=True)
        self.assertFalse([h for h in server.hits if h.endswith(".wav")])

    def test_a_strudel_json_list_is_downloaded(self):
        server = self.serve({"/pack/strudel.json": json.dumps(
            {"_base": "PLACEHOLDER", "kick": ["k/one.wav", "k/two.wav"], "snare": "sn.wav", "_other": 5}).encode(),
            "/files/k/one.wav": wav(), "/files/k/two.wav": wav(), "/files/sn.wav": wav()})
        server.routes["/pack/strudel.json"] = json.dumps(
            {"_base": server.base + "/files/", "kick": ["k/one.wav", "k/two.wav"], "snare": "sn.wav", "_other": 5}).encode()
        self.assertEqual(samples_function(server.base + "/pack/strudel.json", quiet=True), {"kick": 2, "snare": 1})

    def test_hostile_names_and_non_audio_are_never_written(self):
        server = self.serve({"/p/strudel.json": b"{}"})
        server.routes["/p/strudel.json"] = json.dumps({
            "_base": server.base + "/f/", "..": ["a.wav"], "ok": ["../../evil.wav", "..\\evil.wav", "tool.exe", "fine.wav"],
            "c:bad": ["x.wav"]}).encode()
        server.routes["/f/fine.wav"] = wav()
        found = samples_function(server.base + "/p/strudel.json", quiet=True)
        self.assertEqual(found, {"ok": 1})
        written = [p.relative_to(self.cache).as_posix() for p in Path(self.cache).rglob("*") if p.is_file()]
        self.assertEqual(len(written), 1)
        self.assertTrue(written[0].endswith("/ok/fine.wav"))

    def test_only_https_is_used_for_real_addresses(self):
        with self.assertRaisesRegex(ValueError, "https"):
            library._open("http://example.com/x.wav")
        with self.assertRaisesRegex(ValueError, "github:user/repo"):
            library.plan("github:justone")

    def test_offline_uses_the_earlier_download(self):
        self.serve(github_routes({"bd/a.wav": wav()}))
        samples_function("github:me/pack", quiet=True)
        samples_function(None)
        with mock.patch.object(library, "_open", side_effect=OSError("offline")):
            self.assertEqual(samples_function("github:me/pack", quiet=True), {"bd": 1})

    def test_offline_with_nothing_cached_is_an_error_that_says_so(self):
        with mock.patch.object(library, "_open", side_effect=OSError("offline")):
            with self.assertRaisesRegex(RuntimeError, "could not read"):
                samples_function("github:me/pack", quiet=True)


if __name__ == "__main__":
    unittest.main()
