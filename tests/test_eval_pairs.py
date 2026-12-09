import json

import pytest

from evals.dataset import load_pairs

PAIRS = load_pairs()


def test_enough_pairs_and_balanced():
    same = sum(p.same for p in PAIRS)
    assert len(PAIRS) >= 100
    assert same == len(PAIRS) - same


def test_most_negatives_are_hard():
    hard = sum(p.kind == "hard_negative" for p in PAIRS)
    unrelated = sum(p.kind == "unrelated" for p in PAIRS)
    assert hard >= 3 * unrelated


def test_no_duplicate_or_self_pairs():
    keys = [frozenset((p.a.lower(), p.b.lower())) for p in PAIRS]
    assert len(keys) == len(set(keys))
    assert all(p.a.lower() != p.b.lower() for p in PAIRS)


def test_bad_line_is_rejected_with_line_number(tmp_path):
    f = tmp_path / "pairs.jsonl"
    f.write_text(json.dumps({"a": "x", "b": "y", "kind": "paraphrase"}) + "\n" + json.dumps({"a": "x", "b": "z"}))
    with pytest.raises(ValueError, match="line 2"):
        load_pairs(f)