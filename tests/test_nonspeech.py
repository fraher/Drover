"""Tests for _is_non_speech: coughs, sneezes and filler must not count as a turn."""
import sys; from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import unittest
import server


class NonSpeechTests(unittest.TestCase):
    def test_sound_tags_are_filtered(self):
        for t in ["cough", "sneeze", "(coughing)", "[cough]", "*sneezes*", "(sneezing)", "[laughs]", "uh", "hmm",
                  "*cough* uh", "", "   ", "..."]:
            with self.subTest(t=t):
                self.assertTrue(server._is_non_speech(t))

    def test_real_short_replies_pass(self):
        for t in ["yes", "no", "stop", "okay", "repeat", "stop coughing", "yes uh", "no sneezing today"]:
            with self.subTest(t=t):
                self.assertFalse(server._is_non_speech(t))


if __name__ == "__main__":
    unittest.main()
