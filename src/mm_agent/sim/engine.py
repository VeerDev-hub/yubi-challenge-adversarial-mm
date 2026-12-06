"""Deterministic discrete-event simulation loop.

One tick:
  1. The fundamental value evolves (and may jump).
  2. Actors run in a seeded random order. On jump ticks, latency-advantaged actors
     (snipers) go first.
  3. Each actor's actions hit the exchange immediately (a continuous double auction).
  4. The engine records per-strategy state and enforces invariants (I1, E1-E3, S2) at
     runtime. A violation raises :class:`InvariantViolation` and aborts the run.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from ..agent.base import Strategy
from ..core.types import Fill
from ..exchange.exchange import Exchange
from ..market.fundamental import FundamentalProcess
from ..market.participants import Context, Participant
from .scenarios import Scenario, stream


class InvariantViolation(AssertionError):
    pass


@dataclass(slots=True)
class StrategyTrace:
    name: str
    max_position: int
    equity: list[float] = field(default_factory=list)  # mark-to-mid, tick-lots
    position: list[int] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)
    messages: int = 0


@dataclass(slots=True)
class SimResult:
    scenario: str
    seed: int
    steps: int
    mid: list[float]
    value: list[float]
    traces: dict[str, StrategyTrace]
    final_cash: dict[str, int]
    final_position: dict[str, int]
    final_value: float
    n_messages: int
    n_trades: int
    wall_seconds: float
    invariant_checks: int
    params: dict


class Simulator:
    def __init__(
        self,
        scenario: Scenario,
        strategies: list[Strategy],
        *,
        full_check_every: int = 50,
        view_depth: int = 5,
    ) -> None:
        self.sc = scenario
        self.strategies = strategies
        self.ex = Exchange()
        self.fund = FundamentalProcess(scenario.fundamental, stream(scenario.seed, "fundamental"))
        self.order_rng = stream(scenario.seed, "order")
        self.full_check_every = full_check_every
        self.view_depth = view_depth
        names = [p.name for p in scenario.participants] + [s.name for s in strategies]
        if len(set(names)) != len(names):
            raise ValueError(f"duplicate actor names: {names}")
        self.traces = {s.name: StrategyTrace(s.name, _max_position(s)) for s in strategies}
        self.invariant_checks = 0

    def _check(self, tick: int, full: bool) -> None:
        ex = self.ex
        for name, tr in self.traces.items():
            q = ex.position[name]
            if abs(q) > tr.max_position:
                raise InvariantViolation(f"I1 breached: {name} |q|={abs(q)} > {tr.max_position} at tick {tick}")
        bb, ba = ex.book.best_bid(), ex.book.best_ask()
        if bb is not None and ba is not None and bb >= ba:
            raise InvariantViolation(f"E1 crossed book {bb}>={ba} at tick {tick}")
        if full:
            try:
                ex.check_invariants()
            except AssertionError as e:  # re-raise as our type
                raise InvariantViolation(f"tick {tick}: {e}") from e
        self.invariant_checks += 1

    def run(self) -> SimResult:
        t_start = time.perf_counter()
        ex, fund, sc = self.ex, self.fund, self.sc
        actors: list[Participant | Strategy] = list(sc.participants) + list(self.strategies)
        strat_names = {s.name for s in self.strategies}
        mids: list[float] = []
        values: list[float] = []
        last_mid = float(round(fund.value))

        for t in range(1, sc.steps + 1):
            ex.tick = t
            v = fund.step()
            order = actors[:]
            self.order_rng.shuffle(order)
            if fund.last_jump != 0.0:
                order.sort(key=lambda a: not getattr(a, "priority", False))  # stable: priority first
            for a in order:
                name = a.name
                if name in strat_names:
                    view = ex.view(name, self.view_depth)
                    acts = a.on_step(view)
                    for f in view.fills:
                        self.traces[name].fills.append(f)
                else:
                    ctx = Context(t, v, fund.last_jump, ex.book, tuple(o.order_id for o in ex.open_orders(name)))
                    acts = a.act(ctx)
                if acts:
                    ex.process(name, acts)
                if name not in strat_names:
                    ex.drain_fills(name)  # participants don't consume their fill stream

            mid = ex.mid()
            if mid is None or not math.isfinite(mid):
                mid = last_mid
            last_mid = mid
            mids.append(mid)
            values.append(v)
            for name, tr in self.traces.items():
                q = ex.position[name]
                tr.position.append(q)
                tr.equity.append(ex.cash[name] + q * mid)
            self._check(t, full=(t % self.full_check_every == 0))

        # flush fills that arrived after a strategy's last view of the run
        for name, tr in self.traces.items():
            tr.fills.extend(ex.drain_fills(name))
            tr.messages = ex.messages[name]
        self._check(sc.steps, full=True)
        return SimResult(
            scenario=sc.name,
            seed=sc.seed,
            steps=sc.steps,
            mid=mids,
            value=values,
            traces=self.traces,
            final_cash={n: ex.cash[n] for n in self.traces},
            final_position={n: ex.position[n] for n in self.traces},
            final_value=fund.value,
            n_messages=ex.n_messages,
            n_trades=len(ex.tape),
            wall_seconds=time.perf_counter() - t_start,
            invariant_checks=self.invariant_checks,
            params=sc.params,
        )


def _max_position(strategy: Strategy) -> int:
    """The strategy's own declared hard limit; the engine enforces it independently (I1)."""
    risk = getattr(strategy, "risk", None)
    return risk.cfg.max_position if risk is not None else 10**9
