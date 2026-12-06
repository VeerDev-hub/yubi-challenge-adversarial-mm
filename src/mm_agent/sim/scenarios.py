"""Randomised scenario generators.

Each scenario is a *distribution* over markets rather than a fixed market: every
parameter is drawn from a range using an RNG seeded by ``(scenario, seed)``. The
agent is therefore never evaluated on a market it was tuned on, which is the
anti-overfitting mandate (G4). Out-of-sample evaluation uses seeds >= 10_000. The
defaults in :mod:`mm_agent.agent.config` were chosen on seeds 0-99.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from ..market.fundamental import FundamentalConfig
from ..market.participants import (
    InformedTrader,
    LiquidityProvider,
    MomentumTrader,
    NoiseTrader,
    Participant,
    Sniper,
    Spoofer,
    Whale,
)


def stream(seed: int, label: str) -> random.Random:
    """Independent, reproducible RNG stream per component (string seeds hash via SHA-512)."""
    return random.Random(f"{seed}:{label}")


@dataclass
class Scenario:
    name: str
    seed: int
    steps: int
    fundamental: FundamentalConfig
    participants: list[Participant]
    description: str = ""
    params: dict = field(default_factory=dict)


# ----------------------------------------------------------------------------- building blocks


def _fund(p: random.Random, **over) -> FundamentalConfig:
    cfg = FundamentalConfig(
        v0=float(p.randint(8_000, 12_000)),
        sigma_calm=p.uniform(0.3, 0.8),
        sigma_volatile=p.uniform(1.5, 3.0),
        p_calm_to_vol=p.uniform(0.001, 0.004),
        p_vol_to_calm=p.uniform(0.005, 0.02),
        jump_rate=p.uniform(0.0005, 0.002),
        jump_sigma=p.uniform(10.0, 30.0),
    )
    for k, v in over.items():
        setattr(cfg, k, v)
    return cfg


def _lps(seed: int, p: random.Random, n: int = 2) -> list[Participant]:
    return [
        LiquidityProvider(
            f"lp{i}", stream(seed, f"lp{i}"),
            half_spread=p.uniform(2.5, 6.0), levels=p.randint(3, 5), gap=p.randint(1, 2),
            size_mean=p.uniform(3.0, 8.0), lag=p.randint(1, 5), noise=p.uniform(0.3, 1.5),
            refresh_prob=p.uniform(0.2, 0.5),
        )
        for i in range(n)
    ]


def _noise(seed: int, p: random.Random, scale: float = 1.0) -> list[Participant]:
    return [NoiseTrader("noise", stream(seed, "noise"), rate=p.uniform(0.4, 1.0) * scale, size_mean=p.uniform(1.5, 4.0))]


def _informed(seed: int, p: random.Random, lo: float, hi: float) -> list[Participant]:
    return [InformedTrader("informed", stream(seed, "informed"), intensity=p.uniform(lo, hi),
                           threshold=p.uniform(0.5, 2.0), size_mean=p.uniform(2.0, 6.0))]


def _sniper(seed: int, p: random.Random) -> list[Participant]:
    return [Sniper("sniper", stream(seed, "sniper"), jump_threshold=p.uniform(4.0, 8.0),
                   margin=p.uniform(0.5, 2.0), max_qty=p.randint(30, 80))]


def _spoofer(seed: int, p: random.Random) -> list[Participant]:
    return [Spoofer("spoofer", stream(seed, "spoofer"), spoof_size=p.randint(80, 250),
                    trade_size=p.randint(3, 8), period=p.randint(2, 8))]


def _momentum(seed: int, p: random.Random) -> list[Participant]:
    return [MomentumTrader("momentum", stream(seed, "momentum"), halflife=p.uniform(5, 20),
                           threshold=p.uniform(0.05, 0.25), prob=p.uniform(0.2, 0.5), size_mean=p.uniform(2, 5))]


def _whale(seed: int, p: random.Random) -> list[Participant]:
    return [Whale("whale", stream(seed, "whale"), prob=p.uniform(0.01, 0.03), size=p.randint(30, 80), slip=p.randint(10, 30))]


# ----------------------------------------------------------------------------- scenarios


def calm(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:calm")
    f = _fund(p, jump_rate=0.0, p_calm_to_vol=0.0)
    parts = _lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.02, 0.08)
    return Scenario("calm", seed, steps, f, parts, "Low vol, mostly uninformed flow")


def volatile(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:volatile")
    f = _fund(p, p_calm_to_vol=p.uniform(0.01, 0.03), p_vol_to_calm=p.uniform(0.01, 0.03))
    parts = _lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.05, 0.15)
    return Scenario("volatile", seed, steps, f, parts, "Frequent switches into a high-vol regime")


def toxic(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:toxic")
    f = _fund(p)
    parts = _lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.3, 0.6)
    return Scenario("toxic", seed, steps, f, parts, "Heavy informed (toxic) order flow")


def flash_crash(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:flash_crash")
    t0 = p.randint(steps // 4, steps // 2)
    size = p.uniform(80.0, 160.0) * (1 if p.random() < 0.5 else -1)
    shocks = {t0: -size, t0 + p.randint(30, 120): size * p.uniform(0.3, 0.8)}
    f = _fund(p, shocks=shocks, jump_rate=p.uniform(0.002, 0.005))
    parts = _lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.05, 0.2) + _sniper(seed, p)
    return Scenario("flash_crash", seed, steps, f, parts, "Scheduled crash + partial rebound, latency snipers",
                    {"crash_tick": t0, "crash_size": -size})


def spoofing(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:spoofing")
    f = _fund(p)
    parts = _lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.03, 0.1) + _spoofer(seed, p)
    return Scenario("spoofing", seed, steps, f, parts, "Layering/spoofing attacks on the visible book")


def trending(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:trending")
    drift = p.uniform(0.05, 0.15) * (1 if p.random() < 0.5 else -1)
    f = _fund(p, drift=drift)
    parts = _lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.05, 0.15) + _momentum(seed, p)
    return Scenario("trending", seed, steps, f, parts, "Persistent drift + momentum chasers", {"drift": drift})


def whale(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:whale")
    f = _fund(p)
    parts = _lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.05, 0.15) + _whale(seed, p)
    return Scenario("whale", seed, steps, f, parts, "Large multi-level sweeps")


def mixed_adversarial(seed: int, steps: int) -> Scenario:
    p = stream(seed, "params:mixed")
    f = _fund(p, p_calm_to_vol=p.uniform(0.004, 0.01))
    parts = (_lps(seed, p) + _noise(seed, p) + _informed(seed, p, 0.15, 0.35) + _sniper(seed, p)
             + _spoofer(seed, p) + _momentum(seed, p) + _whale(seed, p))
    return Scenario("mixed_adversarial", seed, steps, f, parts, "Every adversary at once")


def stress(seed: int, steps: int) -> Scenario:
    """Throughput workload: 5x the order-flow rate, 4 liquidity providers."""
    p = stream(seed, "params:stress")
    f = _fund(p)
    parts = (_lps(seed, p, n=4) + _noise(seed, p, scale=5.0) + _informed(seed, p, 0.3, 0.6)
             + _spoofer(seed, p) + _whale(seed, p) + _sniper(seed, p))
    return Scenario("stress", seed, steps, f, parts, "5x flow rate for throughput/latency measurement")


SCENARIOS: dict[str, Callable[[int, int], Scenario]] = {
    "calm": calm,
    "volatile": volatile,
    "toxic": toxic,
    "flash_crash": flash_crash,
    "spoofing": spoofing,
    "trending": trending,
    "whale": whale,
    "mixed_adversarial": mixed_adversarial,
}
EXTRA_SCENARIOS: dict[str, Callable[[int, int], Scenario]] = {"stress": stress}
# head_to_head reuses mixed_adversarial but puts all strategies in a single book
HEAD_TO_HEAD_BASE = "mixed_adversarial"


def build(name: str, seed: int, steps: int) -> Scenario:
    fn = SCENARIOS.get(name) or EXTRA_SCENARIOS.get(name)
    if fn is None:
        raise ValueError(f"unknown scenario {name!r}; choose from {sorted({**SCENARIOS, **EXTRA_SCENARIOS})}")
    return fn(seed, steps)
