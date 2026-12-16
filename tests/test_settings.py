"""Tests for Drover's settings layer: env > config > default precedence, neutral defaults, the /api/settings
document shape, and saving (atomic write, reload, live apply, validation, env-lock reporting). No network."""
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server


# Settings whose env vars we touch; clear them around each test so the host environment can't skew results.
_ENV_KEYS = [s["env"] for s in server.SETTINGS]


class SettingsBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_path = Path(self._tmp.name) / "config.json"
        self._old_cfg_file = server.CONFIG_FILE
        self._old_cfg = dict(server.CONFIG)
        self._old_env = {k: os.environ.get(k) for k in _ENV_KEYS}
        for k in _ENV_KEYS:
            os.environ.pop(k, None)
        server.CONFIG_FILE = self._cfg_path
        server.CONFIG.clear()

    def tearDown(self):
        server.CONFIG_FILE = self._old_cfg_file
        server.CONFIG.clear(); server.CONFIG.update(self._old_cfg)
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        server.apply_live_config()
        self._tmp.cleanup()

    def write_cfg(self, data):
        self._cfg_path.write_text(json.dumps(data))
        server.CONFIG.clear(); server.CONFIG.update(server._load_config())


class Precedence(SettingsBase):
    def test_default_when_nothing_set(self):
        self.assertEqual(server.cfg("port"), 8790)
        self.assertEqual(server.cfg("parent_agent"), "claude")
        self.assertEqual(server._resolve("port")[1], "default")

    def test_config_beats_default(self):
        self.write_cfg({"port": 9001, "parent_agent": "codex"})
        self.assertEqual(server.cfg("port"), 9001)
        self.assertEqual(server.cfg("parent_agent"), "codex")
        self.assertEqual(server._resolve("parent_agent")[1], "config")

    def test_env_beats_config(self):
        self.write_cfg({"port": 9001})
        os.environ["HV_PORT"] = "9999"
        self.assertEqual(server.cfg("port"), 9999)
        self.assertEqual(server._resolve("port")[1], "env")

    def test_empty_env_falls_through_to_config(self):
        self.write_cfg({"news_host": "pi.example"})
        os.environ["HV_NEWS_HOST"] = ""      # present but blank == not set
        self.assertEqual(server.cfg("news_host"), "pi.example")
        self.assertEqual(server._resolve("news_host")[1], "config")


class NeutralDefaults(SettingsBase):
    def test_roots_default_empty(self):
        self.assertEqual(server.cfg("file_roots"), [])
        self.assertEqual(server.cfg("audio_roots"), [])

    def test_no_personal_data_paths_in_defaults(self):
        # A default may reference the repo's own install dir (e.g. the bundled Piper voice); that is ROOT-relative
        # and portable. What must NOT ship is a personal DATA folder as a default browse/audio root.
        install = str(server.ROOT)
        for s in server.SETTINGS:
            text = json.dumps(s["default"])
            if install in text:
                continue  # install-dir-relative default (bundled asset) is fine
            for bad in ("Documents/repos", "general-assistant", "/.claude/plugins/data", "fraher"):
                self.assertNotIn(bad, text, f"{s['key']} default leaks a personal data path")


class DocShape(SettingsBase):
    def test_doc_fields_and_source(self):
        self.write_cfg({"tts": "kokoro"})
        os.environ["HV_PORT"] = "8800"
        doc = server.settings_doc()
        self.assertIn("settings", doc)
        self.assertIn("config_path", doc)
        by_key = {s["key"]: s for s in doc["settings"]}
        # env-locked port
        self.assertEqual(by_key["port"]["source"], "env")
        self.assertTrue(by_key["port"]["env_locked"])
        self.assertTrue(by_key["port"]["restart"])
        # config-sourced tts with its choices
        self.assertEqual(by_key["tts"]["source"], "config")
        self.assertFalse(by_key["tts"]["env_locked"])
        self.assertFalse(by_key["tts"]["restart"])
        self.assertEqual(by_key["tts"]["choices"], ["piper", "kokoro"])
        # folders are live (no restart)
        self.assertFalse(by_key["file_roots"]["restart"])

    def test_no_secret_in_doc(self):
        blob = json.dumps(server.settings_doc())
        self.assertNotIn(server.TOKEN, blob)
        self.assertNotIn("token", [s["key"] for s in server.settings_doc()["settings"]])


class Saving(SettingsBase):
    def test_save_writes_reloads_and_applies_live(self):
        root = self._tmp.name
        out = server.save_settings({"file_roots": [root], "parent_agent": "agy"})
        # file written, private
        self.assertTrue(self._cfg_path.exists())
        self.assertEqual(stat.S_IMODE(self._cfg_path.stat().st_mode), 0o600)
        saved = json.loads(self._cfg_path.read_text())
        self.assertEqual(saved["file_roots"], [root])
        self.assertEqual(saved["parent_agent"], "agy")
        # in-memory CONFIG reloaded and live globals rebound
        self.assertEqual(server.CONFIG["parent_agent"], "agy")
        self.assertEqual(server.PARENT_AGENT, "agy")
        self.assertIn(Path(root), server.FILE_ROOTS)
        # returned doc reflects the new values
        by_key = {s["key"]: s for s in out["settings"]}
        self.assertEqual(by_key["parent_agent"]["value"], "agy")

    def test_save_merges_not_replaces(self):
        self.write_cfg({"port": 9001})
        server.save_settings({"parent_agent": "codex"})
        merged = json.loads(self._cfg_path.read_text())
        self.assertEqual(merged["port"], 9001)       # untouched key survives
        self.assertEqual(merged["parent_agent"], "codex")

    def test_atomic_no_tempfile_left(self):
        server.save_settings({"news_host": "pi.example"})
        leftovers = [p for p in self._cfg_path.parent.iterdir() if p.name.startswith(".config.")]
        self.assertEqual(leftovers, [])

    def test_invalid_int_rejected(self):
        with self.assertRaises(ValueError):
            server.save_settings({"port": "not-a-number"})

    def test_invalid_choice_rejected(self):
        with self.assertRaises(ValueError):
            server.save_settings({"tts": "espeak"})

    def test_unknown_key_rejected(self):
        with self.assertRaises(ValueError):
            server.save_settings({"not_a_setting": 1})

    def test_env_locked_still_env_after_save(self):
        os.environ["HV_PARENT_AGENT"] = "claude"
        out = server.save_settings({"parent_agent": "codex"})
        # stored to config for later, but env still wins and the doc says so
        self.assertEqual(json.loads(self._cfg_path.read_text())["parent_agent"], "codex")
        by_key = {s["key"]: s for s in out["settings"]}
        self.assertEqual(by_key["parent_agent"]["value"], "claude")
        self.assertTrue(by_key["parent_agent"]["env_locked"])

    def test_list_from_pathsep_string(self):
        server.save_settings({"file_roots": f"/a{os.pathsep}/b"})
        self.assertEqual(json.loads(self._cfg_path.read_text())["file_roots"], ["/a", "/b"])

    def test_bad_config_file_is_ignored(self):
        self._cfg_path.write_text("{ this is not json")
        self.assertEqual(server._load_config(), {})


class Dropdowns(SettingsBase):
    """Fields with a fixed set of valid values, and suggested values, are offered as dropdowns."""

    def _by_key(self):
        return {s["key"]: s for s in server.settings_doc()["settings"]}

    def test_fixed_fields_expose_choices(self):
        s = self._by_key()
        self.assertIn("none", s["parent_agent"]["choices"])
        self.assertEqual(s["whisper_device"]["choices"], ["cpu", "cuda"])

    def test_suggested_fields_expose_options(self):
        s = self._by_key()
        self.assertIn("small.en", s["whisper_model"]["options"])
        self.assertIn("af_heart", s["kokoro_voice"]["options"])
        # Suggestions are not validation: a typed value outside the list is still accepted.
        server.save_settings({"whisper_model": "some-custom-model"})
        self.assertEqual(self._by_key()["whisper_model"]["value"], "some-custom-model")

    def test_piper_options_are_installed_voice_files(self):
        opts = self._by_key()["piper_voice"].get("options") or []   # no voices installed -> no options, not an error
        self.assertTrue(all(o.endswith(".onnx") for o in opts))

    def test_parent_agent_none_is_accepted(self):
        server.save_settings({"parent_agent": "none"})
        self.assertEqual(self._by_key()["parent_agent"]["value"], "none")

    def test_legacy_orchestrator_text_box_is_hidden(self):
        self.assertNotIn("orchestrator", self._by_key())   # replaced by Cross-project access
        server.save_settings({"orchestrator": "w2"})         # still accepted, so old configs keep working
        self.assertEqual(server.CONFIG.get("orchestrator"), "w2")

    def test_port_offers_common_ports(self):
        self.assertIn(8790, self._by_key()["port"]["options"])

    def test_public_host_suggests_tailscale_name(self):
        import subprocess as sp
        out = json.dumps({"Self": {"DNSName": "box.example.ts.net."}})
        with mock.patch.object(server.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 0, out, "")):
            self.assertEqual(server._host_suggestions(), ["box.example.ts.net"])

    def test_public_host_without_tailscale_is_plain_text(self):
        def boom(*a, **k):
            raise FileNotFoundError("tailscale")
        with mock.patch.object(server.subprocess, "run", boom):
            self.assertEqual(server._host_suggestions(), [])
            self.assertIsNone(self._by_key()["public_host"]["options"])

    def test_ssh_hosts_skip_wildcards(self):
        home = Path(tempfile.mkdtemp())
        (home / ".ssh").mkdir()
        (home / ".ssh" / "config").write_text("Host pi-box\n  User x\nHost *\n  ForwardAgent no\nHost a b?\n")
        with mock.patch.object(server.Path, "home", lambda: home):
            self.assertEqual(server._ssh_hosts(), ["pi-box", "a"])

    def test_folder_fields_carry_suggestions_others_do_not(self):
        s = self._by_key()
        self.assertIn("suggested_folders", s["file_roots"])
        self.assertNotIn("suggested_folders", s["port"])


class Seed(SettingsBase):
    def test_clean_install_shares_nothing_by_default(self):
        # A fresh install with no opt-in must NOT write the author's folders (matches the README).
        os.environ.pop("HV_SEED_LEGACY", None)
        self.assertFalse(self._cfg_path.exists())
        server.seed_config_if_missing()
        self.assertFalse(self._cfg_path.exists())

    def test_seed_restores_roots_only_when_opted_in(self):
        os.environ["HV_SEED_LEGACY"] = "1"
        try:
            self.assertFalse(self._cfg_path.exists())
            server.seed_config_if_missing()
            self.assertTrue(self._cfg_path.exists())
            seeded = json.loads(self._cfg_path.read_text())
            self.assertIn("file_roots", seeded)
            self.assertTrue(any("Documents/repos" in r for r in seeded["file_roots"]))
            self.assertEqual(seeded["parent_agent"], "claude")
            # second call must not overwrite
            self._cfg_path.write_text(json.dumps({"port": 1234}))
            server.seed_config_if_missing()
            self.assertEqual(json.loads(self._cfg_path.read_text()), {"port": 1234})
        finally:
            os.environ.pop("HV_SEED_LEGACY", None)

    def test_seed_has_no_secret(self):
        os.environ["HV_SEED_LEGACY"] = "1"
        try:
            server.seed_config_if_missing()
            self.assertNotIn(server.TOKEN, self._cfg_path.read_text())
        finally:
            os.environ.pop("HV_SEED_LEGACY", None)


class FolderBrowser(unittest.TestCase):
    """The folder picker only ever lists folders inside the user's home folder."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        (self.home / "Documents" / "repos" / "alpha").mkdir(parents=True)
        (self.home / "Documents" / "repos" / ".hidden").mkdir()
        (self.home / "notes.txt").write_text("x")
        self.p = mock.patch.object(server.Path, "home", lambda: self.home)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_lists_subfolders_only_and_skips_hidden(self):
        out = server.browse_folders(str(self.home / "Documents" / "repos"))
        self.assertEqual([d["name"] for d in out["dirs"]], ["alpha"])

    def test_default_is_home(self):
        out = server.browse_folders()
        self.assertEqual(out["path"], str(self.home))
        self.assertIsNone(out["parent"])

    def test_can_go_up_within_home(self):
        out = server.browse_folders(str(self.home / "Documents"))
        self.assertEqual(out["parent"], str(self.home))

    def test_refuses_outside_home(self):
        with self.assertRaises(ValueError):
            server.browse_folders("/etc")
        with self.assertRaises(ValueError):
            server.browse_folders(str(self.home / ".." / "elsewhere"))

    def test_refuses_a_file(self):
        with self.assertRaises(ValueError):
            server.browse_folders(str(self.home / "notes.txt"))


class HostSuggestions(unittest.TestCase):
    def test_lists_own_and_peer_tailscale_names_and_vpn_addresses(self):
        ts = json.dumps({"Self": {"DNSName": "me.example.ts.net."},
                         "Peer": {"a": {"DNSName": "laptop.example.ts.net."}}})
        ip = "2: wg0    inet 10.8.0.2/24 scope global wg0\n3: eth0    inet 192.168.1.5/24 scope global eth0\n"
        def fake(cmd, **k):
            import subprocess as sp
            return sp.CompletedProcess(cmd, 0, ts if cmd[0] == "tailscale" else ip, "")
        with mock.patch.object(server.subprocess, "run", fake):
            out = server._host_suggestions()
        self.assertEqual(out, ["me.example.ts.net", "laptop.example.ts.net", "10.8.0.2"])   # eth0 is not a VPN


if __name__ == "__main__":
    unittest.main()
