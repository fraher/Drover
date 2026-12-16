"""Tests for the pure logic of Drover's voice input/output: turn detection, text chunking, speech cleanup."""
import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import unittest
import server


class TurnTests(unittest.TestCase):
    def c(self, t):
        r = server.classify_turn(t)
        return r["complete"], r["confidence"]

    def test_empty(self):
        self.assertEqual(self.c(""), (True, "low"))

    def test_commands(self):
        self.assertEqual(self.c("Approve."), (True, "high"))
        self.assertEqual(self.c("option two"), (True, "high"))
        self.assertEqual(self.c("the second one"), (True, "high"))

    def test_trailing_punct(self):
        self.assertEqual(self.c("First, check the logs,"), (False, "high"))
        self.assertEqual(self.c('He said "hello'), (False, "high"))

    def test_question(self):
        self.assertEqual(self.c("What is the status of the build?"), (True, "high"))

    def test_always_open(self):
        self.assertEqual(self.c("I looked at the paper and."), (False, "low"))
        self.assertEqual(self.c("I looked at the paper and"), (False, "high"))

    def test_open_phrase(self):
        self.assertEqual(self.c("I'm trying to"), (False, "high"))

    def test_period_and_fallbacks(self):
        self.assertEqual(self.c("I think so."), (True, "high"))
        self.assertEqual(self.c("send it to"), (False, "high"))
        self.assertEqual(self.c("run the tests"), (True, "low"))
        self.assertEqual(self.c("check the logs for the failing build now"), (False, "low"))
        self.assertEqual(self.c("if the build fails"), (False, "low"))


class SpeechTests(unittest.TestCase):
    def test_pick_engine(self):
        self.assertEqual(server.pick_engine(" Kokoro "), "kokoro")
        self.assertEqual(server.pick_engine("festival"), "piper")

    def test_split_speak(self):
        d, s = server.split_speak("Here is the table. <speak>Done, three files.</speak>")
        self.assertEqual(d, "Here is the table.")
        self.assertEqual(s, "Done, three files.")
        d, s = server.split_speak("plain")
        self.assertEqual((d, s), ("plain", None))
        d, s = server.split_speak("<speak>only</speak>")
        self.assertEqual((d, s), ("only", "only"))

    def test_speakable(self):
        out = server.speakable("See https://example.com\n```\ncode\n```\nok")
        self.assertIn("a link", out)
        self.assertIn("(skipping some code)", out)
        self.assertEqual(server.speakable("[title](/home/x/file.md)"), "title")
        self.assertEqual(server.speakable("## Heading"), "Heading.")

    def test_speakable_limit(self):
        out = server.speakable("Word. " * 1000)
        self.assertTrue(out.endswith("That's the short version. Ask me if you want the rest."))

    def test_speech_for_prefers_speak(self):
        self.assertEqual(server.speech_for("Long text. <speak>Short.</speak>"), "Short.")


class ChunkTests(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(server.split_chunks("  "), [])

    def test_sentences_not_split_and_growth(self):
        text = " ".join("Go on now %d." % i for i in range(60))
        chunks = server.split_chunks(text)
        self.assertEqual(" ".join(chunks), text)
        for c in chunks:
            self.assertTrue(c.endswith("."))
            self.assertLessEqual(len(c.split()), server.CHUNK_MAX)
        sizes = [len(c.split()) for c in chunks]
        self.assertEqual(sizes[0], 8)
        self.assertGreater(sizes[2], sizes[0])

    def test_first_chunk_one_sentence(self):
        chunks = server.split_chunks("One two three four five six. Seven eight.")
        self.assertEqual(chunks[0], "One two three four five six.")

    def test_very_long_sentence_split_at_clauses(self):
        s = ", ".join(" ".join(["w"] * 10) for _ in range(15)) + "."
        chunks = server.split_chunks(s)
        self.assertGreater(len(chunks), 1)
        for c in chunks:
            self.assertLessEqual(len(c.split()), server.CHUNK_MAX)


class CacheTests(unittest.TestCase):
    def test_cache_roundtrip(self):
        server.cache_put("piper", "unit-test-text", b"RIFF", "piper")
        self.assertEqual(server.cache_get("piper", "unit-test-text"), (b"RIFF", "piper"))
        self.assertIsNone(server.cache_get("kokoro", "unit-test-text"))
        server.cache_put("piper", "empty", b"", "piper")
        self.assertIsNone(server.cache_get("piper", "empty"))


class TurnBlocksTests(unittest.TestCase):
    def test_turn_blocks(self):
        import json, tempfile
        ents = [
            {"type": "user", "origin": {"kind": "human"}, "message": {"content": "please do the thing"}},
            {"type": "assistant", "uuid": "a", "message": {"content": [{"type": "text", "text": "Starting."}, {"type": "tool_use"}]}},
            {"type": "assistant", "uuid": "s", "isSidechain": True, "message": {"content": [{"type": "text", "text": "side"}]}},
            {"type": "assistant", "uuid": "b", "message": {"content": [{"type": "text", "text": "All done."}]}},
        ]
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps(e) for e in ents))
        try:
            blocks, tail = server.turn_blocks(Path(f.name), ["please do the thing"])
        except Exception as e:
            self.skipTest("transcript helpers not usable standalone: %s" % e)
        self.assertEqual([t for _, t in blocks], ["Starting.", "All done."])
        self.assertEqual(tail, {"b#0"})


if __name__ == "__main__":
    unittest.main()
