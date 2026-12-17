"""Mechanics of acoustic calibration without model inference."""
import unittest

import numpy as np


class AcousticCalibrationTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(26)
        self.titles = np.repeat(np.arange(5), 8)
        self.male = np.tile([0, 1], 20)
        self.features = rng.normal(size=(40, 3, 5))
        self.features[:, :, 1] += 2 * self.male[:, None]
        self.long = np.arange(40) % 3 != 0

    def test_unseen_title_cannot_change_either_fit(self):
        from evals.acoustic_calibration import fit
        held = self.titles == 2
        expected = fit(self.features, self.male, self.titles, self.long, held_out=2)
        self.male[held] = 1 - self.male[held]
        self.features[held] += 400
        actual = fit(self.features, self.male, self.titles, self.long, held_out=2)
        self.assertEqual(actual, expected)
        self.assertEqual(actual.training_count, 32)
        self.assertEqual(actual.calibration_count, sum(self.long & ~held))

    def test_foldable_logits_match_calibrated_probability(self):
        from evals.acoustic_calibration import fit
        from scipy.special import expit
        head = fit(self.features, self.male, self.titles, self.long)
        logits = self.features @ np.array(head.weights) + head.intercept
        weights, bias = head.folded()
        self.assertEqual(weights.shape, (5,))
        np.testing.assert_allclose(expit(self.features @ weights + bias),
                                   expit(head.slope * logits + head.offset), atol=1e-10)

    def test_joined_speech_changes_only_calibration_and_only_on_training_titles(self):
        from evals.acoustic_calibration import fit
        views = self.features[:, 1:].copy()
        base = fit(self.features, self.male, self.titles, self.long, held_out=3)
        views[(self.titles == 3) | ~self.long] += 1000
        def joined():
            return fit(self.features, self.male, self.titles, self.long,
                       held_out=3, calibration_views=views)
        self.assertEqual(joined(), base)
        views[self.long] += 2
        other = joined()
        self.assertEqual(other.weights, base.weights)
        self.assertNotAlmostEqual(other.offset, base.offset)

    def test_empty_or_truncated_views_cannot_issue_a_hint(self):
        from evals.acoustic_calibration import decisions
        for count in (0, 1):
            with self.assertRaises(ValueError):
                decisions(np.ones((3, count)), np.ones(3, dtype=bool))

    def test_both_ends_and_duration_are_required(self):
        from evals.acoustic_calibration import decisions
        probabilities = np.array([[.97, .90], [.03, .10], [.99, .02], [.89, .92], [.98, .99]])
        self.assertEqual(decisions(probabilities, np.array([1, 1, 1, 1, 0], bool)).tolist(),
                         ['male', 'female', 'unknown', 'unknown', 'unknown'])

    def test_too_few_training_titles_are_rejected(self):
        from evals.acoustic_calibration import fit
        with self.assertRaises(ValueError):
            fit(self.features, self.male, self.titles % 2, self.long, held_out=1)
