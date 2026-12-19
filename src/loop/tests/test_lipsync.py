"""Tests for Stage 2 lip sync (src/loop/speech/lipsync.py)."""
import json
import sys
import unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from speech import lipsync


class LipSyncTests(unittest.TestCase):
    def test_empty_and_silent_audio_stay_closed(self):
        empty = lipsync.analyze(np.array([], dtype=np.float32), 24000)
        self.assertEqual(empty["frames"], [])
        self.assertEqual(empty["open"], [])
        self.assertEqual(empty["stress"], [])

        silence = np.zeros(24000, dtype=np.float32)
        got = lipsync.analyze(silence, 24000)
        self.assertEqual(got["fps"], 60)
        self.assertGreater(len(got["frames"]), 50)
        self.assertEqual(max(got["open"]), 0.0)
        self.assertEqual(got["stress"], [])
        self.assertTrue(all(all(v == 0.0 for v in row) for row in got["frames"]))

    def test_each_synthetic_vowel_matches_its_own_shape(self):
        for i, vowel in enumerate(lipsync.VOWELS):
            wave = lipsync.synth_vowel(vowel, duration=0.35, sample_rate=24000)
            track = lipsync.analyze(wave, 24000)
            # Average middle steady frames (ignore attack/release edges)
            mid = np.array(track["frames"][4:-4], dtype=np.float64)
            means = mid.mean(axis=0)
            winner = lipsync.VOWELS[int(np.argmax(means))]
            self.assertEqual(winner, vowel, f"expected {vowel}, got {winner}: {dict(zip(lipsync.VOWELS, means))}")
            self.assertGreater(means[i], 0.22)  # Rounded vowels (ou/oh) naturally blend slightly

    def test_plosive_gap_closes_mouth(self):
        sr = 24000
        a = lipsync.synth_vowel("aa", duration=0.25, sample_rate=sr)
        gap = np.zeros(int(0.12 * sr), dtype=np.float32)
        o = lipsync.synth_vowel("oh", duration=0.25, sample_rate=sr)
        audio = np.concatenate([a, gap, o])
        track = lipsync.analyze(audio, sr)
        # Middle of the silence gap (~0.31 s -> frame ~18) should be closed or nearly closed
        mid_gap = track["open"][18:21]
        self.assertLess(min(mid_gap), 0.08, mid_gap)
        self.assertGreater(max(track["open"][:12]), 0.5)
        self.assertGreater(max(track["open"][25:]), 0.5)

    def test_stress_beats_detect_distinct_pulses(self):
        sr = 24000
        pulse = lipsync.synth_vowel("aa", duration=0.18, sample_rate=sr)
        gap = np.zeros(int(0.22 * sr), dtype=np.float32)
        audio = np.concatenate([pulse, gap, pulse, gap, pulse])
        track = lipsync.analyze(audio, sr)
        self.assertGreaterEqual(len(track["stress"]), 2, track["stress"])
        # Adjacent stress beats must respect >= 0.25 s separation
        for a, b in zip(track["stress"], track["stress"][1:]):
            self.assertGreaterEqual(b - a, 0.24)

    def test_calibration_and_stereo_input_are_json_safe(self):
        sr = 24000
        custom = {"aa": lipsync.synth_vowel("aa", duration=0.2, sample_rate=sr, f0=180.0)}
        profs = lipsync.calibrate_profiles(custom, sr)
        self.assertEqual(set(profs.keys()), set(lipsync.VOWELS))
        mono = lipsync.synth_vowel("ee", duration=0.2, sample_rate=sr)
        stereo = np.stack([mono, mono], axis=1)
        track = lipsync.analyze(stereo, sr, profiles=profs)
        encoded = json.dumps(track)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["fps"], 60)
        self.assertEqual(len(decoded["frames"]), len(decoded["open"]))


if __name__ == "__main__":
    unittest.main()
