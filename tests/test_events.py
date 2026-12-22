"""Tests for the structured event log: line shape, size cap, write errors, /api/clientlog allowlist, privacy."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server


class FakeReq:
    """Drives Handler.do_POST without a socket. Only the methods the endpoint uses are copied from Handler."""
    _authed = server.Handler._authed
    _body = server.Handler._body
    do_POST = server.Handler.do_POST

    def __init__(self, path, body=b"", authed=True):
        self.path = path
        self.headers = {"Content-Length": str(len(body))}
        if authed:
            self.headers["Cookie"] = f"hv={server.TOKEN}"
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status = None
        self.body = None

    def _send(self, code, body, ctype="application/json", headers=None):
        self.status, self.body = code, body


class EventTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.log = self.dir / "events.jsonl"
        self._env = mock.patch.dict(os.environ, {"HV_EVENT_LOG": str(self.log)})
        self._env.start()

    def tearDown(self):
        self._env.stop()
        self._tmp.cleanup()

    def lines(self):
        return [json.loads(x) for x in self.log.read_text().splitlines()] if self.log.exists() else []


class LineShapeTests(EventTestBase):
    def test_line_has_timestamp_name_source_version_and_allowed_fields(self):
        server.log_event("mic.drop", why="no samples", ms=12, mode="hands")
        (rec,) = self.lines()
        self.assertEqual(rec["ev"], "mic.drop")
        self.assertEqual(rec["src"], "server")
        self.assertIn("ts", rec)
        self.assertIn("v", rec)
        self.assertEqual(rec["why"], "no samples")
        self.assertEqual(rec["ms"], 12)
        self.assertEqual(rec["mode"], "hands")

    def test_source_phone_is_recorded(self):
        server.log_event("page.load", source="phone", online=True)
        (rec,) = self.lines()
        self.assertEqual(rec["src"], "phone")
        self.assertIs(rec["online"], True)

    def test_no_speech_fields_are_written(self):
        server.log_event("transcribe.finish", transcript="hello there", text="hello", prompt="p", reply="r",
                         token="abc", key="k", host="h", path="/home/x/file.txt", ms=5)
        raw = self.log.read_text()
        for bad in ("transcript", '"text"', '"prompt"', '"reply"', '"token"', '"key"', '"host"', '"path"',
                    "hello", "home/x"):
            self.assertNotIn(bad, raw)
        self.assertEqual(self.lines()[0]["ms"], 5)

    def test_long_line_is_capped_at_300_chars(self):
        server.log_event("herdr.fail", cmd="a" * 40, err="b" * 40, why="c" * 40, state="d" * 40, mode="e" * 40,
                         route="f" * 40, ms=1, n=2, kb=3, code=4, port=5, err2="x" * 40)
        raw = self.log.read_text().splitlines()
        self.assertEqual(len(raw), 1)
        self.assertLessEqual(len(raw[0]), 300)
        json.loads(raw[0])


class SizeCapTests(EventTestBase):
    def test_rolls_to_events_1_when_over_cap(self):
        with mock.patch.object(server, "EVENT_LOG_MAX", 200):
            for i in range(20):
                server.log_event("reply.finish", ms=i, state="ready")
        rolled = self.dir / "events.1.jsonl"
        self.assertTrue(rolled.exists())
        self.assertLessEqual(self.log.stat().st_size, 400)
        self.assertGreater(len(self.lines()), 0)

    def test_no_roll_under_cap(self):
        server.log_event("server.start", port=1)
        self.assertFalse((self.dir / "events.1.jsonl").exists())


class WriteErrorTests(EventTestBase):
    def test_write_error_does_not_raise(self):
        # The "log file" is a directory, so opening it for append fails.
        self.log.mkdir()
        server.log_event("server.start", port=1)           # must not raise
        with mock.patch("pathlib.Path.open", side_effect=OSError("disk full")):
            server.log_event("server.start", port=2)       # must not raise

    def test_unknown_env_path_does_not_raise(self):
        with mock.patch.object(server, "event_log_path", side_effect=RuntimeError("boom")):
            server.log_event("server.start", port=3)       # must not raise


class ClientLogEndpointTests(EventTestBase):
    def post(self, payload, authed=True):
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        r = FakeReq("/api/clientlog", body, authed=authed)
        r.do_POST()
        return r

    def test_known_events_are_accepted_and_written_as_phone(self):
        r = self.post({"events": [{"ev": "mic.open", "mode": "hands"}, {"ev": "reply.end", "ms": 1200},
                                  {"ev": "conn.error", "code": 503}]})
        self.assertEqual(r.status, 200)
        recs = self.lines()
        self.assertEqual([x["ev"] for x in recs], ["mic.open", "reply.end", "conn.error"])
        self.assertTrue(all(x["src"] == "phone" for x in recs))
        self.assertEqual(recs[2]["code"], 503)

    def test_unknown_event_name_is_rejected(self):
        r = self.post({"events": [{"ev": "mic.open"}, {"ev": "transcript.leak", "text": "x"}]})
        self.assertEqual(r.status, 400)
        self.assertEqual(self.lines(), [])                 # nothing written from a rejected batch

    def test_unknown_field_is_rejected(self):
        r = self.post({"events": [{"ev": "mic.fail", "transcript": "hi there"}]})
        self.assertEqual(r.status, 400)
        self.assertFalse(self.log.exists())

    def test_free_text_value_is_rejected(self):
        r = self.post({"events": [{"ev": "mic.drop", "why": "hello there friend, my secret"}]})
        self.assertEqual(r.status, 400)

    def test_bad_shapes_are_rejected(self):
        self.assertEqual(self.post(b"not json").status, 400)
        self.assertEqual(self.post({"events": []}).status, 400)
        self.assertEqual(self.post({"events": [{"ev": "page.load"}] * 21}).status, 400)

    def test_requires_auth(self):
        r = self.post({"events": [{"ev": "mic.open"}]}, authed=False)
        self.assertEqual(r.status, 401)
        self.assertFalse(self.log.exists())


class SummaryTests(EventTestBase):
    def test_counts_and_last_events(self):
        for i in range(60):
            server.log_event("reply.finish", ms=i)
        server.log_event("server.start", port=9)
        s = server.event_summary()
        self.assertEqual(s["counts"]["reply.finish"], 60)
        self.assertEqual(s["counts"]["server.start"], 1)
        self.assertEqual(len(s["last"]), 50)
        self.assertEqual(s["last"][-1]["ev"], "server.start")


class RouteNameTests(unittest.TestCase):
    def test_route_name_drops_ids_and_queries(self):
        self.assertEqual(server.route_name("/api/audio/3f9a2b.wav?x=1"), "/api/audio")
        self.assertEqual(server.route_name("/api/job/abc123/cancel"), "/api/job")
        self.assertEqual(server.route_name("/"), "/other")


if __name__ == "__main__":
    unittest.main()
