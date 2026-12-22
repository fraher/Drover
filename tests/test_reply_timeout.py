"""Chat replies are bounded: a stalled agent gets a 'still working' answer, reply.finish is always logged,
a herdr failure is retried once and then reported, and the late reply is still delivered as an event."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s


def _job(job_id, pane="p1"):
    job = {"id": job_id, "state": "sending", "pane": pane, "workspace": "w", "texts": ["hi"], "text": "hi",
           "voice": False, "engine": "piper", "created": 0, "stream": False}
    server.JOBS[job_id] = job
    server.PANE_JOBS[pane] = job_id
    return job


class ReplyTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.events = []
        patches = [
            mock.patch.object(server.time, "time", self.clock.time),
            mock.patch.object(server.time, "sleep", self.clock.sleep),
            mock.patch.object(server, "log_event", side_effect=lambda name, **f: self.events.append((name, f))),
            mock.patch.object(server, "agent_cwd", return_value="/tmp/none"),
            mock.patch.object(server, "type_into", return_value=None),
            mock.patch.object(server, "synthesize", return_value=b"wav"),
            mock.patch.object(server, "transcript_turn", return_value=None),
            mock.patch.object(server, "current_activity", return_value="x"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(server.JOBS.clear)
        self.addCleanup(server.PANE_JOBS.clear)
        self.addCleanup(server.BG_PENDING.clear)

    def finishes(self):
        return [f for n, f in self.events if n == "reply.finish"]

    def test_stalled_agent_returns_pending_within_bound(self):
        job = _job("j1")
        with mock.patch.object(server, "agent_status", return_value="working"):
            server.run_job("j1", "p1")
        self.assertEqual(job["state"], "ready")
        self.assertTrue(job.get("pending"))
        self.assertEqual(job["reply"], server.REPLY_PENDING_TEXT)
        self.assertIn("still working", job["reply"])
        self.assertLessEqual(self.clock.now - 1000.0, server.REPLY_WAIT_LIMIT + 2)
        self.assertEqual(len(self.finishes()), 1)

    def test_blocked_agent_is_also_bounded(self):
        job = _job("j2")
        with mock.patch.object(server, "agent_status", return_value="blocked"), \
                mock.patch.object(server, "read_prompt", return_value=None):
            server.run_job("j2", "p1")
        self.assertTrue(job.get("pending"))
        self.assertEqual(len(self.finishes()), 1)

    def test_reply_finish_logged_on_every_exit_path(self):
        # normal finish
        _job("ok")
        seq = iter(["working", "idle", "idle", "idle"])
        with mock.patch.object(server, "agent_status", side_effect=lambda p: next(seq, "idle")), \
                mock.patch.object(server, "reply_from_transcript", return_value="Done."), \
                mock.patch.object(server, "speech_for", return_value="Done."), \
                mock.patch.object(server, "last_assistant_mark", return_value=None):
            server.run_job("ok", "p1")
        # status failure (both attempts fail)
        _job("bad")
        with mock.patch.object(server, "agent_status", side_effect=RuntimeError("herdr down")):
            with mock.patch.object(server.time, "sleep", self.clock.sleep):
                server.run_job("bad", "p1")
        self.assertEqual(server.JOBS["bad"]["state"], "error")
        # timeout
        _job("slow")
        with mock.patch.object(server, "agent_status", return_value="working"):
            server.run_job("slow", "p1")
        self.assertEqual(len(self.finishes()), 3)
        self.assertEqual(server.PANE_JOBS.get("p1"), None)

    def test_agent_status_retries_once_then_reports_in_words(self):
        calls = []

        def failing(*a, **k):
            calls.append(a)
            raise RuntimeError("boom")

        with mock.patch.object(server, "herdr", side_effect=failing):
            with self.assertRaises(RuntimeError) as cm:
                server.agent_status("p1")
        self.assertEqual(len(calls), 2)
        self.assertIn("Try again", str(cm.exception))

    def test_agent_status_recovers_after_one_failure(self):
        responses = [RuntimeError("blip"), {"agent": {"agent_status": "idle"}}]

        def flaky(*a, **k):
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch.object(server, "herdr", side_effect=flaky):
            self.assertEqual(server.agent_status("p1"), "idle")

    def test_late_reply_is_delivered_as_event(self):
        _job("late")
        with mock.patch.object(server, "agent_status", return_value="working"):
            server.run_job("late", "p1")
        # the pane is left watched for background delivery, with bg set so the watcher emits it
        self.assertIn("p1", server.BG_PENDING)
        self.assertTrue(server.BG_PENDING["p1"]["bg"])
        self.assertNotIn("p1", server.FINISHING)
        # when the agent finally goes idle, the watcher path emits the reply as an event
        emitted = []
        with mock.patch.object(server, "reply_since", return_value="Here is the late answer."), \
                mock.patch.object(server, "speech_for", return_value="Here is the late answer."), \
                mock.patch.object(server, "last_assistant_mark", return_value=None), \
                mock.patch.object(server, "pane_workspace", return_value="w"):
            server._emit_event("p1", "/tmp/none", server.BG_PENDING["p1"]["since"])
            emitted = [e for e in server.EVENTS.values() if e["pane"] == "p1"]
        self.addCleanup(server.EVENTS.clear)
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["reply"], "Here is the late answer.")


if __name__ == "__main__":
    unittest.main()
