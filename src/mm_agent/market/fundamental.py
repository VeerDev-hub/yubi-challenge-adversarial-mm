"""Hidden fundamental value: arithmetic jump-diffusion with Markov volatility regimes.

``V(t+1) = V(t) + drift + sigma_r * N(0,1) + J``, where ``r`` follows a 2-state Markov
chain (calm / volatile) and ``J`` is compound Poisson with normal sizes. Scheduled
shocks can be injected for flash-crash scenarios. All values are in ticks (floats).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field


@dataclass(slots=True)
class FundamentalConfig:
    v0: float = 10_000.0
    sigma_calm: float = 0.6
    sigma_volatile: float = 2.0
    p_calm_to_vol: float = 0.002
    p_vol_to_calm: float = 0.01
    jump_rate: float = 0.002
    jump_sigma: float = 25.0
    drift: float = 0.0
    shocks: dict[int, float] = field(default_factory=dict)  # tick -> deterministic jump
    floor: float = 50.0  # V never goes below this (keeps prices positive)


class FundamentalProcess:
    __slots__ = ("cfg", "rng", "value", "volatile", "last_jump", "tick")

    def __init__(self, cfg: FundamentalConfig, rng: random.Random) -> None:
        self.cfg = cfg
        self.rng = rng
        self.value = cfg.v0
        self.volatile = False
        self.last_jump = 0.0
        self.tick = 0

    @property
    def sigma(self) -> float:
        return self.cfg.sigma_volatile if self.volatile else self.cfg.sigma_calm

    def step(self) -> float:
        c, rng = self.cfg, self.rng
        self.tick += 1
        if self.volatile:
            if rng.random() < c.p_vol_to_calm:
                self.volatile = False
        elif rng.random() < c.p_calm_to_vol:
            self.volatile = True
        jump = 0.0
        if rng.random() < c.jump_rate:
            jump += rng.gauss(0.0, c.jump_sigma)
        jump += c.shocks.get(self.tick, 0.0)
        self.last_jump = jump
        nv = self.value + c.drift + self.sigma * rng.gauss(0.0, 1.0) + jump
        if not math.isfinite(nv):  # pragma: no cover - defensive
            nv = self.value
        self.value = max(c.floor, nv)
        return self.value
