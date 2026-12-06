"""Command-line interface.

    python -m mm_agent evaluate [--seeds 8 --steps 3000 --out reports]
    python -m mm_agent run --scenario toxic --seed 10000 --strategy adaptive
    python -m mm_agent bench
    python -m mm_agent serve            # JSON-lines live adapter (stdin -> stdout)
"""

from __future__ import annotations

import argparse
import json
import sys

from .agent.baselines import STRATEGY_KINDS
from .sim.scenarios import EXTRA_SCENARIOS, SCENARIOS


def _print_table(summary: dict) -> None:
    sc = summary["scenarios"]
    head = f"{'scenario':<18} " + " ".join(f"{k + ' PnL':>14}" for k in STRATEGY_KINDS) + f" {'adaptive Sharpe':>16} {'Δ vs naive [95% CI]':>28}"
    print(head)
    print("-" * len(head))
    for name, d in sc.items():
        c = summary["comparisons"][name]["vs_naive"]["pnl"]
        ci = f"{c['mean_diff']:,.0f} [{c['ci95'][0]:,.0f}, {c['ci95'][1]:,.0f}]"
        print(f"{name:<18} " + " ".join(f"{d[k]['pnl_mean']:>14,.0f}" for k in STRATEGY_KINDS)
              + f" {d['adaptive']['sharpe_mean']:>16.2f} {ci:>28}")


def cmd_evaluate(a) -> int:
    from .analytics.report import write_all
    from .evaluate import evaluate

    summary = evaluate(seeds=a.seeds, steps=a.steps, workers=a.workers, stress_steps=a.stress_steps,
                       seed_base=a.seed_base)
    paths = write_all(summary, a.out)
    print()
    _print_table(summary)
    inv, perf = summary["invariants"], summary["performance"]
    print(f"\ninvariants: {inv['violations']} violations over {inv['checks']:,} checks in {inv['runs']} runs; "
          f"peak |q| {inv['max_abs_position']}/{inv['position_limit']}; reconcile mismatches {inv['reconcile_mismatches']}")
    print(f"latency: p50 {perf['latency_us_p50']:.1f}µs  p99(worst run) {perf['latency_us_p99']:.1f}µs  |  "
          f"book {perf['book_ops_per_sec']:,.0f} ops/s  |  stress sim {perf['stress']['messages_per_sec']:,.0f} msgs/s")
    print(f"total wall time {summary['environment']['wall_seconds']:.1f}s")
    print("reports: " + ", ".join(str(p) for p in paths.values()))
    return 1 if inv["violations"] else 0


def cmd_run(a) -> int:
    from .sim.runner import Task, run_task

    rows = run_task(Task(a.scenario, a.seed, a.steps, a.strategy))
    for r in rows:
        print(json.dumps({k: v for k, v in r.items() if k != "series"}, indent=2, default=str))
    return 1 if any("violation" in r for r in rows) else 0


def cmd_bench(a) -> int:
    from .evaluate import book_microbench, stress_bench

    print(f"order book: {book_microbench():,.0f} ops/s")
    s = stress_bench(a.steps)
    print(json.dumps(s, indent=2))
    return 0


def cmd_serve(a) -> int:
    from .live.adapter import serve

    serve()
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="mm_agent", description="Adversarial market-making agent")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("evaluate", help="out-of-sample sweep + benchmarks + reports")
    e.add_argument("--seeds", type=int, default=8)
    e.add_argument("--steps", type=int, default=3000)
    e.add_argument("--seed-base", type=int, default=10_000)
    e.add_argument("--workers", type=int, default=None)
    e.add_argument("--stress-steps", type=int, default=3000)
    e.add_argument("--out", default="reports")
    e.set_defaults(fn=cmd_evaluate)
    r = sub.add_parser("run", help="single simulation, JSON summary")
    r.add_argument("--scenario", default="mixed_adversarial", choices=sorted({**SCENARIOS, **EXTRA_SCENARIOS}) + ["head_to_head"])
    r.add_argument("--seed", type=int, default=10_000)
    r.add_argument("--steps", type=int, default=3000)
    r.add_argument("--strategy", default="adaptive", choices=list(STRATEGY_KINDS))
    r.set_defaults(fn=cmd_run)
    b = sub.add_parser("bench", help="throughput / latency benchmarks")
    b.add_argument("--steps", type=int, default=3000)
    b.set_defaults(fn=cmd_bench)
    s = sub.add_parser("serve", help="JSON-lines live adapter on stdin/stdout")
    s.set_defaults(fn=cmd_serve)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
