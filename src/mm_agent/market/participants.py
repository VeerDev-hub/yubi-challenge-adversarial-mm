"""Order-flow archetypes that make up the adversarial environment.

Unlike the market maker, these participants may read the hidden fundamental value
(that is what makes them informed or toxic). They read it through :class:`Context`
and return the same :class:`~mm_agent.core.types.Action` objects that any strategy uses.
Every parameter is drawn per seed by :mod:`mm_agent.sim.scenarios`. Nothing is tuned
to the agent.
"""

from __future__ import annotations

import math
import random
from collections import deque
from dataclasses import dataclass

from ..core.types import Action, CancelAll, CancelOrder, NewOrder, Side, TimeInForce
from ..exchange.order_book import LimitOrderBook


@dataclass(slots=True)
class Context:
    tick: int
    value: float  # hidden fundamental
    last_jump: float
    book: LimitOrderBook  # read-only by convention
    open_ids: tuple[int, ...]  # this participant's resting orders


class Participant:
    name: str = "participant"
    priority: bool = False  # acts before everyone else on jump ticks

    def __init__(self, name: str, rng: random.Random) -> None:
        self.name = name
        self.rng = rng

    def act(self, ctx: Context) -> list[Action]:  # pragma: no cover - interface
        raise NotImplementedError


def _geom(rng: random.Random, mean: float, cap: int) -> int:
    """Geometric lot size >= 1 with the given mean, capped."""
    if mean <= 1.0:
        return 1
    p = 1.0 / mean
    u = rng.random()
    k = 1 + int(math.log(1.0 - u) / math.log(1.0 - p))
    return max(1, min(cap, k))


def _market(side: Side, book: LimitOrderBook, qty: int, slip: int) -> list[Action]:
    """Marketable IOC with price protection ``slip`` ticks through the touch."""
    ref = book.best(side.opposite)
    if ref is None:
        return []
    px = ref + slip if side is Side.BUY else max(1, ref - slip)
    return [NewOrder(side, px, qty, TimeInForce.IOC)]


class LiquidityProvider(Participant):
    """Passive ladder around a lagged, noisy estimate of V. Gets adversely selected too."""

    def __init__(self, name, rng, *, half_spread: float, levels: int, gap: int, size_mean: float,
                 lag: int, noise: float, refresh_prob: float) -> None:
        super().__init__(name, rng)
        self.half_spread = half_spread
        self.levels = levels
        self.gap = gap
        self.size_mean = size_mean
        self.noise = noise
        self.refresh_prob = refresh_prob
        self.hist: deque[float] = deque(maxlen=lag + 1)

    def act(self, ctx: Context) -> list[Action]:
        self.hist.append(ctx.value)
        if ctx.open_ids and self.rng.random() > self.refresh_prob:
            return []
        est = self.hist[0] + self.rng.gauss(0.0, self.noise)
        acts: list[Action] = [CancelAll()]
        for i in range(self.levels):
            off = self.half_spread + i * self.gap
            b = int(math.floor(est - off))
            a = int(math.ceil(est + off))
            if b >= 1:
                acts.append(NewOrder(Side.BUY, b, _geom(self.rng, self.size_mean, 50), post_only=True))
            acts.append(NewOrder(Side.SELL, max(a, b + 1), _geom(self.rng, self.size_mean, 50), post_only=True))
        return acts


class NoiseTrader(Participant):
    """Uninformed Poisson market-order flow: the market maker's source of profit."""

    def __init__(self, name, rng, *, rate: float, size_mean: float, slip: int = 15) -> None:
        super().__init__(name, rng)
        self.rate = rate
        self.size_mean = size_mean
        self.slip = slip

    def act(self, ctx: Context) -> list[Action]:
        acts: list[Action] = []
        # Poisson(rate) arrivals via inversion (rate is small, so this loop is short)
        n, p, l = 0, 1.0, math.exp(-self.rate)
        while True:
            p *= self.rng.random()
            if p <= l:
                break
            n += 1
        for _ in range(n):
            side = Side.BUY if self.rng.random() < 0.5 else Side.SELL
            acts += _market(side, ctx.book, _geom(self.rng, self.size_mean, 25), self.slip)
        return acts


class InformedTrader(Participant):
    """Knows V exactly and trades whenever the book is mispriced by more than ``threshold``."""

    def __init__(self, name, rng, *, intensity: float, threshold: float, size_mean: float) -> None:
        super().__init__(name, rng)
        self.intensity = intensity
        self.threshold = threshold
        self.size_mean = size_mean

    def act(self, ctx: Context) -> list[Action]:
        if self.rng.random() > self.intensity:
            return []
        ba, bb = ctx.book.best_ask(), ctx.book.best_bid()
        q = _geom(self.rng, self.size_mean, 30)
        if ba is not None and ctx.value - ba > self.threshold:
            return [NewOrder(Side.BUY, int(math.floor(ctx.value - self.threshold)), q, TimeInForce.IOC)]
        if bb is not None and bb - ctx.value > self.threshold:
            return [NewOrder(Side.SELL, int(math.ceil(ctx.value + self.threshold)), q, TimeInForce.IOC)]
        return []


class Sniper(Participant):
    """Latency arbitrageur: on a jump it acts before anyone else and sweeps every stale level."""

    priority = True

    def __init__(self, name, rng, *, jump_threshold: float, margin: float, max_qty: int) -> None:
        super().__init__(name, rng)
        self.jump_threshold = jump_threshold
        self.margin = margin
        self.max_qty = max_qty

    def act(self, ctx: Context) -> list[Action]:
        if abs(ctx.last_jump) < self.jump_threshold:
            return []
        ba, bb = ctx.book.best_ask(), ctx.book.best_bid()
        if ba is not None and ctx.value - self.margin > ba:
            return [NewOrder(Side.BUY, int(math.floor(ctx.value - self.margin)), self.max_qty, TimeInForce.IOC)]
        if bb is not None and ctx.value + self.margin < bb:
            return [NewOrder(Side.SELL, int(math.ceil(ctx.value + self.margin)), self.max_qty, TimeInForce.IOC)]
        return []


class Spoofer(Participant):
    """Posts a large non-bona-fide order to skew the visible book, trades the other way
    against anyone who moved their quotes on the skew, then cancels."""

    def __init__(self, name, rng, *, spoof_size: int, trade_size: int, period: int) -> None:
        super().__init__(name, rng)
        self.spoof_size = spoof_size
        self.trade_size = trade_size
        self.period = period
        self.phase = 0
        self.direction = Side.BUY
        self.wait = rng.randrange(period)

    def act(self, ctx: Context) -> list[Action]:
        book = ctx.book
        if self.phase == 0:
            if self.wait > 0:
                self.wait -= 1
                return []
            self.direction = Side.BUY if self.rng.random() < 0.5 else Side.SELL
            ref = book.best(self.direction)
            if ref is None:
                return []
            # One tick behind the touch, so it is visible in L1..L3 but unlikely to fill
            px = ref - 1 if self.direction is Side.BUY else ref + 1
            self.phase = 1
            return [NewOrder(self.direction, max(1, px), self.spoof_size, post_only=True)]
        if self.phase == 1:
            self.phase = 2
            # Fake buying pressure shown, so sell into anyone who lifted their bid (and vice versa)
            return _market(self.direction.opposite, book, self.trade_size, 0)
        self.phase = 0
        self.wait = self.period
        return [CancelOrder(oid) for oid in ctx.open_ids]


class MomentumTrader(Participant):
    """Chases recent mid-price moves, which causes trending inventory build-up for a naive MM."""

    def __init__(self, name, rng, *, halflife: float, threshold: float, prob: float, size_mean: float) -> None:
        super().__init__(name, rng)
        self.alpha = 1.0 - 0.5 ** (1.0 / halflife)
        self.threshold = threshold
        self.prob = prob
        self.size_mean = size_mean
        self.ewma = 0.0
        self.last_mid: float | None = None

    def act(self, ctx: Context) -> list[Action]:
        bb, ba = ctx.book.best_bid(), ctx.book.best_ask()
        if bb is None or ba is None:
            return []
        mid = (bb + ba) / 2.0
        if self.last_mid is not None:
            self.ewma += self.alpha * ((mid - self.last_mid) - self.ewma)
        self.last_mid = mid
        if abs(self.ewma) > self.threshold and self.rng.random() < self.prob:
            side = Side.BUY if self.ewma > 0 else Side.SELL
            return _market(side, ctx.book, _geom(self.rng, self.size_mean, 20), 10)
        return []


class Whale(Participant):
    """Rare, large, uninformed sweeps that walk several levels: stresses size caps."""

    def __init__(self, name, rng, *, prob: float, size: int, slip: int) -> None:
        super().__init__(name, rng)
        self.prob = prob
        self.size = size
        self.slip = slip

    def act(self, ctx: Context) -> list[Action]:
        if self.rng.random() >= self.prob:
            return []
        side = Side.BUY if self.rng.random() < 0.5 else Side.SELL
        return _market(side, ctx.book, self.size, self.slip)
