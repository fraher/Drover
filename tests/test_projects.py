"""Starting a project: a folder (new, inside the projects folder, or an existing one inside home), a herdr space on
it, and the default assistant started there. Also the voice route: asks first, creates only on a yes."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server


class FakeHerdr:
    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kw):
        self.calls.append(args)
        if args[:2] == ("workspace", "create"):
            return {"workspace": {"workspace_id": "w9", "label": args[args.index("--label") + 1]}}
        return {}


class Base(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.patches = [
            mock.patch.object(server.Path, "home", lambda: self.home),
            mock.patch.dict(server.CONFIG, {"parent_agent": "claude", "projects_root": ""}, clear=False),
        ]
        for p in self.patches:
            p.start()
        self.fake = FakeHerdr()
        self.hp = mock.patch.object(server, "herdr", self.fake)
        self.hp.start()

    def tearDown(self):
        self.hp.stop()
        for p in self.patches:
            p.stop()


class CreateProject(Base):
    def test_new_folder_inside_default_projects_folder(self):
        out = server.create_project("Atlas", confirm=True)
        self.assertTrue((self.home / "Documents" / "repos" / "Atlas").is_dir())
        self.assertEqual(out["workspace_id"], "w9")
        ws_call = [c for c in self.fake.calls if c[:2] == ("workspace", "create")][0]
        self.assertIn("--label", ws_call)
        self.assertIn(str(self.home / "Documents" / "repos" / "Atlas"), ws_call)
        agent_call = [c for c in self.fake.calls if c[:2] == ("agent", "start")][0]
        self.assertEqual(agent_call[-1], "claude")
        self.assertIn("w9", agent_call)

    def test_uses_the_projects_folder_setting(self):
        chosen = self.home / "work"
        chosen.mkdir()
        with mock.patch.dict(server.CONFIG, {"projects_root": str(chosen)}):
            server.create_project("Atlas", confirm=True)
        self.assertTrue((chosen / "Atlas").is_dir())

    def test_existing_folder_is_started_not_recreated(self):
        existing = self.home / "old-site"
        existing.mkdir()
        out = server.create_project(folder=str(existing), confirm=True)
        self.assertEqual(out["path"], str(existing.resolve()))
        self.assertEqual(out["label"], "old-site")

    def test_default_assistant_none_creates_space_without_agent(self):
        with mock.patch.dict(server.CONFIG, {"parent_agent": "none"}):
            out = server.create_project("Quiet", confirm=True)
        self.assertIsNone(out["agent"])
        self.assertFalse([c for c in self.fake.calls if c[:2] == ("agent", "start")])

    def test_refuses_without_confirm(self):
        with self.assertRaises(ValueError):
            server.create_project("Atlas")
        self.assertFalse((self.home / "Documents" / "repos" / "Atlas").exists())

    def test_refuses_existing_name(self):
        (self.home / "Documents" / "repos" / "Atlas").mkdir(parents=True)
        with self.assertRaises(ValueError):
            server.create_project("Atlas", confirm=True)

    def test_refuses_bad_names(self):
        for bad in ("../escape", "/etc", "", "a/b", "x" * 61):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                server.create_project(bad, confirm=True)

    def test_refuses_folders_outside_home(self):
        with self.assertRaises(ValueError):
            server.create_project(folder="/etc", confirm=True)

    def test_refuses_projects_folder_outside_home(self):
        with mock.patch.dict(server.CONFIG, {"projects_root": "/tmp"}):
            with self.assertRaises(ValueError):
                server.create_project("Atlas", confirm=True)

    def test_settings_reject_a_projects_folder_outside_home(self):
        import json
        with mock.patch.object(server, "CONFIG_FILE", self.home / "config.json"):
            with self.assertRaises(ValueError):
                server.save_settings({"projects_root": "/etc"})


class VoiceProjects(Base):
    def setUp(self):
        super().setUp()
        server.PENDING_PROJECT.clear()
        server.PENDING_CMD.clear()

    def tearDown(self):
        server.PENDING_PROJECT.clear()
        super().tearDown()

    def test_phrase_is_recognised(self):
        self.assertEqual(server.interpret_local("new project called Atlas"), {"project": "Atlas"})
        self.assertEqual(server.interpret_local("start a new project named Atlas."), {"project": "Atlas"})
        self.assertEqual(server.interpret_local("new project"), {"project": ""})

    def test_ordinary_chat_is_not_a_project(self):
        self.assertIsNone(server.interpret_local("I have a new project idea for the team"))

    def test_asks_for_a_name_when_none_given(self):
        out = server.interpret_command("p1", "new project")
        self.assertIn("spoken", out)
        self.assertNotIn("p1", server.PENDING_PROJECT)

    def test_asks_first_and_creates_only_on_yes(self):
        out = server.interpret_command("p1", "new project called Atlas")
        self.assertIn("confirm", out)
        self.assertNotIn("/", out["confirm"].split("called")[1].split("in your")[0])   # no paths spoken
        self.assertFalse((self.home / "Documents" / "repos" / "Atlas").exists())
        yes = server.interpret_command("p1", "yes")
        self.assertEqual(yes, {"project": {"name": "Atlas"}})

    def test_no_cancels_and_creates_nothing(self):
        server.interpret_command("p1", "new project called Atlas")
        out = server.interpret_command("p1", "no")
        self.assertIn("cancelled", out["confirm"].lower())
        self.assertNotIn("p1", server.PENDING_PROJECT)

    def test_voice_reply_reports_failure_in_plain_words(self):
        (self.home / "Documents" / "repos" / "Atlas").mkdir(parents=True)
        reply = server.project_voice_reply({"name": "Atlas"})
        self.assertIn("couldn't start", reply)

    def test_voice_reply_names_the_assistant_started(self):
        reply = server.project_voice_reply({"name": "Atlas"})
        self.assertIn("Claude", reply)


if __name__ == "__main__":
    unittest.main()
