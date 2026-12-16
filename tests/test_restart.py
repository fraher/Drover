import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server
import tempfile, unittest
from unittest import mock

SID = "0123abcd-0123-4abc-8def-0123456789ab"


class Flags(unittest.TestCase):
    def test_keeps_whitelisted_only(self):
        a = ["claude", "--permission-mode", "plan", "--dangerously-skip-permissions", "--model", "opus", "--bogus", "x;rm -rf /", "--resume"]
        self.assertEqual(server.restart_flags(a), ["--permission-mode", "plan", "--dangerously-skip-permissions", "--model", "opus"])

    def test_bad_values_dropped(self):
        self.assertEqual(server.restart_flags(["--permission-mode", "evil", "--model", "a b;c", "--effort", "x$(id)"]), [])


class Cmd(unittest.TestCase):
    def test_template(self):
        self.assertEqual(server.build_restart_cmd("/tmp/my dir", ["--permission-mode", "plan"], SID),
                         "clear; cd '/tmp/my dir' && claude --permission-mode plan --resume " + SID)

    def test_rejects_bad_session_and_cwd(self):
        for sid in ("", "abc", SID + "; rm -rf /", None):
            with self.assertRaises(ValueError):
                server.build_restart_cmd("/tmp", [], sid)
        for cwd in ("", "rel", "/a\nb"):
            with self.assertRaises(ValueError):
                server.build_restart_cmd(cwd, [], SID)

    def test_cwd_is_quoted(self):
        c = server.build_restart_cmd("/tmp/a'; echo pwn #", [], SID)
        self.assertIn("'/tmp/a'\"'\"'; echo pwn #'", c)


class Session(unittest.TestCase):
    def test_from_argv(self):
        self.assertEqual(server.session_for("/nope", ["claude", "--resume", SID]), SID)

    def test_bare_resume_falls_back_to_newest_transcript(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "-work-x"; proj.mkdir()
            old, new = "11111111-1111-4111-8111-111111111111", SID
            (proj / (old + ".jsonl")).write_text("{}"); import os, time
            os.utime(proj / (old + ".jsonl"), (time.time() - 99, time.time() - 99))
            (proj / (new + ".jsonl")).write_text("{}"); (proj / "notes.jsonl").write_text("{}")
            with mock.patch.object(server, "PROJECTS_DIR", Path(d)):
                self.assertEqual(server.session_for("/work/x", ["claude", "--resume"]), new)
                self.assertIsNone(server.session_for("/other", []))


class Login(unittest.TestCase):
    def test_states(self):
        self.assertEqual(server.login_state("ok\nLogin reached its time limit. Please run /login\n"), "expired")
        self.assertEqual(server.login_state("Select login method:\n1. Claude account"), "chooser")
        self.assertIsNone(server.login_state("all good\n❯ "))

    def test_old_scrollback_ignored(self):
        self.assertIsNone(server.login_state("Please run /login\n" + "\n".join(f"line {i}" for i in range(30))))


class Refusal(unittest.TestCase):
    A = [{"pane": "wB:p1", "agent": "claude", "status": "idle", "orchestrator": True},
         {"pane": "wX:p1", "agent": "claude", "status": "idle"},
         {"pane": "wX:p2", "agent": "codex", "status": "idle"},
         {"pane": "wX:p3", "agent": "claude", "status": "working"}]

    def test_rules(self):
        r = lambda p: server.restart_refusal(p, self.A)
        self.assertIn("orchestrator", r("wB:p1"))
        self.assertIn("not one of the agents", r("zz:p9"))
        self.assertIn("not running Claude", r("wX:p2"))
        self.assertIn("middle of a task", r("wX:p3"))
        self.assertIsNone(r("wX:p1"))
        with mock.patch.dict("os.environ", {"HERDR_PANE_ID": "wX:p1"}):
            self.assertIn("orchestrator", r("wX:p1"))


class Flow(unittest.TestCase):
    """run_restart with herdr stubbed: order of calls and the command sent."""
    def test_happy_path(self):
        calls, alive = [], {"v": True}

        def fake(*a, **k):
            calls.append(a)
            if a[:2] == ("pane", "process-info"):
                return {"process_info": {"foreground_processes": [{"argv": ["claude", "--permission-mode", "plan", "--resume", SID], "cwd": "/w"}] if alive["v"] else []}}
            if a[:2] == ("agent", "get"):
                return {"agent": {"cwd": "/w"}}
            if a[:2] == ("pane", "send-keys") and a[3] == "Enter":
                alive["v"] = False
            if a[:2] == ("pane", "run"):
                alive["v"] = True
            return {}
        job = {"id": "x", "pane": "wX:p1", "state": "starting", "detail": ""}
        with mock.patch.object(server, "herdr", fake), mock.patch.object(server, "_pane_text", lambda p, lines=40: "❯ "), \
                mock.patch.object(server.time, "sleep", lambda s: None):
            server.run_restart(job, "wX:p1")
        self.assertEqual(job["state"], "ready")
        run = [c for c in calls if c[:2] == ("pane", "run")]
        self.assertEqual(run, [("pane", "run", "wX:p1", "clear; cd /w && claude --permission-mode plan --resume " + SID)])
        self.assertLess(calls.index(("pane", "send-text", "wX:p1", "/exit")), calls.index(run[0]))

    def test_stuck_login_reported(self):
        alive = {"v": True}

        def fake(*a, **k):
            if a[:2] == ("pane", "process-info"):
                return {"process_info": {"foreground_processes": [{"argv": ["claude", "--resume", SID], "cwd": "/w"}] if alive["v"] else []}}
            if a[:2] == ("agent", "get"):
                return {"agent": {"cwd": "/w"}}
            if a[:2] == ("pane", "send-keys"):
                alive["v"] = False
            if a[:2] == ("pane", "run"):
                alive["v"] = True
            return {}
        job = {"id": "x", "pane": "wX:p1", "state": "starting", "detail": ""}
        with mock.patch.object(server, "herdr", fake), mock.patch.object(server, "_pane_text", lambda p, lines=40: "Please run /login"), \
                mock.patch.object(server.time, "sleep", lambda s: None):
            server.run_restart(job, "wX:p1")
        self.assertEqual(job["state"], "failed"); self.assertIn("Sign in once", job["detail"])

    def test_no_session_means_nothing_closed(self):
        calls = []

        def fake(*a, **k):
            calls.append(a)
            if a[:2] == ("pane", "process-info"):
                return {"process_info": {"foreground_processes": [{"argv": ["claude"], "cwd": "/no/where"}]}}
            return {"agent": {"cwd": "/no/where"}}
        job = {"id": "x", "pane": "wX:p1", "state": "starting", "detail": ""}
        with mock.patch.object(server, "herdr", fake), mock.patch.object(server, "PROJECTS_DIR", Path("/nonexistent")):
            server.run_restart(job, "wX:p1")
        self.assertEqual(job["state"], "failed")
        self.assertFalse([c for c in calls if c[:2] in (("pane", "send-text"), ("pane", "send-keys"), ("pane", "run"))])


if __name__ == "__main__":
    unittest.main()
