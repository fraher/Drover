"""Replies that finish while the phone is away are returned by /api/events on the next request with the
cursor it already has, for the right space only (events_since is the only source of those replies)."""
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server

WS = {"p-home": "ws-a", "p-other": "ws-a", "p-remote": "ws-b"}


class FakeGet:
    """Drives Handler.do_GET without a socket (same pattern as test_events.FakeReq)."""
    _authed = server.Handler._authed
    do_GET = server.Handler.do_GET

    def __init__(self, path):
        self.path = path
        self.headers = {"Cookie": f"hv={server.TOKEN}"}
        self.rfile = io.BytesIO(b"")
        self.wfile = io.BytesIO()
        self.status = None
        self.body = None

    def _send(self, code, body, ctype="application/json", headers=None):
        self.status, self.body = code, body


def ev(eid, pane, created, ws=None):
    return {"id": eid, "pane": pane, "workspace": ws or WS.get(pane, ""), "speech": "s", "reply": "r",
            "created": created, "audio": b""}


class ResumeEventsTest(unittest.TestCase):
    def setUp(self):
        self.events = {}
        self._p = [mock.patch.dict(server.EVENTS, self.events, clear=True),
                   mock.patch.object(server, "pane_workspace", side_effect=lambda p: WS.get(p, "")),
                   mock.patch.object(server, "space_policy", side_effect=lambda ws: ("own", set()))]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()

    def test_reply_finished_while_away_is_returned_with_old_cursor(self):
        now = time.time()
        server.EVENTS.update({"a": ev("a", "p-home", now - 100), "b": ev("b", "p-home", now + 1)})
        # The phone last saw "a" (its cursor is a's time) and was away when "b" finished.
        got = server.events_since("p-home", str(now - 50))
        self.assertEqual([e["id"] for e in got], ["b"])

    def test_cursor_is_not_advanced_past_an_unseen_event(self):
        now = time.time()
        server.EVENTS.update({"x": ev("x", "p-home", now - 10), "y": ev("y", "p-home", now - 5)})
        # A cursor from before both events returns both, oldest first.
        got = server.events_since("p-home", str(now - 60))
        self.assertEqual([e["id"] for e in got], ["x", "y"])

    def test_other_space_not_granted_is_not_returned(self):
        now = time.time()
        server.EVENTS.update({"r": ev("r", "p-remote", now + 1)})
        self.assertEqual(server.events_since("p-home", str(now)), [])

    def test_other_space_is_returned_only_when_granted(self):
        now = time.time()
        server.EVENTS.update({"r": ev("r", "p-remote", now + 1)})
        with mock.patch.object(server, "space_policy", side_effect=lambda ws: ("all", set())):
            got = server.events_since("p-home", str(now))
        self.assertEqual([e["id"] for e in got], ["r"])

    def test_event_for_the_pane_itself_is_returned_regardless_of_space(self):
        now = time.time()
        server.EVENTS.update({"k": ev("k", "p-home", now + 1, ws="")})
        self.assertEqual([e["id"] for e in server.events_since("p-home", str(now))], ["k"])


class FinishedWhileAwayTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = [mock.patch.object(server, "REPLY_STORE", Path(self._tmp.name) / "replies.json"),
                   mock.patch.dict(server.JOBS, {}, clear=True)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()
        self._tmp.cleanup()

    def test_job_finished_while_away_is_fetched_by_id(self):
        jid = "ab12cd34"
        job = {"id": jid, "pane": "p-home", "workspace": "ws-a", "created": time.time() - 30, "state": "ready",
               "reply": "Here is the answer.", "speech": "Here is the answer.", "reply_source": "transcript",
               "audio": b"wav"}
        server.JOBS[jid] = job
        server.save_finished_reply(job)          # what run_job does when the reply finishes
        # The server restarts (or the phone never polled): memory is gone, the id is still known.
        server.JOBS.clear()
        server.restore_finished_replies()
        h = FakeGet("/api/job/" + jid)
        h.do_GET()
        self.assertEqual(h.status, 200)
        self.assertEqual(h.body["state"], "ready")
        self.assertEqual(h.body["reply"], "Here is the answer.")
        self.assertNotIn("audio", h.body)

    def test_pending_placeholder_is_not_stored_as_a_reply(self):
        job = {"id": "ff00", "pane": "p-home", "state": "ready", "reply": "still", "reply_source": "pending"}
        server.save_finished_reply(job)
        self.assertFalse(server.REPLY_STORE.exists())

    def test_reply_for_a_space_survives_restart_and_is_served_by_chat_view_for_that_space(self):
        now = time.time()
        job = {"id": "5a31616006", "pane": "p-home", "workspace": "ws-a", "created": now - 40, "state": "ready",
               "reply": "Chat reply.", "speech": "Chat reply.", "reply_source": "transcript", "audio": b""}
        server.JOBS[job["id"]] = job
        server.save_finished_reply(job)
        server.JOBS.clear()                       # restart: memory gone, replies.json remains
        server.restore_finished_replies()
        h = FakeGet("/api/replies?pane=p-home&since=" + str(now - 120))
        h.do_GET()
        self.assertEqual(h.status, 200)
        self.assertEqual([e["id"] for e in h.body["replies"]], ["5a31616006"])
        self.assertEqual(h.body["replies"][0]["reply"], "Chat reply.")
        other = FakeGet("/api/replies?pane=p-other&since=0")
        other.do_GET()
        self.assertEqual(other.body["replies"], [])   # never leaks into another space's chat

    def test_agents_with_herdr_unavailable_is_200_with_empty_list(self):
        h = FakeGet("/api/agents")
        with mock.patch.object(server, "list_agents", side_effect=RuntimeError("herdr not ready")):
            h.do_GET()
        self.assertEqual(h.status, 200)
        self.assertEqual(h.body["agents"], [])
        self.assertIn("herdr not ready", h.body["error"])


if __name__ == "__main__":
    unittest.main()
