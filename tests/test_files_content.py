import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent)); import server

import json
import os
import tempfile
import time
import unittest
from pathlib import Path as P


class SafeFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = P(self.tmp.name).resolve() / "root"
        self.root.mkdir()
        self.outside = P(self.tmp.name).resolve() / "outside"
        self.outside.mkdir()
        self._roots = server.FILE_ROOTS
        server.FILE_ROOTS = [self.root]
        self.T = server.FILE_TYPES

    def tearDown(self):
        server.FILE_ROOTS = self._roots
        self.tmp.cleanup()

    def mk(self, rel, data=b"x", base=None):
        p = (base or self.root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def check(self, p, limit=1 << 20):
        return server.safe_file(str(p), self.T, limit)

    def test_allowed(self):
        p = self.mk("proj/chart.png")
        self.assertEqual(self.check(p), p)

    def test_file_url_and_case(self):
        p = self.mk("a/B.PNG")
        self.assertEqual(server.safe_file("file://" + str(p), self.T, 100), p)

    def test_bad_inputs(self):
        for raw in ("", "a\0b.png", "rel/x.png"):
            with self.assertRaises(PermissionError):
                server.safe_file(raw, self.T, 100)

    def test_bad_extension(self):
        for name in ("a.py", "a.sh", "noext"):
            with self.assertRaises(PermissionError):
                self.check(self.mk(name))

    def test_outside_root(self):
        with self.assertRaises(PermissionError) as c:
            self.check(self.mk("a.png", base=self.outside))
        self.assertIn("outside", str(c.exception))

    def test_dotdot_traversal(self):
        self.mk("a.png", base=self.outside)
        with self.assertRaises(PermissionError):
            self.check(self.root / ".." / "outside" / "a.png")

    def test_dotdot_that_stays_inside_ok(self):
        p = self.mk("a/x.png")
        self.assertEqual(self.check(self.root / "a" / ".." / "a" / "x.png"), p)

    def test_symlink_escape(self):
        target = self.mk("secret.png", base=self.outside)
        link = self.root / "link.png"
        link.symlink_to(target)
        with self.assertRaises(PermissionError):
            self.check(link)

    def test_symlink_inside_ok(self):
        target = self.mk("real.png")
        link = self.root / "alias.png"
        link.symlink_to(target)
        self.assertEqual(self.check(link), target)

    def test_hidden(self):
        for rel in (".hidden.png", "d/.cache/x.png"):
            with self.assertRaises(PermissionError) as c:
                self.check(self.mk(rel))
            self.assertIn("hidden", str(c.exception))

    def test_secret_names(self):
        for rel in ("my_token.png", "Secrets/a.pdf", "id_rsa.txt", "x/password.txt", "private/a.md",
                    "apikey.json", "a/credentials.csv", "server.py.txt"):
            with self.assertRaises(PermissionError, msg=rel):
                self.check(self.mk(rel))

    def test_root_name_not_examined(self):
        r = self.root / "private_area"
        r.mkdir()
        server.FILE_ROOTS = [r]
        p = self.mk("ok.png", base=r)
        self.assertEqual(self.check(p), p)

    def test_missing(self):
        with self.assertRaises(FileNotFoundError):
            self.check(self.root / "nope.png")

    def test_directory_not_file(self):
        (self.root / "d.png").mkdir()
        with self.assertRaises(FileNotFoundError):
            self.check(self.root / "d.png")

    def test_too_large(self):
        p = self.mk("big.png", b"x" * 50)
        with self.assertRaises(PermissionError):
            self.check(p, limit=10)
        self.assertEqual(self.check(p, limit=50), p)

    def test_embed_html_only(self):
        self.assertEqual(server.embed_file(str(self.mk("p.html"))), self.root / "p.html")
        with self.assertRaises(PermissionError):
            server.embed_file(str(self.mk("p.png")))

    def test_refuses_server_py_itself(self):
        server.FILE_ROOTS = [P(server.__file__).resolve().parent]
        with self.assertRaises(PermissionError):
            server.safe_file(server.__file__, {".py": "text/x-python"}, 1 << 30)

    def test_default_file_roots_are_empty(self):
        # Nothing personal ships: with no env and no config, file sharing is off (no folders, so never bare ~/Documents).
        old_env, old_cfg = os.environ.pop("HV_FILE_ROOTS", None), dict(server.CONFIG)
        try:
            server.CONFIG.clear()
            roots = [P(x).expanduser() for x in server.cfg("file_roots")]
            self.assertEqual(roots, [])
            self.assertNotIn(server.HOME / "Documents", roots)
        finally:
            server.CONFIG.clear(); server.CONFIG.update(old_cfg)
            if old_env is not None:
                os.environ["HV_FILE_ROOTS"] = old_env

    def test_type_tables(self):
        self.assertNotIn(".py", server.FILE_TYPES)
        self.assertIn(".svg", server.IMAGE_TYPES)
        self.assertIn(".pdf", server.DOWNLOAD_TYPES)


class Uploads(unittest.TestCase):
    PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._root = server.UPLOAD_ROOT
        server.UPLOAD_ROOT = P(self.tmp.name) / "uploads"
        server.UPLOAD_ROOT.mkdir()

    def tearDown(self):
        server.UPLOAD_ROOT = self._root
        self.tmp.cleanup()

    def test_safe_name(self):
        f = server.safe_upload_name
        self.assertEqual(f("../../etc/passwd.txt"), "passwd.txt")
        self.assertEqual(f("a\\b\\c.PNG"), "c.png")
        self.assertEqual(f("my photo (1).jpg"), "my_photo_1.jpg")
        self.assertEqual(f(""), "file")
        self.assertEqual(f("...."), "file")
        self.assertEqual(f("x" * 200 + ".txt"), "x" * 80 + ".txt")

    def test_sniff(self):
        s = server.sniff_ok
        self.assertTrue(s(".png", self.PNG))
        self.assertFalse(s(".png", b"hello"))
        self.assertTrue(s(".jpg", b"\xff\xd8\xff\xe0"))
        self.assertTrue(s(".gif", b"GIF89a.."))
        self.assertTrue(s(".webp", b"RIFF\0\0\0\0WEBP"))
        self.assertFalse(s(".webp", b"RIFF\0\0\0\0WAVE"))
        self.assertTrue(s(".heic", b"\0\0\0\x18ftypheic"))
        self.assertFalse(s(".heic", b"\0\0\0\x18ftypxxxx"))
        self.assertTrue(s(".pdf", b"junk%PDF-1.4"))
        self.assertTrue(s(".docx", b"PK\x03\x04rest"))
        self.assertFalse(s(".zip", b"notzip"))
        self.assertTrue(s(".txt", b"plain text"))
        self.assertFalse(s(".txt", b"bin\0ary"))

    def test_save_ok(self):
        info = server.save_upload("pic.PNG", self.PNG)
        self.assertEqual((info["name"], info["kind"], info["size"]), ("pic.png", "image", len(self.PNG)))
        f = server.find_upload(info["id"])
        self.assertEqual(f.read_bytes(), self.PNG)
        self.assertEqual(f.stat().st_mode & 0o777, 0o600)

    def test_save_rejections(self):
        for name, data, frag in (("a.png", b"", "empty"), ("a.sh", b"echo", "type"),
                                 ("a.svg", b"<svg/>", "type"), ("a.png", b"text", "match"),
                                 ("a.exe", b"MZ", "type")):
            with self.assertRaises(ValueError, msg=name) as c:
                server.save_upload(name, data)
            self.assertIn(frag, str(c.exception))

    def test_too_big(self):
        with self.assertRaises(ValueError) as c:
            server.save_upload("a.txt", b"a" * (server.UPLOAD_MAX + 1))
        self.assertIn("too big", str(c.exception))

    def test_find_upload_rejects_bad_ids(self):
        server.save_upload("a.png", self.PNG)
        for bad in ("../x", "short", "a" * 41, None, 5, "a/b" + "c" * 20):
            self.assertIsNone(server.find_upload(bad))
        self.assertIsNone(server.find_upload("A" * 24))

    def test_attachment_note(self):
        a = server.save_upload("a.png", self.PNG)
        b = server.save_upload("b.txt", b"hi")
        n = server.attachment_note([a["id"], "nonexistent_id_0000000", b["id"]])
        self.assertIn("(image)", n)
        self.assertIn("(text)", n)
        self.assertIn("images can be viewed", n)
        self.assertEqual(server.attachment_note(["nonexistent_id_0000000"]), "")

    def test_cleanup(self):
        a = server.save_upload("a.png", self.PNG)
        d = server.find_upload(a["id"]).parent
        old = time.time() - 31 * 86400
        os.utime(d, (old, old))
        b = server.save_upload("b.png", self.PNG)
        self.assertEqual(server.cleanup_uploads(), 1)
        self.assertIsNone(server.find_upload(a["id"]))
        self.assertIsNotNone(server.find_upload(b["id"]))


class Ideas(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._f = server.IDEAS_FILE
        server.IDEAS_FILE = P(self.tmp.name) / "ideas.json"

    def tearDown(self):
        server.IDEAS_FILE = self._f
        self.tmp.cleanup()

    def test_empty(self):
        self.assertEqual(server.list_ideas(), {"ideas": []})

    def test_add_shape(self):
        i = server.add_idea("  tide clock ", "voice")
        self.assertEqual((i["text"], i["source"], i["status"]), ("tide clock", "voice", "new"))
        self.assertEqual(len(i["id"]), 12)
        self.assertEqual(server.list_ideas()["ideas"], [i])
        self.assertEqual(server.add_idea("x", "email")["source"], "chat")

    def test_add_validation(self):
        for t in ("", "   ", None):
            with self.assertRaises(ValueError):
                server.add_idea(t, "voice")
        with self.assertRaises(ValueError):
            server.add_idea("x" * 2001, "voice")
        self.assertEqual(server.add_idea("x" * 2000, "voice")["text"], "x" * 2000)

    def test_preserves_extra_keys(self):
        server.IDEAS_FILE.write_text(json.dumps({"_pending": {"a": 1}, "ideas": []}))
        server.add_idea("y", "chat")
        self.assertEqual(server.list_ideas()["_pending"], {"a": 1})

    def test_comment_potential_status(self):
        i = server.add_idea("z", "chat")
        c = server.add_idea_comment(i["id"], "hmm")
        self.assertEqual(c["status"], "reviewing")
        self.assertEqual(c["comments"][0]["text"], "hmm")
        j = server.add_idea("w", "chat")
        p = server.set_idea_potential(j["id"], "HIGH", "good")
        self.assertEqual((p["potential"]["rating"], p["status"]), ("high", "reviewing"))
        self.assertEqual(server.set_idea_status(j["id"], "dead_end")["status"], "dead_end")
        for fn, args in ((server.add_idea_comment, (i["id"], " ")), (server.add_idea_comment, ("nope", "x")),
                         (server.set_idea_potential, (i["id"], "huge", "")), (server.set_idea_status, (i["id"], "done")),
                         (server.set_idea_status, ("nope", "new"))):
            with self.assertRaises(ValueError):
                fn(*args)


class ReviewBoard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._f = server.IDEAS_FILE
        server.IDEAS_FILE = P(self.tmp.name) / "ideas.json"

    def tearDown(self):
        server.IDEAS_FILE = self._f
        self.tmp.cleanup()

    @staticmethod
    def ts(hours_ago):
        return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(time.time() - hours_ago * 3600))

    def test_board(self):
        ideas = [
            {"id": "a", "text": "old", "status": "new", "created": self.ts(60)},
            {"id": "b", "text": "older", "status": "reviewing", "created": self.ts(100), "comments": [{"text": "c"}]},
            {"id": "c", "text": "fresh", "status": "new", "created": self.ts(2)},
            {"id": "d", "text": "done", "status": "approved", "created": self.ts(200)},
            {"id": "e", "text": "bad ts", "status": "new", "created": "garbage"},
        ]
        server.IDEAS_FILE.write_text(json.dumps({"ideas": ideas}))
        r = server.review_board()
        self.assertEqual(r["review_after_hours"], 48)
        self.assertEqual([x["id"] for x in r["ready"]], ["b", "a"])
        self.assertEqual(r["incubating"], 1)
        self.assertEqual(r["ready"][1]["comments"], [])
        self.assertIsNone(r["ready"][1]["potential"])
        self.assertAlmostEqual(r["ready"][0]["age_hours"], 100, delta=0.2)

    def test_age_none(self):
        self.assertIsNone(server._idea_age_hours({"created": "x"}))
        self.assertIsNone(server._idea_age_hours({}))


class NewsAndAudio(unittest.TestCase):
    def test_news_off_without_host(self):
        old = server.NEWS_HOST
        server.NEWS_HOST = ""
        try:
            with self.assertRaises(RuntimeError) as c:
                server.latest_news()
            self.assertIn("HV_NEWS_HOST", str(c.exception))
        finally:
            server.NEWS_HOST = old

    def test_audio_none_when_roots_missing(self):
        old = server.AUDIO_ROOTS
        server.AUDIO_ROOTS = [P("/nonexistent-hv-audio-root")]
        try:
            self.assertIsNone(server.latest_audio())
        finally:
            server.AUDIO_ROOTS = old

    def test_audio_newest_and_title(self):
        with tempfile.TemporaryDirectory() as t:
            root = P(t)
            d1 = root / "order-3-old-show"
            d2 = root / "order-12-weekly_brief"
            d1.mkdir(); d2.mkdir()
            big = b"\0" * (210 * 1024)
            (d1 / "a.mp3").write_bytes(big)
            (d2 / "b.m4a").write_bytes(big)
            (root / "small.mp3").write_bytes(b"x")
            old = time.time() - 3600
            os.utime(d1 / "a.mp3", (old, old))
            saved = server.AUDIO_ROOTS
            server.AUDIO_ROOTS = [root]
            try:
                a = server.latest_audio()
            finally:
                server.AUDIO_ROOTS = saved
            self.assertEqual(a["title"], "weekly brief")
            self.assertEqual(a["type"], "audio/mp4")
            self.assertTrue(a["path"].endswith("b.m4a"))


if __name__ == "__main__":
    unittest.main()
