"""Per-space cross-project access: own (default), selected spaces, or all. Each space's choice is stored in the
config file and decides which other spaces' replies reach its panes."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server


class Policy(unittest.TestCase):
    def setUp(self):
        self._cfg = dict(server.CONFIG)
        server.CONFIG.clear()

    def tearDown(self):
        server.CONFIG.clear()
        server.CONFIG.update(self._cfg)

    def test_default_is_own_only(self):
        self.assertEqual(server.space_policy("w1"), ("own", set()))
        self.assertFalse(server.may_hear("w1", "w2"))
        self.assertTrue(server.may_hear("w1", "w1"))

    def test_selected_hears_only_listed_spaces(self):
        server.CONFIG["space_access"] = {"w1": {"mode": "selected", "allow": ["w2"]}}
        self.assertTrue(server.may_hear("w1", "w2"))
        self.assertFalse(server.may_hear("w1", "w3"))
        self.assertTrue(server.may_hear("w1", "w1"))

    def test_all_hears_everything(self):
        server.CONFIG["space_access"] = {"w1": {"mode": "all", "allow": []}}
        self.assertTrue(server.may_hear("w1", "w9"))
        self.assertTrue(server.has_cross_access("w1"))

    def test_access_is_per_space_not_global(self):
        server.CONFIG["space_access"] = {"w1": {"mode": "all", "allow": []}}
        self.assertFalse(server.may_hear("w2", "w3"))

    def test_explicit_entry_beats_legacy_orchestrator(self):
        server.CONFIG["space_access"] = {"w2": {"mode": "own", "allow": []}}
        with mock.patch.dict("os.environ", {"HV_ORCHESTRATOR": "w2"}, clear=True):
            self.assertEqual(server.space_policy("w2")[0], "own")

    def test_bad_mode_in_config_is_ignored(self):
        server.CONFIG["space_access"] = {"w1": {"mode": "root", "allow": ["w2"]}}
        self.assertEqual(server.space_policy("w1"), ("own", set()))


class Saving(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self._cfg_file = server.CONFIG_FILE
        self._cfg = dict(server.CONFIG)
        server.CONFIG_FILE = Path(self.d.name) / "config.json"
        server.CONFIG.clear()

    def tearDown(self):
        server.CONFIG_FILE = self._cfg_file
        server.CONFIG.clear()
        server.CONFIG.update(self._cfg)
        self.d.cleanup()

    def test_set_selected_persists_and_applies(self):
        server.set_space_access("w1", "selected", ["w2", "w3", "w1"])
        self.assertEqual(server.space_policy("w1"), ("selected", {"w2", "w3"}))   # own id dropped
        stored = json.loads(server.CONFIG_FILE.read_text())
        self.assertEqual(stored["space_access"]["w1"], {"mode": "selected", "allow": ["w2", "w3"]})
        self.assertEqual(oct(os.stat(server.CONFIG_FILE).st_mode & 0o777), "0o600")

    def test_switching_back_to_own_clears_selection(self):
        server.set_space_access("w1", "selected", ["w2"])
        server.set_space_access("w1", "own", ["w2"])
        self.assertEqual(server.space_policy("w1"), ("own", set()))

    def test_saving_one_space_leaves_others(self):
        server.set_space_access("w1", "all")
        server.set_space_access("w2", "selected", ["w1"])
        self.assertEqual(server.space_policy("w1")[0], "all")
        self.assertEqual(server.space_policy("w2"), ("selected", {"w1"}))

    def test_rejects_bad_mode_and_ids(self):
        with self.assertRaises(ValueError):
            server.set_space_access("w1", "everyone")
        with self.assertRaises(ValueError):
            server.set_space_access("", "own")
        with self.assertRaises(ValueError):
            server.set_space_access("w1", "selected", ["../etc"])

    def test_other_config_keys_survive(self):
        server.CONFIG_FILE.write_text(json.dumps({"port": 1234}))
        server.set_space_access("w1", "all")
        self.assertEqual(json.loads(server.CONFIG_FILE.read_text())["port"], 1234)


class EventsFilter(unittest.TestCase):
    def setUp(self):
        self._cfg = dict(server.CONFIG)
        server.CONFIG.clear()
        self._events = dict(server.EVENTS)
        server.EVENTS.clear()
        # receiver pane p1 is in w1; other spaces' panes are p2 (w2) and p3 (w3)
        self.ws = {"p1": "w1", "p2": "w2", "p3": "w3"}
        self.p = mock.patch.object(server, "pane_workspace", lambda pane: self.ws.get(pane, ""))
        self.p.start()
        for eid, pane in (("e1", "p1"), ("e2", "p2"), ("e3", "p3")):
            server.EVENTS[eid] = {"id": eid, "pane": pane, "workspace": self.ws[pane],
                                  "created": 100.0 + len(server.EVENTS), "speech": "x", "reply": "x"}

    def tearDown(self):
        self.p.stop()
        server.EVENTS.clear()
        server.EVENTS.update(self._events)
        server.CONFIG.clear()
        server.CONFIG.update(self._cfg)

    def seen(self, pane="p1"):
        return sorted(e["id"] for e in server.events_since(pane, ""))

    def test_default_sees_only_own(self):
        self.assertEqual(self.seen(), ["e1"])

    def test_selected_sees_listed_only(self):
        server.CONFIG["space_access"] = {"w1": {"mode": "selected", "allow": ["w3"]}}
        self.assertEqual(self.seen(), ["e1", "e3"])

    def test_all_sees_everything(self):
        server.CONFIG["space_access"] = {"w1": {"mode": "all", "allow": []}}
        self.assertEqual(self.seen(), ["e1", "e2", "e3"])

    def test_granting_one_space_does_not_leak_to_another(self):
        server.CONFIG["space_access"] = {"w1": {"mode": "all", "allow": []}}
        self.assertEqual(self.seen("p2"), ["e2"])


class Doc(unittest.TestCase):
    def test_doc_lists_spaces_with_modes(self):
        with mock.patch.object(server, "herdr", lambda *a: {"workspaces": [
                {"workspace_id": "w1", "label": "Main"}, {"workspace_id": "w2", "label": "Other"}]}), \
             mock.patch.dict(server.CONFIG, {"space_access": {"w1": {"mode": "selected", "allow": ["w2"]}}}):
            doc = server.space_access_doc()
        by = {s["workspace_id"]: s for s in doc["spaces"]}
        self.assertEqual(by["w1"]["mode"], "selected")
        self.assertEqual(by["w1"]["allow"], ["w2"])
        self.assertEqual(by["w2"]["mode"], "own")
        self.assertEqual(doc["modes"], ["own", "selected", "all"])

    def test_doc_is_empty_when_herdr_unreachable(self):
        def boom(*a):
            raise RuntimeError("no herdr")
        with mock.patch.object(server, "herdr", boom):
            self.assertEqual(server.space_access_doc()["spaces"], [])


if __name__ == "__main__":
    unittest.main()
