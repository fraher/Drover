"""Tests for Drover's voice-command recognition: the pure functions that turn spoken words into slash commands.

These cover the part a new user relies on most — discovery, synonym merge, argument handling, and fuzzy matching —
with no network, no herdr, and no live harness. Run from the repo root with the server's venv:

    .venv/bin/python -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server  # noqa: E402


class TriggerPhrases(unittest.TestCase):
    def test_pulls_quoted_phrases(self):
        self.assertIn("make a picture",
                      server._trigger_phrases("Use when the user says 'make a picture'."))

    def test_drops_slash_and_flags(self):
        out = server._trigger_phrases("Say 'draw a cat', run '/foo', pass '-v'.")
        self.assertIn("draw a cat", out)
        self.assertNotIn("/foo", out)
        self.assertNotIn("-v", out)

    def test_empty_description(self):
        self.assertEqual(server._trigger_phrases(""), [])
        self.assertEqual(server._trigger_phrases(None), [])


class TakesArgs(unittest.TestCase):
    def test_arg_ok_command(self):
        self.assertTrue(server._takes_args("code-review"))

    def test_plain_builtin_takes_none(self):
        self.assertFalse(server._takes_args("cost"))

    def test_namespaced_plugin_skill_takes_args(self):
        self.assertTrue(server._takes_args("my-plugin:build"))

    def test_no_arg_override(self):
        orig = server._ARG_NONE
        server._ARG_NONE = set(orig) | {"my-plugin:watch"}
        try:
            self.assertFalse(server._takes_args("my-plugin:watch"))
        finally:
            server._ARG_NONE = orig


class Build(unittest.TestCase):
    def test_drops_args_for_no_arg_command(self):
        self.assertEqual(server._build("cost", "have we spent"), "/cost")

    def test_keeps_args_for_arg_command(self):
        self.assertEqual(server._build("generate-image", "a red bird"), "/generate-image a red bird")

    def test_strips_trailing_politeness(self):
        self.assertEqual(server._build("code-review", "the changes please"), "/code-review the changes")

    def test_namespaced_keeps_brief(self):
        self.assertEqual(server._build("my-plugin:build", "a todo app"), "/my-plugin:build a todo app")


class UserSynonyms(unittest.TestCase):
    def test_local_file_merges(self):
        before = dict(server.COMMAND_SYNONYMS)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "synonyms.json"
            f.write_text(json.dumps({"my-plugin:build": ["spin up a project", "build me"]}))
            os.environ["HV_SYNONYMS_FILE"] = str(f)
            try:
                server._load_user_synonyms()
                self.assertIn("my-plugin:build", server.COMMAND_SYNONYMS)
                self.assertIn("spin up a project", server.COMMAND_SYNONYMS["my-plugin:build"])
            finally:
                os.environ.pop("HV_SYNONYMS_FILE", None)
                server.COMMAND_SYNONYMS.clear()
                server.COMMAND_SYNONYMS.update(before)

    def test_missing_file_is_ignored(self):
        os.environ["HV_SYNONYMS_FILE"] = "/no/such/path/synonyms.json"
        try:
            server._load_user_synonyms()  # must not raise
        finally:
            os.environ.pop("HV_SYNONYMS_FILE", None)


class ResolveCommand(unittest.TestCase):
    """Resolve against a deterministic catalog: real builtins + synonyms + one fake discovered plugin skill.

    The fake adapter stands in for a discovered skill so the test doesn't depend on which skills happen to be
    installed. A namespaced skill (my-plugin:build) exercises discovery, bare-name aliasing, and argument
    passthrough together — exactly the path a new user's own plugins take.
    """

    def setUp(self):
        self._adapters = server._HARNESS_ADAPTERS
        server._HARNESS_ADAPTERS = {
            "claude": lambda: {"my-plugin:build": ["build me", "make me a"]},
            "codex": dict, "agy": dict,
        }
        server._catalog_cache.clear()
        self.cat = server.harness_catalog("claude")

    def tearDown(self):
        server._HARNESS_ADAPTERS = self._adapters
        server._catalog_cache.clear()

    def resolve(self, text):
        return server._resolve_command(text, self.cat)

    def test_exact_multiword(self):
        self.assertEqual(self.resolve("code review"), ("/code-review", True))

    def test_synonym_phrase(self):
        cmd, confident = self.resolve("clean up this file")
        self.assertEqual(cmd, "/simplify")
        self.assertTrue(confident)

    def test_plain_builtin(self):
        self.assertEqual(self.resolve("cost"), ("/cost", True))

    def test_discovered_skill_by_spoken_name(self):
        cmd, confident = self.resolve("my plugin build a todo app")
        self.assertEqual(cmd, "/my-plugin:build a todo app")
        self.assertTrue(confident)

    def test_discovered_skill_bare_name_alias(self):
        cmd, confident = self.resolve("build a todo app")
        self.assertEqual(cmd, "/my-plugin:build a todo app")
        self.assertTrue(confident)

    def test_discovered_skill_synonym_with_args(self):
        cmd, confident = self.resolve("build me a todo app")
        self.assertEqual(cmd, "/my-plugin:build a todo app")
        self.assertTrue(confident)

    def test_fuzzy_typo_is_not_confident(self):
        cmd, confident = self.resolve("securty review")
        self.assertEqual(cmd, "/security-review")
        self.assertFalse(confident)

    def test_builtins_present(self):
        canons = {c for _, c in self.cat["spoken"]}
        for b in ("clear", "compact", "status", "model", "code-review", "simplify"):
            self.assertIn(b, canons)


if __name__ == "__main__":
    unittest.main()
