"""Usage quota panel data: Codex and Claude session parsers, missing sources, and output hygiene."""
import json
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server

CODEX_LINE = {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
    "limit_id": None, "limit_name": None,
    "primary": {"used_percent": 12.0, "window_minutes": 300, "resets_at": 1764716233},
    "secondary": {"used_percent": 8.0, "window_minutes": 10080, "resets_at": 1765217780},
    "credits": {"has_credits": False, "unlimited": False, "balance": None}}}}

CLAUDE_LINE = {"type": "system", "rate_limit_info": {"status": "rejected", "resetsAt": 1797496200,
                                                      "rateLimitType": "five_hour"},
               "plan_limit_line": "You've hit your 5-hour limit"}


def write_jsonl(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")


class CodexQuotaTests(unittest.TestCase):
    def test_primary_and_secondary_windows(self):
        with tempfile.TemporaryDirectory() as d:
            write_jsonl(Path(d) / "2025" / "12" / "01" / "rollout.jsonl",
                        [{"type": "session_meta"}, CODEX_LINE])
            q = server.codex_quota(root=d)
        self.assertEqual(q["name"], "Codex")
        self.assertTrue(q["available"])
        self.assertEqual([w["label"] for w in q["windows"]], ["5-hour", "Weekly"])
        self.assertEqual([w["used_percent"] for w in q["windows"]], [12.0, 8.0])
        self.assertEqual(q["windows"][0]["resets_at"], server._quota_iso(1764716233))
        self.assertTrue(q["windows"][0]["resets_at"].endswith("Z"))
        self.assertIsNone(q["windows"][0]["status"])

    def test_last_record_in_newest_file_wins(self):
        older = json.loads(json.dumps(CODEX_LINE))
        newer = json.loads(json.dumps(CODEX_LINE))
        newer["payload"]["rate_limits"]["primary"]["used_percent"] = 55.5
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.jsonl", Path(d) / "b.jsonl"
            write_jsonl(a, [older])
            write_jsonl(b, [older, newer])
            os.utime(a, (time.time() - 100, time.time() - 100))
            q = server.codex_quota(root=d)
        self.assertEqual(q["windows"][0]["used_percent"], 55.5)

    def test_missing_directory_is_unavailable(self):
        q = server.codex_quota(root="/nonexistent-drover-test-dir")
        self.assertFalse(q["available"])
        self.assertEqual(q["windows"], [])


class ClaudeQuotaTests(unittest.TestCase):
    def test_rejected_limit_with_reset_time(self):
        import time as _t
        line = dict(CLAUDE_LINE, rate_limit_info=dict(CLAUDE_LINE["rate_limit_info"], resetsAt=int(_t.time()) + 3600))
        with tempfile.TemporaryDirectory() as d:
            write_jsonl(Path(d) / "-home-x" / "s.jsonl", [{"type": "user"}, line])
            q = server.claude_quota(root=d)
        self.assertTrue(q["available"])
        self.assertEqual(q["note"], "limit reached")
        w = q["windows"][0]
        self.assertEqual(w["label"], "5-hour")
        self.assertEqual(w["status"], "rejected")
        self.assertIsNone(w["used_percent"])
        self.assertEqual(w["resets_at"], server._quota_iso(line["rate_limit_info"]["resetsAt"]))

    def test_no_record_says_no_recent_data(self):
        with tempfile.TemporaryDirectory() as d:
            write_jsonl(Path(d) / "s.jsonl", [{"type": "user"}])
            q = server.claude_quota(root=d)
        self.assertFalse(q["available"])
        self.assertEqual(q["note"], "no recent data")

    def test_missing_directory_is_unavailable(self):
        q = server.claude_quota(root="/nonexistent-drover-test-dir")
        self.assertFalse(q["available"])


class ProvidersTests(unittest.TestCase):
    def test_antigravity_not_available_yet(self):
        q = server.antigravity_quota()
        self.assertFalse(q["available"])
        self.assertEqual(q["note"], "not available yet")

    def test_quotas_doc_lists_three_providers_and_never_500s(self):
        doc = server.quotas_doc()
        self.assertEqual([p["name"] for p in doc["providers"]], ["Codex", "Claude", "Antigravity"])

    def test_output_has_no_paths_emails_or_tokens(self):
        with tempfile.TemporaryDirectory() as d:
            write_jsonl(Path(d) / "s.jsonl", [CODEX_LINE])
            text = json.dumps({"providers": [server.codex_quota(root=d), server.claude_quota(root=d),
                                             server.antigravity_quota()]})
        self.assertNotIn(d, text)
        self.assertNotIn(str(Path.home()), text)
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text))
        self.assertIsNone(re.search(r"\b[A-Za-z0-9_-]{32,}\b", text))
        self.assertNotIn("/", re.sub(r"\d{4}-\d{2}-\d{2}T[\d:.]+Z", "", text))


if __name__ == "__main__":
    unittest.main()


class ClaudeStaleLimitTests(unittest.TestCase):
    def test_past_reset_is_not_reported_as_reached(self):
        with tempfile.TemporaryDirectory() as d:
            write_jsonl(Path(d) / "-home-x" / "s.jsonl", [{"type": "user"}, CLAUDE_LINE])
            q = server.claude_quota(root=d)
        self.assertNotEqual(q["note"], "limit reached")
        self.assertEqual(q["windows"][0]["status"], "reset")
