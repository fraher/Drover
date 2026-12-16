import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server
import unittest
from unittest import mock


def A(pane, ws, agent="claude"):
    return {"pane_id": pane, "workspace_id": ws, "agent": agent}


class ParentAgents(unittest.TestCase):
    def pick(self, agents, pref="claude"):
        with mock.patch.object(server, "PARENT_AGENT", pref):
            return {a["workspace_id"]: a["pane_id"] for a in server.parent_agents(agents)}

    def test_one_per_workspace(self):
        r = self.pick([A("w1-p1", "w1"), A("w1-p2", "w1"), A("w2-p1", "w2")])
        self.assertEqual(r, {"w1": "w1-p1", "w2": "w2-p1"})

    def test_agent_type_beats_number(self):
        self.assertEqual(self.pick([A("w1-p1", "w1", "codex"), A("w1-p2", "w1")])["w1"], "w1-p2")

    def test_numeric_order(self):
        self.assertEqual(self.pick([A("w1-p10", "w1"), A("w1-p9", "w1")])["w1"], "w1-p9")

    def test_preference_disabled(self):
        self.assertEqual(self.pick([A("w1-p1", "w1", "codex"), A("w1-p2", "w1")], "none")["w1"], "w1-p1")

    def test_case_insensitive_type(self):
        self.assertEqual(self.pick([A("w1-p1", "w1", "codex"), A("w1-p2", "w1", "Claude")])["w1"], "w1-p2")


class Orchestrator(unittest.TestCase):
    """The legacy single-orchestrator setting: it grants 'all' to that one space, and nothing else."""
    def policy(self, env, ws):
        with mock.patch.dict("os.environ", env, clear=True), mock.patch.object(server, "CONFIG", {}):
            return server.space_policy(ws)[0]

    def test_explicit_grants_all_to_that_space_only(self):
        self.assertEqual(self.policy({"HV_ORCHESTRATOR": "w2"}, "w2"), "all")
        self.assertEqual(self.policy({"HV_ORCHESTRATOR": "w2"}, "w1"), "own")

    def test_none_grants_nothing(self):
        self.assertEqual(self.policy({"HV_ORCHESTRATOR": "None"}, "w1"), "own")

    def test_launching_space_is_not_special_any_more(self):
        # HERDR_WORKSPACE_ID used to make the launching space the orchestrator. It no longer does.
        self.assertEqual(self.policy({"HERDR_WORKSPACE_ID": "w1"}, "w1"), "own")

    def test_nothing_set_is_own_only(self):
        self.assertEqual(self.policy({}, "w1"), "own")


class NextSteps(unittest.TestCase):
    def test_todos_win(self):
        self.assertEqual(server._next_steps("Next steps:\n- x one two three", ["do a", "do b"]), ["do a", "do b"])

    def test_list_under_heading(self):
        text = "Done.\n\nNext steps:\n- Write the tests\n- Update docs\n- Ship it\n- Extra"
        self.assertEqual(server._next_steps(text, []), ["Write the tests", "Update docs", "Ship it"])

    def test_trailing_question(self):
        self.assertEqual(server._next_steps("All good.\n\nWant me to run the tests?", []),
                         ["Want me to run the tests?"])

    def test_nothing(self):
        self.assertEqual(server._next_steps("Finished the work.", []), [])


class Plain(unittest.TestCase):
    def test_strips_markup(self):
        s = server._plain("See [docs](https://x.io) in `/home/a/b.py` and **bold**")
        self.assertIn("docs", s)
        self.assertNotIn("http", s)
        self.assertNotIn("*", s)

    def test_path_and_url(self):
        s = server._plain("open /home/a/b.py or https://x.io/y")
        self.assertIn("a file", s)
        self.assertIn("a link", s)

    def test_truncates_at_sentence(self):
        s = server._plain("First sentence here. " + "word " * 40, 30)
        self.assertEqual(s, "First sentence here.")

    def test_first_sentences(self):
        self.assertEqual(server._first_sentences("One. Two. Three.", 2), "One. Two.")


class ReadPrompt(unittest.TestCase):
    def prompt(self, screen):
        with mock.patch.object(server, "herdr", return_value=screen):
            return server.read_prompt("p1")

    def test_numbered_menu(self):
        p = self.prompt("Do you want to proceed?\n❯ 1. Yes\n  2. No (esc)\nEsc to cancel")
        self.assertEqual(p, {"question": "Do you want to proceed?", "options": ["Yes", "No"], "selected": 0})

    def test_selected_second(self):
        p = self.prompt("Pick one?\n  1. A\n❯ 2. B\nEnter to confirm")
        self.assertEqual(p["selected"], 1)

    def test_no_dialog(self):
        self.assertIsNone(self.prompt("just some output\nnothing here"))

    def test_choose_sends_keys(self):
        calls = []

        def fake(*a, **k):
            calls.append(a)
            return "Pick?\n❯ 1. A\n  2. B\nEnter to confirm"
        with mock.patch.object(server, "herdr", side_effect=fake), mock.patch.object(server.time, "sleep"):
            r = server.choose("p1", 1)
        self.assertEqual(r["chose"], "B")
        self.assertEqual([c[3] for c in calls if c[1] == "send-keys"], ["Down", "Enter"])


if __name__ == "__main__":
    unittest.main()
