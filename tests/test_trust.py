"""Folder-trust auto-accept: a pane blocked on its harness's folder-trust dialog is answered only when another pane
of the same harness in the same herdr workspace already works in that folder or a parent of it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server

IDLE = "\n  some earlier output\n\n❯ \n  ? for shortcuts\n"


def claude_trust(folder, sel=0, options=("No, exit", "Yes, I trust this folder"), workspace=True, extra=""):
    rows = [f" {'❯' if i == sel else ' '} {i + 1}. {o}" for i, o in enumerate(options)]
    return "\n".join([
        "─" * 60,
        " Accessing workspace:" if workspace else "",
        "",
        f" {folder}" if workspace else "",
        "",
        " Quick safety check: Is this a project you created or one you trust? (Like your",
        " own code, a well-known open source project, or work from your team). If not,",
        " take a moment to review what's in this folder first.",
        extra,
        "",
        " Claude Code'll be able to read, edit, and execute files here.",
        "",
        " Security guide",
        "",
        *rows,
        "",
        " Enter to confirm · Esc to cancel",
    ])


def permission_prompt(sel=0):
    opts = ["Yes", "Yes, and don't ask again for this command", "No"]
    rows = [f" {'❯' if i == sel else ' '} {i + 1}. {o}" for i, o in enumerate(opts)]
    return "\n".join([" Bash command", "   rm -rf build", "", " Do you want to proceed?", *rows, "",
                      " Esc to cancel · Tab to amend"])


class FakeHerdr:
    """herdr stand-in: screens per pane, a trust dialog whose selection moves with Down/Up, and a key log."""

    def __init__(self, screens, dialogs=None, ignore_keys=False):
        self.screens = dict(screens)            # pane -> fixed screen text
        self.dialogs = dict(dialogs or {})      # pane -> {"render": f(sel), "sel": int, "n": int}
        self.keys = []
        self.reads = []
        self.ignore_keys = ignore_keys

    def __call__(self, *a, **k):
        if a[:2] == ("pane", "read"):
            self.reads.append(a[2])
            d = self.dialogs.get(a[2])
            return d["render"](d["sel"]) if d else self.screens.get(a[2], "")
        if a[:2] == ("pane", "send-keys"):
            pane, key = a[2], a[3]
            self.keys.append((pane, key))
            d = self.dialogs.get(pane)
            if d and not self.ignore_keys:
                if key == "Down":
                    d["sel"] = min(d["sel"] + 1, d["n"] - 1)
                elif key == "Up":
                    d["sel"] = max(d["sel"] - 1, 0)
            return {}
        if a[:2] == ("workspace", "list"):
            return {"workspaces": [{"workspace_id": "w1", "label": "app"}, {"workspace_id": "w2", "label": "other"}]}
        raise AssertionError(f"unexpected herdr call {a}")


def agent(pane, ws, cwd, status, harness="claude"):
    return {"pane_id": pane, "workspace_id": ws, "cwd": str(cwd), "agent_status": status, "agent": harness}


class TrustBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve() / "home"
        self.app = self.home / "repos" / "app"
        self.sub = self.app / "sub"
        self.other = self.home / "repos" / "other"
        for p in (self.sub, self.other):
            p.mkdir(parents=True)
        for target in (server._trust_seen, server._trust_done, server._trust_said):
            target.clear()
        old_env = os.environ.pop("HV_AUTO_TRUST", None)
        self.addCleanup(lambda: os.environ.__setitem__("HV_AUTO_TRUST", old_env) if old_env is not None
                        else os.environ.pop("HV_AUTO_TRUST", None))
        self.events_before = set(server.EVENTS)
        self.addCleanup(self._drop_events)
        for p in (mock.patch.object(server, "HOME", self.home), mock.patch.object(server.time, "sleep"),
                  mock.patch.object(server, "CONFIG", {}), mock.patch.object(server, "PARENT_AGENT", "claude")):
            p.start()
            self.addCleanup(p.stop)

    def _drop_events(self):
        for k in set(server.EVENTS) - self.events_before:
            server.EVENTS.pop(k, None)

    def new_events(self):
        return [server.EVENTS[k] for k in set(server.EVENTS) - self.events_before]

    def blocked_dialog(self, folder):
        return {"w1:p2": {"render": lambda s: claude_trust(folder, s), "sel": 0, "n": 2}}

    def run_tick(self, agents, screens=None, dialogs=None, ignore_keys=False):
        fake = FakeHerdr(screens or {}, dialogs, ignore_keys)
        with mock.patch.object(server, "herdr", fake), mock.patch("builtins.print"):
            done = server.trust_tick(agents, now=1000.0)
        return fake, done


class Matching(TrustBase):
    def test_claude_dialog_recognised(self):
        m = server.match_trust_dialog("claude", claude_trust(self.sub))
        self.assertEqual(m["options"], ["No, exit", "Yes, I trust this folder"])
        self.assertEqual((m["selected"], m["yes"]), (0, 1))
        self.assertEqual(m["workspace"], str(self.sub))
        self.assertIsNone(m["repository"])

    def test_permission_prompt_is_not_trust(self):
        self.assertIsNone(server.match_trust_dialog("claude", permission_prompt()))

    def test_extra_option_is_not_trust(self):
        s = claude_trust(self.sub, options=("No, exit", "Yes, I trust this folder",
                                            "Yes, I trust this folder and its repository"))
        self.assertIsNone(server.match_trust_dialog("claude", s))

    def test_same_labels_without_the_question_are_not_trust(self):
        s = "\n".join([" Which one?", " ❯ 1. No, exit", "   2. Yes, I trust this folder", "", " Enter to confirm"])
        self.assertIsNone(server.match_trust_dialog("claude", s))

    def test_unknown_harness(self):
        self.assertIsNone(server.match_trust_dialog("gemini", claude_trust(self.sub)))

    def test_codex_marker(self):
        s = "\n".join(["> You are in " + str(self.sub), "", "  Do you trust the contents of this directory? Working",
                       "  with untrusted contents comes with higher risk of prompt injection.", "",
                       "› 1. Yes, continue", "  2. No, quit", "", "  Press enter to continue"])
        m = server.match_trust_dialog("codex", s)
        self.assertEqual((m["selected"], m["yes"]), (0, 0))

    def test_read_prompt_unchanged(self):
        with mock.patch.object(server, "herdr", return_value="Do you want to proceed?\n❯ 1. Yes\n  2. No (esc)\nEsc to cancel"):
            self.assertEqual(server.read_prompt("p1"),
                             {"question": "Do you want to proceed?", "options": ["Yes", "No"], "selected": 0})
        with mock.patch.object(server, "herdr", return_value="Codex style?\n› 1. Yes\n  2. No\nEsc to cancel"):
            self.assertIsNone(server.read_prompt("p1"))           # read_prompt still only knows ❯


class Rule(TrustBase):
    def test_match_accepts_and_notifies(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(fake.keys, [("w1:p2", "Down"), ("w1:p2", "Enter")])
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0]["trusted_pane"], "w1:p1")
        evs = self.new_events()
        self.assertEqual(len(evs), 1)
        e = evs[0]
        self.assertTrue(e["notice"])
        self.assertEqual((e["pane"], e["workspace"]), ("w1:p1", "w1"))    # the space's parent pane carries it
        self.assertIn("w1:p2", e["reply"])
        self.assertIn("~/repos/app/sub", e["reply"])
        self.assertIn("w1:p1", e["reply"])
        self.assertIn("sub", e["speech"])

    def test_same_folder_working_pane(self):
        agents = [agent("w1:p1", "w1", self.sub, "working"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(fake.keys[-1], ("w1:p2", "Enter"))

    def test_different_workspace(self):
        agents = [agent("w2:p1", "w2", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w2:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, done), ([], []))

    def test_different_folder(self):
        agents = [agent("w1:p1", "w1", self.other, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, done), ([], []))

    def test_child_folder_does_not_vouch_for_parent(self):
        agents = [agent("w1:p1", "w1", self.sub, "idle"), agent("w1:p2", "w1", self.app, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.app))
        self.assertEqual(fake.keys, [])

    def test_different_harness(self):
        agents = [agent("w1:p1", "w1", self.app, "idle", "codex"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, done), ([], []))

    def test_no_other_trusted_pane(self):
        agents = [agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, done, fake.reads), ([], [], []))

    def test_other_pane_also_blocked(self):
        agents = [agent("w1:p1", "w1", self.app, "blocked"), agent("w1:p2", "w1", self.sub, "blocked")]
        dialogs = {**self.blocked_dialog(self.sub),
                   "w1:p1": {"render": lambda s: claude_trust(self.app, s), "sel": 0, "n": 2}}
        fake, done = self.run_tick(agents, {}, dialogs)
        self.assertEqual((fake.keys, done), ([], []))

    def test_other_pane_idle_but_showing_its_trust_dialog(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": claude_trust(self.app)}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, done), ([], []))

    def test_similar_non_trust_prompt(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE, "w1:p2": permission_prompt()})
        self.assertEqual((fake.keys, done), ([], []))

    def test_repository_variant_left_alone(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        s = claude_trust(self.sub, options=("No, exit", "Yes, I trust this folder and its repository"))
        fake, done = self.run_tick(agents, {"w1:p1": IDLE, "w1:p2": s})
        self.assertEqual(fake.keys, [])

    def test_setting_off(self):
        os.environ["HV_AUTO_TRUST"] = "off"
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, done, fake.reads), ([], [], []))

    def test_setting_off_in_config(self):
        with mock.patch.object(server, "CONFIG", {"auto_trust": "off"}):
            self.assertEqual(server.cfg("auto_trust"), "off")
            agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
            fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(fake.keys, [])

    def test_on_by_default(self):
        self.assertEqual(server.cfg("auto_trust"), "on")

    def test_home_folder_pane_does_not_vouch(self):
        agents = [agent("w1:p1", "w1", self.home, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(fake.keys, [])

    def test_folder_outside_home(self):
        outside = Path(self.tmp.name).resolve() / "elsewhere"
        (outside / "sub").mkdir(parents=True)
        agents = [agent("w1:p1", "w1", outside, "idle"), agent("w1:p2", "w1", outside / "sub", "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(outside / "sub"))
        self.assertEqual(fake.keys, [])

    def test_dialog_names_another_folder(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.other))
        self.assertEqual(fake.keys, [])

    def test_symlinked_folder_resolves(self):
        link = self.home / "link-to-app"
        link.symlink_to(self.app)
        agents = [agent("w1:p1", "w1", link, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(fake.keys[-1], ("w1:p2", "Enter"))

    def test_repository_inside_trusted_folder(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        extra = f" This directory is part of the repository at {self.app}. Trusting it trusts that whole repository."
        dialogs = {"w1:p2": {"render": lambda s: claude_trust(self.sub, s, extra=extra), "sel": 0, "n": 2}}
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, dialogs)
        self.assertEqual(fake.keys[-1], ("w1:p2", "Enter"))

    def test_repository_above_trusted_folder(self):
        agents = [agent("w1:p1", "w1", self.sub, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        extra = f" This directory is part of the repository at {self.app}. Trusting it trusts that whole repository."
        dialogs = {"w1:p2": {"render": lambda s: claude_trust(self.sub, s, extra=extra), "sel": 0, "n": 2}}
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, dialogs)
        self.assertEqual(fake.keys, [])

    def test_selection_not_confirmed_no_enter(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub), ignore_keys=True)
        self.assertEqual(fake.keys, [("w1:p2", "Down")])
        self.assertEqual((done, self.new_events()), ([], []))

    def test_already_on_yes_needs_no_navigation(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        dialogs = {"w1:p2": {"render": lambda s: claude_trust(self.sub, s, options=("Yes, I trust this folder", "No, exit")),
                             "sel": 0, "n": 2}}
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, dialogs)
        self.assertEqual(fake.keys, [("w1:p2", "Enter")])

    def test_answered_once_a_minute(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, done), ([], []))

    def test_only_blocked_or_unknown_panes_are_read(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "working")]
        fake, done = self.run_tick(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual((fake.keys, fake.reads), ([], []))


def codex_trust(folder, sel=0):
    opts = ["Trust and continue", "Open restricted"]
    rows = [f"{'›' if i == sel else ' '} {i + 1}. {o}" for i, o in enumerate(opts)]
    return "\n".join([f"> You are in {folder}", "", "  Trust this folder? Codex can read, edit, and run files here.",
                      "", *rows, "", "  Press enter to continue"])


class ListHerdr(FakeHerdr):
    """FakeHerdr that also answers `agent list` and records every call."""

    def __init__(self, agents, screens, dialogs=None):
        super().__init__(screens, dialogs)
        self.agents = agents
        self.calls = []

    def __call__(self, *a, **k):
        self.calls.append(a[:2])
        if a[:2] == ("agent", "list"):
            return {"agents": self.agents}
        return super().__call__(*a, **k)


class FakeSub:
    """A herdr subscription stand-in: hands out queued messages, then raises (stream dropped) or returns None."""

    def __init__(self, msgs=(), then=None, on_empty=None):
        self.msgs = list(msgs)
        self.then = then
        self.on_empty = on_empty
        self.closed = False

    def next(self, wait=5.0):
        if self.msgs:
            return self.msgs.pop(0)
        if self.on_empty:
            self.on_empty()
        if self.then:
            raise self.then
        return None

    def close(self):
        self.closed = True


def status(pane, st):
    return {"event": "pane.agent_status_changed", "data": {"pane_id": pane, "workspace_id": "w1", "agent_status": st}}


class EventBase(TrustBase):
    def setUp(self):
        super().setUp()
        for target in (server._trust_past, server._trust_watching):
            target.clear()
        server._trust_list[:] = [0.0, []]
        self.addCleanup(lambda: (server._trust_past.clear(), server._trust_watching.clear()))
        p = mock.patch("builtins.print")
        self.printed = p.start()
        self.addCleanup(p.stop)

    def use(self, agents, screens=None, dialogs=None):
        fake = ListHerdr(agents, screens or {}, dialogs)
        p = mock.patch.object(server, "herdr", fake)
        p.start()
        self.addCleanup(p.stop)
        return fake

    def logged(self):
        return " ".join(str(c.args[0]) for c in self.printed.call_args_list if c.args)


class Events(EventBase):
    def test_blocked_event_reads_that_pane_and_applies_the_rule(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked"),
                  agent("w1:p3", "w1", self.sub, "blocked")]
        fake = self.use(agents, {"w1:p1": IDLE, "w1:p3": claude_trust(self.sub)}, self.blocked_dialog(self.sub))
        self.assertEqual(server.trust_on_status("w1:p2", "blocked"), "checked")
        self.assertEqual(fake.keys, [("w1:p2", "Down"), ("w1:p2", "Enter")])
        self.assertNotIn("w1:p3", fake.reads)            # another blocked pane is not read
        self.assertEqual(set(fake.reads), {"w1:p1", "w1:p2"})   # the pane, plus the rule's check of the trusted pane
        self.assertEqual(len(self.new_events()), 1)

    def test_non_blocked_events_are_ignored(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "unknown")]
        fake = self.use(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(server.trust_on_status("w1:p2", "unknown"), "ignored")
        self.assertEqual(server.trust_on_status("w1:p2", None), "ignored")
        self.assertEqual((fake.calls, fake.keys), ([], []))

    def test_past_startup_panes_are_never_read_again(self):
        for st in ("idle", "working", "done"):
            pane = f"w1:p{st}"
            agents = [agent("w1:p1", "w1", self.app, "idle"), agent(pane, "w1", self.sub, "blocked")]
            fake = self.use(agents, {"w1:p1": IDLE, pane: claude_trust(self.sub)})
            self.assertEqual(server.trust_on_status(pane, st), "past")
            self.assertEqual(server.trust_on_status(pane, "blocked"), "ignored")    # e.g. a later permission prompt
            self.assertEqual(server.trust_on_output(pane), "ignored")
            self.assertEqual((fake.calls, fake.reads, fake.keys), ([], [], []))

    def test_codex_output_match_checks_the_pane(self):
        agents = [agent("w1:p1", "w1", self.app, "idle", "codex"), agent("w1:p2", "w1", self.sub, "unknown", "codex")]
        dialogs = {"w1:p2": {"render": lambda s: codex_trust(self.sub, s), "sel": 1, "n": 2}}
        fake = self.use(agents, {"w1:p1": IDLE}, dialogs)
        self.assertEqual(server.trust_on_output("w1:p2"), "checked")
        self.assertEqual(fake.keys, [("w1:p2", "Up"), ("w1:p2", "Enter")])

    def test_setting_off_ignores_events(self):
        os.environ["HV_AUTO_TRUST"] = "off"
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake = self.use(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(server.trust_on_status("w1:p2", "blocked"), "ignored")
        self.assertEqual(server.trust_on_event({"event": "pane_agent_detected",
                                                "data": {"pane_id": "w1:p2", "agent": "claude"}},
                                               start_watch=lambda *a: self.fail("watch started")), None)
        self.assertEqual((fake.calls, fake.keys), ([], []))

    def test_answered_once_a_minute_across_events(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake = self.use(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        fake.ignore_keys = True                          # the selection never moves, so the attempt fails
        server.trust_on_status("w1:p2", "blocked")
        server._trust_seen.clear()                       # even a fresh read is not allowed to answer again
        server.trust_on_status("w1:p2", "blocked")
        self.assertEqual(fake.keys, [("w1:p2", "Down")])


class Detection(EventBase):
    def test_new_agent_pane_gets_a_watch(self):
        started = []
        r = server.trust_on_event({"event": "pane_agent_detected", "data": {"pane_id": "w1:p2", "agent": "claude"}},
                                  start_watch=lambda *a: started.append(a[:2]))
        self.assertEqual((r, started), ("watching", [("w1:p2", "claude")]))
        server.trust_on_event({"event": "pane_agent_detected", "data": {"pane_id": "w1:p2", "agent": "claude"}},
                              start_watch=lambda *a: started.append(a[:2]))
        self.assertEqual(len(started), 1)                # already watched

    def test_other_agents_and_events_are_ignored(self):
        started = []
        for msg in ({"event": "pane_agent_detected", "data": {"pane_id": "w1:p5", "agent": "arden"}},
                    {"event": "pane_agent_detected", "data": {"pane_id": "w1:p6", "agent": None}},
                    {"event": "pane_created", "data": {"pane": {"pane_id": "w1:p7"}}},
                    {"event": "pane_focused", "data": {"pane_id": "w1:p8"}}):
            server.trust_on_event(msg, start_watch=lambda *a: started.append(a))
        self.assertEqual(started, [])

    def test_closed_pane_ends_its_watch_and_forgets_it(self):
        server.trust_on_event({"event": "pane_agent_detected", "data": {"pane_id": "w1:p2", "agent": "codex"}},
                              start_watch=lambda *a: None)
        stop = server._trust_watching["w1:p2"]
        server._trust_done["w1:p2"] = 1.0
        server.trust_on_event({"event": "pane_closed", "data": {"pane_id": "w1:p2", "workspace_id": "w1"}})
        self.assertTrue(stop.is_set())
        self.assertNotIn("w1:p2", server._trust_watching)
        self.assertNotIn("w1:p2", server._trust_done)


class Watch(EventBase):
    def watch(self, pane, harness, msgs, agents, screens=None, dialogs=None, fail=False):
        fake = self.use(agents, screens, dialogs)
        subs, sub = [], FakeSub(msgs)

        def subscribe(s):
            subs.append(s)
            if fail:
                raise RuntimeError("internal_error")
            return sub
        stop = server._trust_watching[pane] = server.threading.Event()
        server.trust_watch_pane(pane, harness, stop, subscribe=subscribe,
                                clock=iter(range(0, 10 ** 6, 1)).__next__)
        return fake, subs, sub

    def test_blocked_then_past_then_never_again(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "unknown")]
        fake = self.use(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        sub = FakeSub([status("w1:p2", "unknown"), status("w1:p2", "blocked"), status("w1:p2", "idle"),
                       status("w1:p2", "blocked")])
        take = sub.next

        def next_(wait=5.0):                             # herdr's list follows the events
            m = take(wait)
            if m:
                agents[1]["agent_status"] = m["data"]["agent_status"]
            return m
        sub.next = next_
        stop = server._trust_watching["w1:p2"] = server.threading.Event()
        server.trust_watch_pane("w1:p2", "claude", stop, subscribe=lambda s: sub,
                                clock=iter(range(0, 10 ** 6, 1)).__next__)
        self.assertEqual(fake.keys, [("w1:p2", "Down"), ("w1:p2", "Enter")])
        self.assertIn("w1:p2", server._trust_past)
        self.assertEqual(len(sub.msgs), 1)               # the blocked event after idle was never even taken
        self.assertTrue(sub.closed)
        self.assertNotIn("w1:p2", server._trust_watching)

    def test_claude_watch_subscribes_to_status_only(self):
        agents = [agent("w1:p2", "w1", self.sub, "idle")]
        _, subs, _ = self.watch("w1:p2", "claude", [], agents)
        self.assertEqual(subs, [[{"type": "pane.agent_status_changed", "pane_id": "w1:p2"}]])

    def test_codex_watch_also_matches_its_trust_wording(self):
        agents = [agent("w1:p2", "w1", self.sub, "idle", "codex")]
        _, subs, _ = self.watch("w1:p2", "codex", [], agents)
        kinds = [s["type"] for s in subs[0]]
        self.assertEqual(kinds, ["pane.agent_status_changed", "pane.output_matched"])
        self.assertEqual(subs[0][1]["pane_id"], "w1:p2")
        import re
        rx = subs[0][1]["match"]["value"]
        self.assertTrue(re.search(rx, "  Trust this folder? Codex can read, edit, and run files here."))
        self.assertTrue(re.search(rx, "  Do you trust the contents of this directory? Working"))

    def test_already_blocked_when_the_watch_starts(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake, _, sub = self.watch("w1:p2", "claude", [], agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        self.assertEqual(fake.keys, [("w1:p2", "Down"), ("w1:p2", "Enter")])
        self.assertTrue(sub.closed)

    def test_already_past_startup_ends_at_once(self):
        agents = [agent("w1:p2", "w1", self.sub, "working")]
        fake, _, sub = self.watch("w1:p2", "claude", [status("w1:p2", "blocked")], agents)
        self.assertEqual((fake.reads, len(sub.msgs)), ([], 1))
        self.assertIn("w1:p2", server._trust_past)

    def test_gone_pane_ends_quietly(self):
        fake, subs, _ = self.watch("w1:p9", "claude", [], [], fail=True)
        self.assertEqual((len(subs), fake.calls), (1, []))
        self.assertNotIn("w1:p9", server._trust_watching)

    def test_watch_ends_after_its_window(self):
        agents = [agent("w1:p2", "w1", self.sub, "unknown")]
        fake = self.use(agents, {})
        sub = FakeSub()
        t = [0.0]

        def clock():
            t[0] += 100.0
            return t[0]
        stop = server._trust_watching["w1:p2"] = server.threading.Event()
        server.trust_watch_pane("w1:p2", "claude", stop, subscribe=lambda s: sub, clock=clock)
        self.assertTrue(sub.closed)
        self.assertLessEqual(t[0], server.TRUST_WATCH_FOR + 300)
        self.assertEqual(fake.reads, [])


class Watcher(EventBase):
    """The long-lived subscription loop: startup scan, fallback scans while it is down, reconnecting."""

    def run_watcher(self, subscribe, max_sleeps=200):
        t = [0.0]
        sleeps = []
        stop = server.threading.Event()

        def sleep(s):
            sleeps.append(s)
            t[0] += s
            if len(sleeps) >= max_sleeps:
                stop.set()
        scans = []
        events = []
        with mock.patch.object(server, "trust_scan", lambda: scans.append(t[0])), \
             mock.patch.object(server, "trust_on_event", lambda m: events.append(m)):
            server.trust_watcher(subscribe=lambda: subscribe(stop, t), sleep=sleep, stop=stop, clock=lambda: t[0])
        return scans, sleeps, events

    def test_startup_scan_then_events(self):
        msgs = [{"event": "pane_agent_detected", "data": {"pane_id": "w1:p2", "agent": "claude"}}]

        def subscribe(stop, t):
            return FakeSub(msgs, on_empty=stop.set)
        scans, sleeps, events = self.run_watcher(subscribe)
        self.assertEqual(scans, [0.0])                   # exactly one full scan, at startup
        self.assertEqual(events, msgs)
        self.assertEqual(sleeps, [])                     # no polling while the subscription is up

    def test_fallback_scans_every_minute_while_down(self):
        def subscribe(stop, t):
            raise FileNotFoundError("no socket")
        scans, sleeps, _ = self.run_watcher(subscribe, max_sleeps=20)
        self.assertEqual(scans[0], 0.0)                  # the startup scan still happens
        gaps = [b - a for a, b in zip(scans, scans[1:])]
        self.assertTrue(gaps and all(g >= server.TRUST_FALLBACK_EVERY for g in gaps), gaps)
        self.assertTrue(all(g <= 2 * server.TRUST_FALLBACK_EVERY for g in gaps), gaps)
        self.assertEqual(sleeps[:7], [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 60.0])     # backoff, capped
        self.assertEqual(max(sleeps), server.TRUST_BACKOFF_MAX)
        self.assertEqual(self.logged().count("unavailable"), 1)                   # the switch is logged once

    def test_reconnects_and_logs_both_ways(self):
        tries = []

        def subscribe(stop, t):
            tries.append(t[0])
            if len(tries) == 1:
                return FakeSub([], then=ConnectionError("closed"))         # drops at once
            if len(tries) < 4:
                raise ConnectionRefusedError()
            return FakeSub([], on_empty=stop.set)
        scans, sleeps, _ = self.run_watcher(subscribe)
        self.assertEqual(len(tries), 4)
        self.assertEqual(sleeps, [1.0, 2.0])             # backoff between failed attempts, none once back
        log = self.logged()
        self.assertEqual(log.count("dropped"), 1)
        self.assertEqual(log.count("restored"), 1)
        self.assertLess(log.index("dropped"), log.index("restored"))
        self.assertEqual(scans[0], 0.0)
        self.assertEqual(scans[-1], 3.0)                 # a catch-up scan once the subscription is back

    def test_scan_uses_the_existing_rule(self):
        agents = [agent("w1:p1", "w1", self.app, "idle"), agent("w1:p2", "w1", self.sub, "blocked")]
        fake = self.use(agents, {"w1:p1": IDLE}, self.blocked_dialog(self.sub))
        done = server.trust_scan()
        self.assertEqual(len(done), 1)
        self.assertEqual(fake.keys, [("w1:p2", "Down"), ("w1:p2", "Enter")])

    def test_scan_does_nothing_when_off(self):
        os.environ["HV_AUTO_TRUST"] = "off"
        fake = self.use([], {})
        self.assertEqual((server.trust_scan(), fake.calls), ([], []))


class Socket(unittest.TestCase):
    """HerdrSubscription against a tiny fake herdr socket server."""

    def serve(self, replies):
        import socket
        import threading
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = os.path.join(d.name, "h.sock")
        srv = socket.socket(socket.AF_UNIX)
        srv.bind(path)
        srv.listen(1)
        self.addCleanup(srv.close)
        got = []

        def run():
            c, _ = srv.accept()
            got.append(c.makefile().readline())
            for r in replies:
                c.sendall(r.encode())
            c.close()
        threading.Thread(target=run, daemon=True).start()
        return path, got

    def test_subscribe_and_read_events(self):
        path, got = self.serve(['{"id":"x","result":{"type":"subscription_started"}}\n{"event":"pane_c',
                                'losed","data":{"pane_id":"w1:p2"}}\n'])
        s = server.HerdrSubscription([{"type": "pane.closed"}], path=path)
        self.assertEqual(s.next(1.0), {"event": "pane_closed", "data": {"pane_id": "w1:p2"}})
        with self.assertRaises(ConnectionError):
            s.next(1.0)
        s.close()
        req = __import__("json").loads(got[0])
        self.assertEqual((req["method"], req["params"]), ("events.subscribe", {"subscriptions": [{"type": "pane.closed"}]}))

    def test_refused_subscription_raises(self):
        path, _ = self.serve(['{"id":"x","error":{"code":"internal_error","message":"failed"}}\n'])
        with self.assertRaises(RuntimeError):
            server.HerdrSubscription([{"type": "pane.agent_status_changed", "pane_id": "zz"}], path=path)

    def test_no_socket_raises(self):
        with self.assertRaises(OSError):
            server.HerdrSubscription([], path="/nonexistent/herdr.sock")


class LastReply(TrustBase):
    def test_notice_is_not_the_last_reply(self):
        class Req:
            path = "/api/last-reply?pane=w1:p1"
            out = None

            def _authed(self):
                return True

            def _send(self, code, body, ctype="application/json", headers=None):
                Req.out = (code, body)
        server.EVENTS["aa11"] = {"id": "aa11", "pane": "w1:p1", "workspace": "w1", "speech": "Agent reply.",
                                 "reply": "Agent reply.", "created": 100.0, "audio": b""}
        server.EVENTS["bb22"] = {"id": "bb22", "pane": "w1:p1", "workspace": "w1", "speech": "I trusted it.",
                                 "reply": "I trusted it.", "created": 200.0, "audio": None, "notice": True}
        server.Handler.do_GET(Req())
        self.assertEqual(Req.out[0], 200)
        self.assertEqual(Req.out[1]["id"], "aa11")


if __name__ == "__main__":
    unittest.main()
