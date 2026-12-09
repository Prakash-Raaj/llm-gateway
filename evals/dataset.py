"""Labelled prompt pairs for tuning the semantic cache threshold."""
import json
from dataclasses import dataclass
from pathlib import Path

PAIRS_PATH = Path(__file__).parent / "semantic_pairs.jsonl"
KINDS = {"paraphrase", "hard_negative", "unrelated"}

# Two prompts and whether one may be answered with the other's cached answer
@dataclass(frozen=True)
class Pair:
    a: str
    b: str
    kind: str

    @property
    def same(self)-> bool:
        return self.kind == "paraphrase"

def load_pairs(path: Path=PAIRS_PATH)-> list[Pair]:
    pairs = []
    for n, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("kind") not in KINDS or not row.get("a") or not row.get("b"):
            raise ValueError(f"{path.name} line {n}: need a, b and kind in {sorted(KINDS)}")
        pairs.append(Pair(row["a"].strip(), row["b"].strip(), row["kind"]))
    return pairs