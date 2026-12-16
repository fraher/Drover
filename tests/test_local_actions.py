"""Tests for Drover's local voice actions: capturing an idea, reading the review board, listing/running tools
by voice — the hands-free path to the Tools / Ideas / Review panels. No network, no herdr, no audio.
"""
import datetime
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402


def _ts(hours_ago):
    t = datetime.datetime.now().astimezone() - datetime.timedelta(hours=hours_ago)
    return t.strftime("%Y-%m-%dT%H:%M:%S%z")


class InterpretLocal(unittest.TestCase):
    def test_idea_triggers(self):
        for phrase in ("remember this idea build a timer", "note this idea build a timer",
                       "save my idea build a timer", "new idea: build a timer"):
            self.assertEqual(server.interpret_local(phrase), {"idea": "build a timer"})

    def test_idea_without_body(self):
        self.assertEqual(server.interpret_local("remember this idea"), {"idea": ""})

    def test_review_triggers(self):
        for phrase in ("review board", "what's ready to review", "anything to review",
                       "read me the review board"):
            self.assertEqual(server.interpret_local(phrase), {"review": True})

    def test_tools_triggers(self):
        for phrase in ("my tools", "what tools do i have", "list tools", "which tools"):
            self.assertEqual(server.interpret_local(phrase), {"tools": True})

    def test_ordinary_sentence_is_none(self):
        self.assertIsNone(server.interpret_local("what's the weather today"))

    def test_run_unknown_tool_falls_through(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tools.json"
            f.write_text(json.dumps({"tools": []}))
            os.environ["HV_TOOLS_FILE"] = str(f)
            try:
                self.assertIsNone(server.interpret_local("run simplify"))
            finally:
                os.environ.pop("HV_TOOLS_FILE", None)


class RunTool(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = Path(self.d.name) / "tools.json"
        os.environ["HV_TOOLS_FILE"] = str(self.f)

    def tearDown(self):
        os.environ.pop("HV_TOOLS_FILE", None)
        self.d.cleanup()

    def test_runnable_tool(self):
        self.f.write_text(json.dumps({"tools": [
            {"id": "news", "name": "News digest", "command": "/news-digest"}]}))
        self.assertEqual(server.interpret_local("run news digest"),
                         {"run_tool": "/news-digest", "name": "News digest"})

    def test_tool_without_command_is_informational(self):
        self.f.write_text(json.dumps({"tools": [{"id": "news", "name": "News digest"}]}))
        out = server.interpret_local("run news digest")
        self.assertIn("spoken", out)
        self.assertIn("informational", out["spoken"])

    def test_runnable_tool_carries_declared_harness(self):
        self.f.write_text(json.dumps({"tools": [
            {"id": "news", "name": "News digest", "command": "/news-digest", "harness": "claude"}]}))
        self.assertEqual(server.interpret_local("run news digest"),
                         {"run_tool": "/news-digest", "name": "News digest", "harness": "claude"})


class ToolsDoc(unittest.TestCase):
    """GET /api/tools backing: HV_TOOLS_FILE wins, a missing or broken file yields an empty list."""

    def tearDown(self):
        os.environ.pop("HV_TOOLS_FILE", None)

    def test_hv_tools_file_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tools.json"
            f.write_text(json.dumps({"tools": [{"id": "x", "name": "Mine"}]}))
            os.environ["HV_TOOLS_FILE"] = str(f)
            self.assertEqual(server.tools_doc()["tools"], [{"id": "x", "name": "Mine"}])

    def test_missing_file_is_empty(self):
        os.environ["HV_TOOLS_FILE"] = "/nonexistent/path/tools.json"
        self.assertEqual(server.tools_doc(), {"tools": []})

    def test_broken_file_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "tools.json"
            f.write_text("{ not valid json")
            os.environ["HV_TOOLS_FILE"] = str(f)
            self.assertEqual(server.tools_doc(), {"tools": []})


class ToolRunNote(unittest.TestCase):
    """The harness heads-up: declared harness is authoritative, and pane_harness defaults to claude here
    (no herdr in tests), so a 'codex' tool warns and a 'claude' tool does not."""

    def test_no_note_for_empty_command(self):
        self.assertEqual(server.tool_run_note("p1", "", None), "")

    def test_no_note_when_declared_harness_matches(self):
        self.assertEqual(server.tool_run_note("p1", "/news-digest", "claude"), "")

    def test_note_when_declared_harness_differs(self):
        note = server.tool_run_note("p1", "/news-digest", "codex")
        self.assertIn("codex", note)
        self.assertIn("claude", note)


class RunToolAction(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.f = Path(self.d.name) / "tools.json"
        os.environ["HV_TOOLS_FILE"] = str(self.f)
        server.PENDING_CMD.pop("p1", None)

    def tearDown(self):
        os.environ.pop("HV_TOOLS_FILE", None)
        server.PENDING_CMD.pop("p1", None)
        self.d.cleanup()

    def test_unknown_tool(self):
        self.f.write_text(json.dumps({"tools": []}))
        out = server.run_tool_action("p1", "nope")
        self.assertEqual(out.get("status"), 404)

    def test_informational_tool(self):
        self.f.write_text(json.dumps({"tools": [{"id": "x", "name": "Notes"}]}))
        out = server.run_tool_action("p1", "x")
        self.assertIn("informational", out["spoken"])

    def test_confirm_step_previews_without_arming_voice(self):
        self.f.write_text(json.dumps({"tools": [
            {"id": "x", "name": "News", "command": "/news-digest", "harness": "codex"}]}))
        out = server.run_tool_action("p1", "x")
        self.assertIn("confirm", out)
        self.assertIn("codex", out["confirm"])            # harness heads-up shown
        self.assertEqual(out["command"], "/news-digest")  # exact command returned to echo back
        self.assertNotIn("p1", server.PENDING_CMD)         # tap path must NOT arm the spoken "yes"

    def test_run_requires_matching_expect(self):
        self.f.write_text(json.dumps({"tools": [{"id": "x", "name": "News", "command": "/news-digest"}]}))
        # confirm with no/old command does not send; it re-previews and flags the change
        out = server.run_tool_action("p1", "x", confirm=True, expect="/old-command")
        self.assertTrue(out.get("changed"))
        self.assertIn("confirm", out)
        self.assertNotIn("id", out)

    def test_lookup_by_name(self):
        self.f.write_text(json.dumps({"tools": [{"id": "x", "name": "News", "command": "/n"}]}))
        out = server.run_tool_action("p1", "News")
        self.assertIn("confirm", out)


class SpeakHelpers(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self._ideas = server.IDEAS_FILE
        server.IDEAS_FILE = Path(self.d.name) / "ideas.json"
        self.tf = Path(self.d.name) / "tools.json"
        os.environ["HV_TOOLS_FILE"] = str(self.tf)

    def tearDown(self):
        server.IDEAS_FILE = self._ideas
        os.environ.pop("HV_TOOLS_FILE", None)
        self.d.cleanup()

    def test_review_board_empty(self):
        server.IDEAS_FILE.write_text(json.dumps({"ideas": []}))
        self.assertIn("empty", server.speak_review_board().lower())

    def test_review_board_ready_and_incubating(self):
        server.IDEAS_FILE.write_text(json.dumps({"ideas": [
            {"id": "a", "text": "old idea", "status": "new", "created": _ts(72)},
            {"id": "b", "text": "fresh idea", "status": "new", "created": _ts(1)},
        ]}))
        out = server.speak_review_board()
        self.assertIn("1 idea ready", out)
        self.assertIn("old idea", out)
        self.assertIn("1 still incubating", out)

    def test_tools_empty(self):
        self.tf.write_text(json.dumps({"tools": []}))
        self.assertIn("no tools", server.speak_tools().lower())

    def test_tools_listed(self):
        self.tf.write_text(json.dumps({"tools": [
            {"name": "News digest", "status": "in_use"},
            {"name": "Lit check", "status": "draft"}]}))
        out = server.speak_tools()
        self.assertIn("2 tools", out)
        self.assertIn("News digest", out)
        self.assertIn("in use", out)


class InterpretCommandIntegration(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self._ideas = server.IDEAS_FILE
        server.IDEAS_FILE = Path(self.d.name) / "ideas.json"

    def tearDown(self):
        server.IDEAS_FILE = self._ideas
        self.d.cleanup()

    def test_capture_idea_by_voice(self):
        out = server.interpret_command("p1", "remember this idea build a timer")
        self.assertEqual(out, {"spoken": "Saved that idea."})
        ideas = server.list_ideas()["ideas"]
        self.assertEqual(len(ideas), 1)
        self.assertEqual(ideas[0]["text"], "build a timer")
        self.assertEqual(ideas[0]["source"], "voice")
        self.assertEqual(ideas[0]["status"], "new")

    def test_capture_idea_without_body_prompts(self):
        out = server.interpret_command("p1", "remember this idea")
        self.assertIn("spoken", out)
        self.assertIn("What is the idea", out["spoken"])
        self.assertFalse(server.IDEAS_FILE.exists())

    def test_review_by_voice(self):
        server.IDEAS_FILE.write_text(json.dumps({"ideas": []}))
        out = server.interpret_command("p1", "what's ready to review")
        self.assertIn("spoken", out)
        self.assertIn("empty", out["spoken"].lower())


if __name__ == "__main__":
    unittest.main()
