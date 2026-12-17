"""Fit a small, title-disjoint probe on frozen layer-16 features, outside playback."""
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Probe:
    weights: tuple[float, ...]
    intercept: float
    slope: float
    offset: float
    training_count: int
    calibration_count: int

    def folded(self):
        """Combine standardization, linear classifier and Platt map into a single logit."""
        return np.asarray(self.weights) * self.slope, self.intercept * self.slope + self.offset


def _linear(x, y):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    scaler = StandardScaler()
    classifier = LogisticRegression(C=.01, class_weight='balanced', max_iter=1000)
    classifier.fit(scaler.fit_transform(x), y)
    weights = classifier.coef_[0] / scaler.scale_
    return weights, float(classifier.intercept_[0] - scaler.mean_ @ weights)


def fit(features, male, titles, eligible, *, held_out=None, calibration_views=None):
    """Pass confirmed references only. The three views are whole, first and last.

    The outer title is invisible to both stages. Within the training set, each
    calibration logit comes from a model that has never seen its source title.
    Duplicating the single view of shorter phrases gives each eligible phrase
    the same weight as the two three-second views of longer phrases. For
    windowed hints, pass both ends of the assigned speaker's joined audio
    as calibration_views. The base model still learns from isolated labels.
    """
    from sklearn.linear_model import LogisticRegression
    if features.ndim != 3 or features.shape[1] != 3 or any(
        v.shape != (len(features),) for v in (male, titles, eligible)
    ):
        raise ValueError('Expected three feature views and one label per utterance')
    views = features[:, 1:] if calibration_views is None else calibration_views
    if views.shape != features[:, 1:].shape:
        raise ValueError('Expected two calibration views per utterance')
    keep = np.ones(len(titles), bool) if held_out is None else titles != held_out
    x, y, groups, allowed = features[keep], male[keep], titles[keep], eligible[keep]
    views = views[keep]
    if len(np.unique(groups)) < 2 or set(np.unique(y)) != {0, 1} or allowed.dtype != bool:
        raise ValueError('Calibration needs separate titles and two confirmed classes')
    scores = np.full((len(x), 2), np.nan)
    for title in np.unique(groups):
        test = groups == title
        w, b = _linear(x[~test, 0], y[~test])
        scores[test] = views[test] @ w + b
    if not np.isfinite(scores[allowed]).all() or set(np.unique(y[allowed])) != {0, 1}:
        raise ValueError('Missing held-out calibration scores')
    platt = LogisticRegression(C=1., max_iter=1000)
    platt.fit(scores[allowed].reshape(-1, 1), np.repeat(y[allowed], 2),
              sample_weight=np.full(2 * allowed.sum(), .5))
    w, b = _linear(x[:, 0], y)
    return Probe(tuple(map(float, w)), b, float(platt.coef_[0, 0]), float(platt.intercept_[0]),
                 len(y), int(allowed.sum()))


def decisions(probability_male, eligible):
    """Apply the same confidence gate and agreement requirement as V5."""
    from engine.media.recognition.acoustic import THRESHOLD
    p = np.asarray(probability_male)
    eligible = np.asarray(eligible)
    if p.ndim != 2 or p.shape[1] != 2 or eligible.shape != (len(p),) or eligible.dtype != bool:
        raise ValueError('Expected two endpoint scores and a boolean mask per utterance')
    if not np.isfinite(p).all() or np.any((p < 0) | (p > 1)):
        raise ValueError('Expected probabilities in [0, 1]')
    agree_male = np.all(p >= THRESHOLD, axis=1)
    agree_female = np.all(1 - p >= THRESHOLD, axis=1)
    return np.where(eligible & agree_male, 'male', np.where(eligible & agree_female, 'female', 'unknown'))
