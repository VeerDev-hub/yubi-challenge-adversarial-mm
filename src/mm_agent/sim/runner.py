"""Batch runner: scenario × seed × strategy sweeps, parallelised across processes.

Isolated runs (one market maker per market) give a clean paired comparison under
common random numbers. The ``head_to_head`` task instead puts every strategy into a
single book, so they compete for the same flow.
"""

from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

from ..agent.baselines import STRATEGY_KINDS, make_strategy
from ..agent.config import MMConfig
from ..agent.market_maker import AdaptiveMarketMaker
from ..analytics.metrics import downsample, summarize
from .engine import InvariantViolation, Simulator
from .scenarios import HEAD_TO_HEAD_BASE, build


@dataclass(frozen=True)
class Task:
    scenario: str  # scenario name, or "head_to_head"
    seed: int
    steps: int
    kind: str  # strategy kind, or "all" for head_to_head
    keep_series: bool = False
    mm_overrides: tuple = ()  # (("gamma", 0.05), ...) for development tuning only


def _make(kind: str, overrides: tuple, record: bool = True):
    if kind == "adaptive" and overrides:
        return AdaptiveMarketMaker("adaptive", MMConfig().with_(**dict(overrides)), record=record)
    return make_strategy(kind, record=record)


def run_task(task: Task) -> list[dict]:
    if task.scenario == "head_to_head":
        sc = build(HEAD_TO_HEAD_BASE, task.seed, task.steps)
        sc.name = "head_to_head"
        strategies = [_make(k, task.mm_overrides) for k in STRATEGY_KINDS]
    else:
        sc = build(task.scenario, task.seed, task.steps)
        strategies = [_make(task.kind, task.mm_overrides)]
    try:
        res = Simulator(sc, strategies).run()
    except InvariantViolation as e:  # reported, and the evaluation exits non-zero
        return [{"scenario": sc.name, "seed": task.seed, "strategy": s.name, "violation": str(e)} for s in strategies]
    out = []
    for s in strategies:
        row = summarize(res, s.name, s)
        if task.keep_series:
            tel = getattr(s, "telemetry", None)
            row["series"] = {
                "mid": downsample(res.mid),
                "value": downsample(res.value),
                "equity": downsample(res.traces[s.name].equity),
                "position": downsample([float(x) for x in res.traces[s.name].position]),
                "tau": downsample(tel.tau) if tel else [],
            }
        out.append(row)
    return out


def available_cpus() -> int:
    """CPUs this process may really use: honours CPU affinity and the cgroup v2/v1 quota,
    which ``docker run --cpus`` sets. ``os.cpu_count()`` reports the host's cores."""
    n = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    try:
        with open("/sys/fs/cgroup/cpu.max") as f:  # cgroup v2: "<quota> <period>" or "max <period>"
            quota, period = f.read().split()
            if quota != "max":
                n = min(n, max(1, int(int(quota) / int(period))))
    except (OSError, ValueError):
        try:  # cgroup v1
            with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us") as fq, open("/sys/fs/cgroup/cpu/cpu.cfs_period_us") as fp:
                quota, period = int(fq.read()), int(fp.read())
                if quota > 0:
                    n = min(n, max(1, quota // period))
        except (OSError, ValueError):
            pass
    return max(1, n)


def default_workers() -> int:
    n = available_cpus()
    return max(1, min(8, n - 1 if n > 2 else n))


def run_tasks(tasks: list[Task], workers: int | None = None) -> list[dict]:
    workers = workers or default_workers()
    rows: list[dict] = []
    if workers <= 1:
        for t in tasks:
            rows.extend(run_task(t))
        return rows
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for chunk in pool.map(run_task, tasks, chunksize=1):
            rows.extend(chunk)
    return rows


def sweep(scenarios: list[str], seeds: list[int], steps: int, kinds=STRATEGY_KINDS,
          head_to_head: bool = True, mm_overrides: tuple = ()) -> list[Task]:
    tasks = [Task(sc, sd, steps, k, mm_overrides=mm_overrides) for sc in scenarios for sd in seeds for k in kinds]
    if head_to_head:
        tasks += [Task("head_to_head", sd, steps, "all", mm_overrides=mm_overrides) for sd in seeds]
    return tasks
