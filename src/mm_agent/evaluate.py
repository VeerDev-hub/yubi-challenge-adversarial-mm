"""End-to-end evaluation: out-of-sample sweep → statistics → benchmarks → reports."""

from __future__ import annotations

import platform
import random
import statistics
import sys
import time
from collections import defaultdict

from .agent.baselines import STRATEGY_KINDS
from .analytics.stats import bootstrap_ci, compare, mean
from .core.types import NewOrder, Side, TimeInForce
from .exchange.exchange import Exchange
from .sim.runner import Task, default_workers, run_task, run_tasks, sweep
from .sim.scenarios import SCENARIOS

EVAL_SEED_BASE = 10_000  # disjoint from development seeds 0-99 used for tuning
SHOWCASE_SCENARIO = "flash_crash"

_METRICS = ("pnl", "sharpe", "max_drawdown", "volume", "fills", "spread_capture", "adverse_selection",
            "inventory_pnl", "edge_per_lot", "mean_abs_position")


def book_microbench(n_ops: int = 200_000, seed: int = 1) -> float:
    """Random submit / IOC / cancel mix against one book; returns operations per second."""
    rng = random.Random(seed)
    ex = Exchange()
    owners = [f"o{i}" for i in range(8)]
    live: list[tuple[str, int]] = []
    t0 = time.perf_counter()
    for _ in range(n_ops):
        u = rng.random()
        if u < 0.55 or not live:
            side = Side.BUY if rng.random() < 0.5 else Side.SELL
            px = 10_000 + rng.randint(-15, 15)
            o = rng.choice(owners)
            ack = ex.submit(o, NewOrder(side, px, rng.randint(1, 10), post_only=True))
            if ack.accepted:
                live.append((o, ack.order_id))
        elif u < 0.75:
            side = Side.BUY if rng.random() < 0.5 else Side.SELL
            ex.submit(rng.choice(owners), NewOrder(side, 10_000 + (20 if side is Side.BUY else -20),
                                                   rng.randint(1, 15), TimeInForce.IOC))
        else:
            o, oid = live.pop(rng.randrange(len(live)))
            ex.cancel(o, oid)
        if len(live) > 4000:
            live = live[-2000:]
    dt = time.perf_counter() - t0
    ex.check_invariants()
    return n_ops / dt


def stress_bench(steps: int, seed: int = EVAL_SEED_BASE) -> dict:
    row = run_task(Task("stress", seed, steps, "adaptive"))[0]
    if "violation" in row:
        raise AssertionError(row["violation"])
    return {
        "steps": steps,
        "messages": row["engine_messages"],
        "wall_seconds": row["wall_seconds"],
        "messages_per_sec": row["engine_messages"] / row["wall_seconds"],
        "latency_us_p50": row["latency_us_p50"],
        "latency_us_p99": row["latency_us_p99"],
        "latency_us_p999": row["latency_us_p999"],
        "pnl": row["pnl"],
        "max_abs_position": row["max_abs_position"],
    }


def aggregate(rows: list[dict], seeds: list[int]) -> dict:
    by: dict[tuple[str, str], dict[int, dict]] = defaultdict(dict)
    for r in rows:
        by[(r["scenario"], r["strategy"])][r["seed"]] = r
    scen_names = list(dict.fromkeys(r["scenario"] for r in rows))
    scenarios: dict = {}
    comparisons: dict = {}
    for sc in scen_names:
        scenarios[sc] = {}
        for k in STRATEGY_KINDS:
            rs = [by[(sc, k)][s] for s in seeds if s in by[(sc, k)]]
            d = {f"{m}_mean": mean([r[m] for r in rs]) for m in _METRICS}
            d["pnl_ci95"] = list(bootstrap_ci([r["pnl"] for r in rs]))
            d["pnl_std"] = statistics.stdev([r["pnl"] for r in rs]) if len(rs) > 1 else 0.0
            d["n"] = len(rs)
            scenarios[sc][k] = d

        def paired(metric: str, other: str) -> dict:
            common = [s for s in seeds if s in by[(sc, "adaptive")] and s in by[(sc, other)]]
            return compare([by[(sc, "adaptive")][s][metric] for s in common],
                           [by[(sc, other)][s][metric] for s in common])

        comparisons[sc] = {
            "vs_naive": {m: paired(m, "naive") for m in ("pnl", "sharpe", "max_drawdown")},
            "vs_as_plain": {m: paired(m, "as_plain") for m in ("pnl", "sharpe", "max_drawdown")},
        }
    return {"scenarios": scenarios, "comparisons": comparisons}


def evaluate(seeds: int = 8, steps: int = 3000, workers: int | None = None, stress_steps: int = 3000,
             seed_base: int = EVAL_SEED_BASE, scenarios: list[str] | None = None, log=print) -> dict:
    t0 = time.perf_counter()
    workers = workers or default_workers()
    seed_list = list(range(seed_base, seed_base + seeds))
    names = scenarios or list(SCENARIOS)
    tasks = sweep(names, seed_list, steps)
    # keep downsampled time series for one showcase run of each strategy
    tasks = [Task(t.scenario, t.seed, t.steps, t.kind, keep_series=(t.scenario == SHOWCASE_SCENARIO and t.seed == seed_list[0]))
             for t in tasks]
    log(f"[evaluate] {len(tasks)} simulations ({len(names)} scenarios + head-to-head × {seeds} seeds × "
        f"{len(STRATEGY_KINDS)} strategies), {steps} ticks each, {workers} workers")
    rows = run_tasks(tasks, workers)
    violations = [r for r in rows if "violation" in r]
    ok_rows = [r for r in rows if "violation" not in r]
    log(f"[evaluate] simulations done in {time.perf_counter() - t0:.1f}s; invariant violations: {len(violations)}")

    summary = aggregate(ok_rows, seed_list)
    show = {"scenario": SHOWCASE_SCENARIO, "seed": seed_list[0]}
    for r in ok_rows:
        if "series" in r:
            show[r["strategy"]] = r.pop("series")

    log("[evaluate] benchmarks: order-book microbenchmark + stress workload")
    book_ops = book_microbench()
    stress = stress_bench(stress_steps, seed_list[0])
    adaptive_rows = [r for r in ok_rows if r["strategy"] == "adaptive"]
    summary["performance"] = {
        "latency_us_p50": statistics.median(r["latency_us_p50"] for r in adaptive_rows),
        "latency_us_p99": max(r["latency_us_p99"] for r in adaptive_rows),  # worst run
        "latency_us_p999": max(r["latency_us_p999"] for r in adaptive_rows),
        "book_ops_per_sec": book_ops,
        "stress": stress,
    }
    summary["invariants"] = {
        "runs": len({(r["scenario"], r["seed"], r.get("strategy")) for r in rows}),
        "checks": sum(r.get("invariant_checks", 0) for r in ok_rows),
        "violations": len(violations),
        "violation_messages": [v["violation"] for v in violations][:20],
        "max_abs_position": max([r["max_abs_position"] for r in ok_rows] + [stress["max_abs_position"]]),
        "position_limit": max(r["position_limit"] for r in ok_rows),
        "reconcile_mismatches": sum(r.get("reconcile_mismatches", 0) for r in ok_rows),
        "kill_switch_triggers": sum(1 for r in ok_rows if r.get("kill_switch_tick") is not None),
    }
    summary["showcase"] = show
    summary["environment"] = {
        "seeds": seed_list,
        "steps": steps,
        "workers": workers,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "wall_seconds": time.perf_counter() - t0,
    }
    summary["runs"] = ok_rows
    return summary
