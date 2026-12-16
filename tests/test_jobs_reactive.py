import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server
import time
import unittest
from unittest import mock


class PickEngineTests(unittest.TestCase):
    def test_kokoro_and_fallback(self):
        self.assertEqual(server.pick_engine("Kokoro "), "kokoro")
        self.assertEqual(server.pick_engine("whatever"), "piper")

    def test_default_used_when_unspecified(self):
        with mock.patch.object(server, "DEFAULT_TTS", "kokoro"):
            self.assertEqual(server.pick_engine(None), "kokoro")
        with mock.patch.object(server, "DEFAULT_TTS", "piper"):
            self.assertEqual(server.pick_engine(""), "piper")


class AckTests(unittest.TestCase):
    def test_categories_and_no_okay(self):
        self.assertEqual(set(server.ACK_PHRASES), {"question", "command", "status", "comment"})
        for phrases in server.ACK_PHRASES.values():
            for p in phrases:
                self.assertNotIn("okay", p.lower())
                self.assertNotRegex(p, r"\bOK\b")

    def test_manifest_groups_ready_acks(self):
        bank = {"command0": {"cat": "command", "text": "On it.", "wav": b"x"},
                "comment1": {"cat": "comment", "text": "Sure.", "wav": b"y"}}
        with mock.patch.dict(server._ack_bank, {"piper": bank}, clear=False):
            m = server.ack_manifest("piper")
        self.assertEqual(m["engine"], "piper")
        self.assertEqual(m["total"], sum(len(v) for v in server.ACK_PHRASES.values()))
        self.assertEqual(m["acks"], {"command": [{"id": "command0", "text": "On it."}],
                                     "comment": [{"id": "comment1", "text": "Sure."}]})

    def test_ack_wav_lookup(self):
        with mock.patch.dict(server._ack_bank, {"piper": {"a0": {"cat": "c", "text": "t", "wav": b"W"}}}):
            self.assertEqual(server.ack_wav("a0", "piper"), b"W")
            self.assertIsNone(server.ack_wav("nope", "piper"))
            self.assertIsNone(server.ack_wav("a0", "kokoro"))


class EventsSinceTests(unittest.TestCase):
    def setUp(self):
        self.ev = {
            "a": {"id": "a", "pane": "p1", "speech": "s", "reply": "r", "created": 100.0, "audio": b"x"},
            "b": {"id": "b", "pane": "p2", "speech": "s", "reply": "r", "created": 200.0, "audio": b"y"},
            "c": {"id": "c", "pane": "p1", "speech": "s", "reply": "r", "created": 300.0},
        }
        # p1 and "orch" are in space w1; p2 is in space w2. Cross-space access is granted per space.
        ws = {"p1": "w1", "p2": "w2", "orch": "w1"}
        p1 = mock.patch.dict(server.EVENTS, self.ev, clear=True)
        p2 = mock.patch.object(server, "pane_workspace", lambda pane: ws.get(pane, ""))
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def test_pane_isolation_and_order_and_no_audio(self):
        out = server.events_since("p1", "0")
        self.assertEqual([e["id"] for e in out], ["a", "c"])
        self.assertTrue(all("audio" not in e for e in out))

    def test_since_timestamp(self):
        self.assertEqual([e["id"] for e in server.events_since("p1", "100")], ["c"])

    def test_since_event_id(self):
        self.assertEqual([e["id"] for e in server.events_since("p1", "a")], ["c"])

    def test_unknown_event_id_means_zero(self):
        self.assertEqual(len(server.events_since("p1", "zzz")), 2)

    def test_granted_space_sees_all(self):
        with mock.patch.dict(server.CONFIG, {"space_access": {"w1": {"mode": "all", "allow": []}}}):
            self.assertEqual([e["id"] for e in server.events_since("orch", "0")], ["a", "b", "c"])


class PaneCoveredTests(unittest.TestCase):
    def test_covered_only_when_job_active(self):
        for state, expected in [("sending", True), ("thinking", True), ("blocked", True),
                                ("ready", False), ("error", False), ("cancelled", False)]:
            with mock.patch.dict(server.JOBS, {"j": {"state": state}}, clear=True), \
                 mock.patch.dict(server.PANE_JOBS, {"p": "j"}, clear=True):
                self.assertEqual(server._pane_covered("p"), expected, state)

    def test_uncovered_without_job(self):
        with mock.patch.dict(server.PANE_JOBS, {}, clear=True):
            self.assertFalse(server._pane_covered("p"))


class ControlTests(unittest.TestCase):
    def test_interrupt_flags_job(self):
        job = {"id": "j1"}
        with mock.patch.object(server, "herdr") as h, \
             mock.patch.dict(server.JOBS, {"j1": job}, clear=True), \
             mock.patch.dict(server.PANE_JOBS, {"p": "j1"}, clear=True):
            r = server.control("p", "interrupt")
        h.assert_called_once_with("pane", "send-keys", "p", "Escape")
        self.assertTrue(job["interrupted"])
        self.assertEqual(r, {"ok": True, "job": "j1"})

    def test_approve_without_job(self):
        with mock.patch.object(server, "herdr") as h, \
             mock.patch.dict(server.PANE_JOBS, {}, clear=True):
            r = server.control("p", "approve")
        h.assert_called_once_with("pane", "send-keys", "p", "Enter")
        self.assertEqual(r, {"ok": True, "job": None})

    def test_unknown_action(self):
        with self.assertRaises(ValueError):
            server.control("p", "explode")


if __name__ == "__main__":
    unittest.main()
