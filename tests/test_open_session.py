"""Continuing an indexed Claude session in a new herdr pane (server.open_session). herdr and /proc are mocked."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server

SID = "11111111-2222-3333-4444-555555555555"


class OpenSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.index = Path(self.tmp.name) / "sessions.json"
        self.index.write_text(json.dumps({SID: {"cwd": "/work/demo", "pane": "w1:p1"}}), encoding="utf-8")
        for p in (mock.patch.object(server, "SESSIONS_INDEX", self.index),):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_refuses_unknown_or_bad_ids(self):
        with self.assertRaises(ValueError):
            server.open_session("not-a-uuid")
        with self.assertRaises(ValueError):
            server.open_session("99999999-2222-3333-4444-555555555555")

    def test_running_session_is_not_started_twice(self):
        with mock.patch.object(server, "_live_claude_sessions", return_value=[SID]), \
                mock.patch.object(server, "herdr") as h:
            out = server.open_session(SID)
        self.assertEqual(out["state"], "running")
        h.assert_not_called()

    def test_starts_in_the_workspace_of_the_folder(self):
        agents = {"agents": [{"cwd": "/work/demo", "workspace_id": "w9"}]}
        with mock.patch.object(server, "_live_claude_sessions", return_value=[]), \
                mock.patch.object(server, "herdr", side_effect=lambda *a, **k: agents if a[:2] == ("agent", "list") else {}) as h:
            out = server.open_session(SID)
        self.assertEqual(out["state"], "started")
        start = [c.args for c in h.call_args_list if c.args[:2] == ("agent", "start")][0]
        self.assertEqual(start, ("agent", "start", "resume-11111111", "--workspace", "w9", "--cwd", "/work/demo",
                                 "--no-focus", "--", "claude", "--resume", SID))

    def test_falls_back_to_the_recorded_pane_workspace(self):
        def fake(*a, **k):
            if a[:2] == ("agent", "list"):
                return {"agents": []}
            if a[:2] == ("pane", "get"):
                return {"pane": {"workspace_id": "w4"}}
            return {}
        with mock.patch.object(server, "_live_claude_sessions", return_value=[]), \
                mock.patch.object(server, "herdr", side_effect=fake) as h:
            out = server.open_session(SID)
        self.assertEqual(out["workspace"], "w4")

    def test_no_workspace_at_all_is_a_clear_refusal(self):
        def fake(*a, **k):
            if a[:2] == ("agent", "list"):
                return {"agents": []}
            raise RuntimeError("pane gone")
        with mock.patch.object(server, "_live_claude_sessions", return_value=[]), \
                mock.patch.object(server, "herdr", side_effect=fake):
            with self.assertRaises(ValueError):
                server.open_session(SID)


if __name__ == "__main__":
    unittest.main()
