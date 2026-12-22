"""Chat history paged from a Claude session transcript (server.history_page / _lines_back)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server


def _line(obj):
    return json.dumps(obj) + "\n"


class HistoryPagingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "projects"
        self.cwd = "/work/demo"
        self.proj = self.root / "-work-demo"
        self.proj.mkdir(parents=True)
        self.path = self.proj / "11111111-2222-3333-4444-555555555555.jsonl"
        rows = [
            {"type": "user", "uuid": "u1", "timestamp": "2026-12-20T10:00:00Z", "message": {"content": "first question with some words"}},
            {"type": "assistant", "uuid": "a1", "timestamp": "2026-12-20T10:00:05Z", "message": {"content": [{"type": "text", "text": "first answer"}]}},
            {"type": "assistant", "uuid": "t1", "timestamp": "2026-12-20T10:00:06Z", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}},
            {"type": "user", "uuid": "r1", "timestamp": "2026-12-20T10:00:07Z", "message": {"content": [{"type": "tool_result", "content": "x" * 900}]}},
            {"type": "user", "uuid": "c1", "timestamp": "2026-12-20T10:00:08Z", "message": {"content": "<command-name>/clear</command-name>"}},
            {"type": "user", "uuid": "s1", "isSidechain": True, "timestamp": "2026-12-20T10:00:09Z", "message": {"content": "helper prompt"}},
            {"type": "user", "uuid": "u2", "timestamp": "2026-12-20T10:01:00Z", "message": {"content": [{"type": "text", "text": "second question"}]}},
            {"type": "assistant", "uuid": "a2", "timestamp": "2026-12-20T10:01:09Z", "message": {"content": [{"type": "text", "text": "second answer é"}]}},
        ]
        text = "".join(_line(r) for r in rows)
        self.path.write_text(text, encoding="utf-8")
        self.expected = [
            ("You", "first question with some words"),
            ("agent", "first answer"),
            ("You", "second question"),
            ("agent", "second answer é"),
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def _all_pages(self, limit):
        out, before, guard = [], None, 0
        while True:
            guard += 1
            self.assertLess(guard, 100, "paging did not terminate")
            page = server.history_page(self.path, before, limit)
            out = page["messages"] + out
            if page["next"] is None:
                return out
            before = page["next"]

    def test_pages_rebuild_the_whole_conversation_for_any_chunk_size(self):
        projects = mock.patch.object(server, "PROJECTS_DIR", self.root)
        projects.start()
        self.addCleanup(projects.stop)
        for chunk in (1, 7, 64, 4096):
            with mock.patch.object(server, "HISTORY_CHUNK", chunk):
                for limit in (1, 2, 30):
                    got = [(m["who"], m["text"]) for m in self._all_pages(limit)]
                    self.assertEqual(got, self.expected, f"chunk={chunk} limit={limit}")

    def test_first_page_is_newest_and_reports_more(self):
        projects = mock.patch.object(server, "PROJECTS_DIR", self.root)
        projects.start()
        self.addCleanup(projects.stop)
        page = server.history_page(self.path, None, 2)
        self.assertEqual([m["text"] for m in page["messages"]], ["second question", "second answer é"])
        self.assertIsNotNone(page["next"])
        self.assertEqual(page["messages"][0]["t"], int(server._ts({"timestamp": "2026-12-20T10:01:00Z"}) * 1000))
        self.assertEqual(page["session"], self.path.stem)

    def test_no_transcript_gives_empty_page(self):
        self.assertEqual(server.history_page(None, None, 5), {"messages": [], "next": None, "session": None})

    def test_partial_last_line_is_skipped_not_fatal(self):
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write('{"type": "assistant", "message": {"content": [{"type": "te')   # still being written
        projects = mock.patch.object(server, "PROJECTS_DIR", self.root)
        projects.start()
        self.addCleanup(projects.stop)
        got = [(m["who"], m["text"]) for m in self._all_pages(30)]
        self.assertEqual(got, self.expected)

    def _second_session(self):
        other = self.proj / "66666666-7777-8888-9999-000000000000.jsonl"
        other.write_text(_line({"type": "user", "uuid": "z1", "timestamp": "2026-12-20T11:00:00Z",
                                "message": {"content": "a different conversation in the same folder"}}), encoding="utf-8")
        return other

    def test_one_running_session_is_the_pane_transcript(self):
        projects = mock.patch.object(server, "PROJECTS_DIR", self.root)
        projects.start()
        self.addCleanup(projects.stop)
        self._second_session()
        with mock.patch.object(server, "_live_claude_sessions", return_value=[self.path.stem]):
            self.assertEqual(server._pane_transcript("w1:p1", self.cwd), self.path)

    def test_several_running_sessions_pick_the_one_on_the_pane_screen(self):
        projects = mock.patch.object(server, "PROJECTS_DIR", self.root)
        projects.start()
        self.addCleanup(projects.stop)
        other = self._second_session()
        live = [other.stem, self.path.stem]
        with mock.patch.object(server, "_live_claude_sessions", return_value=live), \
                mock.patch.object(server, "herdr", return_value={"text": "first question with some words\n  something else on screen here"}):
            self.assertEqual(server._pane_transcript("w1:p1", self.cwd), self.path)
            # the other session's words are on screen: it wins
        with mock.patch.object(server, "_live_claude_sessions", return_value=live), \
                mock.patch.object(server, "herdr", return_value={"text": "a different conversation in the same folder"}):
            self.assertEqual(server._pane_transcript("w1:p1", self.cwd), other)

    def test_no_running_session_falls_back_to_newest_file(self):
        projects = mock.patch.object(server, "PROJECTS_DIR", self.root)
        projects.start()
        self.addCleanup(projects.stop)
        other = self._second_session()
        os.utime(other, (os.stat(self.path).st_mtime + 60,) * 2)
        with mock.patch.object(server, "_live_claude_sessions", return_value=[]):
            self.assertEqual(server._pane_transcript("w1:p1", self.cwd), other)



class SessionIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.index = Path(self.tmp.name) / "sessions.json"
        p = mock.patch.object(server, "SESSIONS_INDEX", self.index)
        p.start()
        self.addCleanup(p.stop)
        self.path = Path(self.tmp.name) / "11111111-2222-3333-4444-555555555555.jsonl"
        self.path.write_text("", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_records_metadata_only_and_keeps_first_seen(self):
        server.note_session("w1:p1", "/work/demo", self.path)
        first = json.loads(self.index.read_text())[self.path.stem]
        self.assertEqual(first["cwd"], "/work/demo")
        self.assertEqual(first["pane"], "w1:p1")
        self.assertNotIn("text", first)
        # same pane and folder, recent: not rewritten
        server.note_session("w1:p1", "/work/demo", self.path)
        self.assertEqual(json.loads(self.index.read_text())[self.path.stem], first)
        # moved to another pane: rewritten, first_seen kept
        server.note_session("w2:p9", "/work/demo", self.path)
        moved = json.loads(self.index.read_text())[self.path.stem]
        self.assertEqual(moved["pane"], "w2:p9")
        self.assertEqual(moved["first_seen"], first["first_seen"])

    def test_no_transcript_writes_nothing(self):
        server.note_session("w1:p1", "/work/demo", None)
        self.assertFalse(self.index.exists())


if __name__ == "__main__":
    unittest.main()
