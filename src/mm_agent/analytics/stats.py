"""Small, dependency-free statistics for paired strategy comparisons.

Each strategy runs on the same seeds (common random numbers), so the
comparison is a *paired* difference. That removes the market-level variance shared by
both runs and makes the test much sharper than comparing two unpaired means.
"""

from __future__ import annotations

import math
import random


def mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else float("nan")


def stdev(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def paired_t(diffs: list[float]) -> float:
    """t-statistic of the mean paired difference (H0: mean = 0)."""
    n = len(diffs)
    s = stdev(diffs)
    if n < 2 or s == 0.0:
        return float("inf") if mean(diffs) > 0 else (float("-inf") if mean(diffs) < 0 else 0.0)
    return mean(diffs) / (s / math.sqrt(n))


def bootstrap_ci(xs: list[float], n_boot: int = 4000, alpha: float = 0.05, seed: int = 7) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean (seeded, so it is reproducible)."""
    if not xs:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(xs)
    means = sorted(sum(xs[rng.randrange(n)] for _ in range(n)) / n for _ in range(n_boot))
    lo = means[int(alpha / 2 * n_boot)]
    hi = means[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]
    return lo, hi


def compare(a: list[float], b: list[float], seed: int = 7) -> dict:
    """Paired comparison a - b."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    d = [x - y for x, y in zip(a, b)]
    lo, hi = bootstrap_ci(d, seed=seed)
    return {
        "n": len(d),
        "mean_diff": mean(d),
        "ci95": [lo, hi],
        "t_stat": paired_t(d),
        "win_rate": sum(1 for x in d if x > 0) / len(d) if d else float("nan"),
        "significant": lo > 0 or hi < 0,
    }
