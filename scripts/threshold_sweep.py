"""Threshold sweep: embed the labelled prompt pairs with the gateway's embedding model and pick a threshold.

Run from the project root with Ollama running: python -m scripts.threshold_sweep
"""

import argparse
import asyncio
import os
import time
from pathlib import Path

from dotenv import load_dotenv

from app.config import load_config
from app.providers.registry import build_providers
from evals.dataset import load_pairs
from evals.metrics import pick_threshold, score_pairs, sweep, threshold_range

load_dotenv()
os.environ["OLLAMA_BASE_URL"] = "http://localhost:11434"  # runs on the Mac, not in Docker

BUDGETS = [0.0, 0.02, 0.05, 0.10]  # max false-hit rates to pick a threshold for
RESULTS = Path("evals/results.md")


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="gemini-flash", help="model whose prices value a saved call")
    p.add_argument("--input-tokens", type=int, default=300, help="assumed prompt tokens per call")
    p.add_argument("--output-tokens", type=int, default=400, help="assumed reply tokens per call")
    p.add_argument("--start", type=float, default=0.70)
    p.add_argument("--stop", type=float, default=0.98)
    p.add_argument("--step", type=float, default=0.02)
    return p.parse_args()


# Embed every distinct prompt once, in one batch, with the gateway's embedding provider and model
async def embed_all(texts: list[str]) -> tuple[dict[str, list[float]], float]:
    cfg = load_config()
    emb = cfg.embeddings
    provider = build_providers(cfg)[emb.provider]
    try:
        await provider.embed(["warm-up"], emb.model)  # load the model so timing isn't a cold start
        start = time.perf_counter()
        res = await provider.embed(texts, emb.model)
        ms = (time.perf_counter() - start) * 1000
    finally:
        await provider.aclose()
    return dict(zip(texts, res.embeddings, strict=True)), ms


def main():
    args = parse_args()
    cfg = load_config()
    cost_per_call = cfg.models[args.model].cost(args.input_tokens, args.output_tokens)

    pairs = load_pairs()
    texts = sorted({t for p in pairs for t in (p.a, p.b)})
    vectors, embed_ms = asyncio.run(embed_all(texts))
    scored = score_pairs(pairs, vectors)
    stats = sweep(scored, threshold_range(args.start, args.stop, args.step), cost_per_call)
    per_million = 1_000_000 / len(scored)  # scale savings on this set to 1M requests

    lines = [
        f"# Semantic cache threshold sweep ({cfg.embeddings.model})",
        "",
        f"{len(pairs)} pairs: {sum(p.same for p in pairs)} paraphrases, "
        f"{sum(p.kind == 'hard_negative' for p in pairs)} hard negatives, "
        f"{sum(p.kind == 'unrelated' for p in pairs)} unrelated. "
        f"Embedded {len(texts)} prompts in {embed_ms:.0f} ms ({embed_ms / len(texts):.1f} ms each).",
        f"Savings priced as {args.model}, {args.input_tokens} in + {args.output_tokens} out tokens "
        f"= ${cost_per_call:.6f} per call, on this set's 50% repeat mix.",
        "",
        "| threshold | hit rate | false-hit rate | hard false hits | precision | $ saved / 1M requests |",
        "|---|---|---|---|---|---|",
    ]
    for s in stats:
        lines.append(
            f"| {s.threshold:.2f} | {s.hit_rate:.0%} | {s.false_hit_rate:.0%} | {s.hard_false_hits} "
            f"| {s.precision:.0%} | ${s.cost_saved * per_million:,.0f} |"
        )

    lines += ["", "## Best threshold per false-hit budget", ""]
    for budget in BUDGETS:
        best = pick_threshold(stats, budget)
        if best:
            lines.append(
                f"- ≤ {budget:.0%} false hits → **{best.threshold:.2f}**: {best.hit_rate:.0%} of paraphrases hit, "
                f"precision {best.precision:.0%}"
            )
        else:
            lines.append(f"- ≤ {budget:.0%} false hits → no threshold in range")

    by_score = sorted(zip(scored, pairs, strict=True), key=lambda sp: sp[0].similarity)
    neg = [sp for sp in reversed(by_score) if not sp[1].same][:5]
    pos = [sp for sp in by_score if sp[1].same][:5]
    lines += ["", "## Closest calls", "", "Different questions that scored highest (would be wrong answers):", ""]
    lines += [f"- {s.similarity:.3f}  {p.a} / {p.b}" for s, p in neg]
    lines += ["", "Paraphrases that scored lowest (missed savings):", ""]
    lines += [f"- {s.similarity:.3f}  {p.a} / {p.b}" for s, p in pos]

    report = "\n".join(lines) + "\n"
    RESULTS.write_text(report)
    print(report)
    print(f"Written to {RESULTS}")


if __name__ == "__main__":
    main()