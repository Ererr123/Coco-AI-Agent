"""Tests for Stage 3 emotion classifier (src/loop/speech/emotion.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from speech import emotion


class EmotionTests(unittest.TestCase):
    def test_empty_and_plain_sentences_stay_neutral(self):
        self.assertEqual(emotion.classify(""), "neutral")
        self.assertEqual(emotion.classify(None), "neutral")
        self.assertEqual(emotion.classify("I checked the file and it's fine."), "neutral")

    def test_each_emotion_matches(self):
        cases = [
            ("Hey there.", "greet"),
            ("Good morning", "greet"),
            ("Let me guess: you forgot to save.", "sarcastic"),
            ("What a surprise, it broke again.", "sarcastic"),
            ("Nope, hard pass on that one.", "dismissive"),
            ("Don\u2019t bother with that file.", "dismissive"),
            ("Haha nice try, not buying it.", "amused"),
            ("Phew, fixed it.", "relieved"),
            ("Wait, did you mean the other file?", "curious"),
            ("How does that even happen?", "curious"),
        ]
        for text, expected in cases:
            self.assertEqual(emotion.classify(text), expected, text)

    def test_common_sentences_do_not_false_positive(self):
        neutrals = [
            "Obviously the file is in src.",
            "We can do whatever you want.",
            "That's not a bad idea.",
            "There's no way to tell from the log.",
            "Sorted by date now.",
            "Finally, run the tests.",
            "Hey, I also updated the config.",
        ]
        for text in neutrals:
            self.assertEqual(emotion.classify(text), "neutral", text)


if __name__ == "__main__":
    unittest.main()
