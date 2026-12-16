"""Tests for the pure parts of Drover's HTTP/auth layer: cookie check, token creation, Range handling."""
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server


class FakeReq:
    """Just enough of a BaseHTTPRequestHandler to drive Handler methods without a socket."""
    def __init__(self, headers=None, command="GET"):
        self.headers = headers or {}
        self.command = command
        self.wfile = io.BytesIO()
        self.sent = {}
        self.status = None

    def send_response(self, code): self.status = code
    def send_header(self, k, v): self.sent[k] = v
    def end_headers(self): pass
    def _send(self, code, body, ctype="application/json", headers=None):
        self.status = code
        self.sent.update(headers or {})


class AuthTests(unittest.TestCase):
    def test_correct_cookie_accepted(self):
        r = FakeReq({"Cookie": f"hv={server.TOKEN}"})
        self.assertTrue(server.Handler._authed(r))

    def test_wrong_missing_cookie_rejected(self):
        self.assertFalse(server.Handler._authed(FakeReq({"Cookie": "hv=nope"})))
        self.assertFalse(server.Handler._authed(FakeReq({"Cookie": "other=1"})))
        self.assertFalse(server.Handler._authed(FakeReq({})))

    def test_token_only_from_cookie(self):
        self.assertFalse(server.Handler._authed(FakeReq({"Authorization": server.TOKEN})))

    def test_load_token_creates_0600_file_and_reuses(self):
        old = server.TOKEN_FILE
        with tempfile.TemporaryDirectory() as d:
            server.TOKEN_FILE = Path(d) / "sub" / "token"
            try:
                t1 = server.load_token()
                self.assertGreaterEqual(len(t1), 20)
                self.assertEqual(server.TOKEN_FILE.stat().st_mode & 0o777, 0o600)
                self.assertEqual(server.load_token(), t1)
            finally:
                server.TOKEN_FILE = old


class RangeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.f = Path(self.tmp.name) / "clip.mp4"
        self.f.write_bytes(bytes(range(256)) * 4)      # 1024 bytes
        self.addCleanup(self.tmp.cleanup)

    def serve(self, rng=None, command="GET"):
        r = FakeReq({"Range": rng} if rng else {}, command)
        r._send = lambda code, body, ctype="application/json", headers=None: (
            setattr(r, "status", code), r.sent.update(headers or {}))
        server.Handler._serve_file(r, self.f)
        return r

    def test_full(self):
        r = self.serve()
        self.assertEqual(r.status, 200)
        self.assertEqual(len(r.wfile.getvalue()), 1024)
        self.assertEqual(r.sent["Accept-Ranges"], "bytes")

    def test_closed_range(self):
        r = self.serve("bytes=100-199")
        self.assertEqual(r.status, 206)
        self.assertEqual(r.sent["Content-Range"], "bytes 100-199/1024")
        self.assertEqual(r.wfile.getvalue(), self.f.read_bytes()[100:200])

    def test_open_and_suffix_range(self):
        self.assertEqual(self.serve("bytes=1000-").sent["Content-Range"], "bytes 1000-1023/1024")
        r = self.serve("bytes=-50")
        self.assertEqual(r.sent["Content-Range"], "bytes 974-1023/1024")
        self.assertEqual(len(r.wfile.getvalue()), 50)

    def test_end_clamped(self):
        self.assertEqual(self.serve("bytes=0-99999").sent["Content-Range"], "bytes 0-1023/1024")

    def test_unsatisfiable_416(self):
        r = self.serve("bytes=5000-6000")
        self.assertEqual(r.status, 416)
        self.assertEqual(r.sent["Content-Range"], "bytes */1024")

    def test_malformed_or_multi_range_ignored(self):
        for rng in ("bytes=0-1,5-6", "items=1-2", "garbage"):
            r = self.serve(rng)
            self.assertEqual(r.status, 200, rng)

    def test_head_sends_no_body(self):
        r = self.serve(command="HEAD")
        self.assertEqual(r.wfile.getvalue(), b"")

    def test_video_is_attachment_image_inline(self):
        self.assertEqual(self.serve().sent["Content-Disposition"].split(";")[0], "attachment")
        self.assertIn(".png", server.IMAGE_TYPES)


if __name__ == "__main__":
    unittest.main()
