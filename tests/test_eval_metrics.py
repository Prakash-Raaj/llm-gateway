from itertools import pairwise

import pytest

from evals.dataset import Pair
from evals.metrics import Scored, cosine, pick_threshold, score_pairs, sweep, threshold_range

# 4 paraphrases, 4 different questions (3 hard, 1 unrelated)
DATA = [
    Scored(0.95, True, "paraphrase"),
    Scored(0.90, True, "paraphrase"),
    Scored(0.85, True, "paraphrase"),
    Scored(0.75, True, "paraphrase"),
    Scored(0.92, False, "hard_negative"),
    Scored(0.80, False, "hard_negative"),
    Scored(0.70, False, "hard_negative"),
    Scored(0.30, False, "unrelated"),
]


def at(t, cost=0.0):
    return sweep(DATA, [t], cost)[0]


def test_counts_at_one_threshold():
    s = at(0.85)
    assert (s.hits, s.false_hits, s.hard_false_hits) == (3, 1, 1)
    assert s.hit_rate == 0.75
    assert s.false_hit_rate == 0.25
    assert s.precision == 0.75


def test_threshold_is_inclusive():
    assert at(0.90).hits == 2


def test_higher_threshold_never_adds_hits():
    stats = sweep(DATA, threshold_range(0.0, 1.0, 0.05))
    for lo, hi in pairwise(stats):
        assert hi.hits <= lo.hits and hi.false_hits <= lo.false_hits


def test_extremes():
    assert (at(0.0).hit_rate, at(0.0).false_hit_rate) == (1.0, 1.0)
    s = at(0.99)
    assert (s.hits, s.false_hits, s.precision) == (0, 0, 1.0)


def test_cost_saved_counts_every_hit():
    assert at(0.85, cost=0.002).cost_saved == pytest.approx(4 * 0.002)


def test_pick_lowest_threshold_within_budget():
    stats = sweep(DATA, threshold_range(0.70, 0.95, 0.05))
    assert pick_threshold(stats, 0.25).threshold == 0.85
    assert pick_threshold(stats, 0.0).threshold == 0.95


def test_pick_returns_none_when_nothing_fits():
    stats = sweep(DATA, [0.5, 0.7])
    assert pick_threshold(stats, 0.0) is None


def test_threshold_range_has_clean_values():
    assert threshold_range(0.80, 0.90, 0.02) == [0.80, 0.82, 0.84, 0.86, 0.88, 0.90]

def test_cosine_basics():
    assert cosine([1, 0], [1, 0]) == pytest.approx(1.0)
    assert cosine([1, 0], [0, 1]) == pytest.approx(0.0)
    assert cosine([1, 0], [-1, 0]) == pytest.approx(-1.0)
    assert cosine([1, 2], [10, 20]) == pytest.approx(1.0)  # length doesn't matter, only direction


def test_cosine_rejects_different_sizes():
    with pytest.raises(ValueError):
        cosine([1, 0], [1, 0, 0])


def test_score_pairs_keeps_labels():
    vectors = {"a": [1, 0], "b": [1, 0], "c": [0, 1]}
    scored = score_pairs([Pair("a", "b", "paraphrase"), Pair("a", "c", "hard_negative")], vectors)
    assert [round(s.similarity, 6) for s in scored] == [1.0, 0.0]
    assert [(s.same, s.kind) for s in scored] == [(True, "paraphrase"), (False, "hard_negative")]