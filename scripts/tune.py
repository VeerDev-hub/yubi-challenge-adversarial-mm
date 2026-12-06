"""Grid search for the adaptive agent's overlay parameters on DEVELOPMENT seeds only.

This script documents how the defaults in ``src/mm_agent/agent/config.py`` were
chosen. It deliberately uses seeds ``0..N-1``. The evaluation report
(``python -m mm_agent evaluate``) uses seeds starting at 10_000, which the search never sees.

Objective: mean over scenarios of ``PnL − λ·MaxDrawdown`` (λ = 2). That is a risk-adjusted
score, so the search cannot "win" by taking inventory risk.

    python scripts/tune.py --seeds 6 --steps 2500
"""

from __future__ import annotations

import argparse
import itertools
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mm_agent.sim.runner import run_tasks, sweep  # noqa: E402
from mm_agent.sim.scenarios import SCENARIOS  # noqa: E402

GRID = {
    "tox_spread_mult": [0.5, 1.0, 1.5],
    "tox_size_cut": [0.0, 0.3, 0.6],
    "alpha_beta": [1.5, 3.0],
    "markout_spread_weight": [0.4, 0.8],
}
LAMBDA_DD = 2.0


def score(rows: list[dict]) -> tuple[float, float, float]:
    by = defaultdict(list)
    for r in rows:
        by[r["scenario"]].append(r)
    per = []
    pnl = []
    for rs in by.values():
        m_pnl = sum(r["pnl"] for r in rs) / len(rs)
        m_dd = sum(r["max_drawdown"] for r in rs) / len(rs)
        per.append(m_pnl - LAMBDA_DD * m_dd)
        pnl.append(m_pnl)
    return sum(per) / len(per), sum(pnl) / len(pnl), min(per)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=6)
    ap.add_argument("--steps", type=int, default=2500)
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args()
    keys = list(GRID)
    results = []
    for combo in itertools.product(*(GRID[k] for k in keys)):
        ov = tuple(zip(keys, combo))
        tasks = sweep(list(SCENARIOS), list(range(a.seeds)), a.steps, kinds=("adaptive",),
                      head_to_head=False, mm_overrides=ov)
        s, p, worst = score(run_tasks(tasks, a.workers))
        results.append((s, p, worst, dict(ov)))
        print(f"score={s:9.0f} pnl={p:8.0f} worst={worst:8.0f} {dict(ov)}", flush=True)
    results.sort(key=lambda r: -r[0])
    print("\nTOP 5")
    for s, p, w, ov in results[:5]:
        print(f"score={s:9.0f} pnl={p:8.0f} worst={w:8.0f} {ov}")


if __name__ == "__main__":
    main()
