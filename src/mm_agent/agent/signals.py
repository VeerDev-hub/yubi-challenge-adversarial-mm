"""Online, O(1)-per-update market signals used by the agent.

Every estimator is causal (it uses only information available at decision time),
bounded in memory, and robust to empty or one-sided books.
"""

from __future__ import annotations

import math
from collections import deque

from ..core.types import Fill, MarketView, Side, Trade


def ewma_alpha(halflife: float) -> float:
    """Per-update smoothing weight for a given half-life (in updates)."""
    if halflife <= 0:
        return 1.0
    return 1.0 - 0.5 ** (1.0 / halflife)


class EwmaVariance:
    """EWMA of squared mid-price changes (ticks²/tick), with a floor and a prior."""

    __slots__ = ("alpha", "var", "floor", "n")

    def __init__(self, halflife: float, prior: float, floor: float) -> None:
        self.alpha = ewma_alpha(halflife)
        self.var = prior
        self.floor = floor
        self.n = 0

    def update(self, dx: float) -> None:
        if not math.isfinite(dx):
            return
        self.var += self.alpha * (dx * dx - self.var)
        self.n += 1

    @property
    def sigma2(self) -> float:
        return max(self.var, self.floor)

    @property
    def sigma(self) -> float:
        return math.sqrt(self.sigma2)


def robust_microprice(view: MarketView, levels: int, level_cap: int) -> float | None:
    """Depth-weighted microprice with per-level size caps.

    ``mid + (spread/2) * I`` with ``I = (B - A) / (B + A)``, where B and A are the bid
    and ask depth over the top ``levels`` levels, each capped at ``level_cap`` lots.
    The cap bounds the effect a single huge (possibly spoofed) order can have on the
    estimate: one level can contribute at most ``level_cap`` lots, whatever its size.
    """
    if not view.bids or not view.asks:
        return None
    bb, ba = view.bids[0].price, view.asks[0].price
    b = sum(min(l.qty, level_cap) for l in view.bids[:levels])
    a = sum(min(l.qty, level_cap) for l in view.asks[:levels])
    mid = (bb + ba) / 2.0
    if a + b == 0:
        return mid
    imb = (b - a) / (a + b)
    return mid + (ba - bb) / 2.0 * imb


class FlowImbalance:
    """Signed aggressor-volume imbalance in [-1, 1], decayed once per tick."""

    __slots__ = ("alpha", "signed", "total")

    def __init__(self, halflife: float) -> None:
        self.alpha = ewma_alpha(halflife)
        self.signed = 0.0
        self.total = 0.0

    def update(self, trades: tuple[Trade, ...]) -> None:
        # Trades against our own quotes are kept: who hits us is the most informative flow.
        s = t = 0
        for tr in trades:
            s += int(tr.aggressor_side) * tr.qty
            t += tr.qty
        self.signed += self.alpha * (s - self.signed)
        self.total += self.alpha * (t - self.total)

    @property
    def value(self) -> float:
        if self.total <= 1e-9:
            return 0.0
        v = self.signed / self.total
        return max(-1.0, min(1.0, v))


class Vpin:
    """Volume-synchronised probability of informed trading.

    Trades are grouped into equal-volume buckets. VPIN is the mean over the last ``n``
    buckets of ``|buy - sell| / bucket_volume``, so it lies in [0, 1]. The bucket size
    adapts to the observed volume rate, so no venue-specific constant is hard-coded.
    """

    __slots__ = ("n", "bucket", "buy", "sell", "hist", "vol_rate", "alpha", "bucket_ticks")

    def __init__(self, n_buckets: int, bucket_ticks: float, init_bucket: int = 20) -> None:
        self.n = n_buckets
        self.bucket = max(1, init_bucket)
        self.bucket_ticks = bucket_ticks
        self.buy = 0
        self.sell = 0
        self.hist: deque[float] = deque(maxlen=n_buckets)
        self.vol_rate = init_bucket / max(bucket_ticks, 1.0)
        self.alpha = ewma_alpha(200)

    def update(self, trades: tuple[Trade, ...]) -> None:
        tick_vol = 0
        for tr in trades:
            q = tr.qty
            tick_vol += q
            while q > 0:
                room = self.bucket - (self.buy + self.sell)
                take = q if q < room else room
                if tr.aggressor_side is Side.BUY:
                    self.buy += take
                else:
                    self.sell += take
                q -= take
                if self.buy + self.sell >= self.bucket:
                    self.hist.append(abs(self.buy - self.sell) / self.bucket)
                    self.buy = self.sell = 0
                    self.bucket = max(1, int(round(self.vol_rate * self.bucket_ticks)))
        self.vol_rate += self.alpha * (tick_vol - self.vol_rate)

    @property
    def value(self) -> float:
        if not self.hist:
            return 0.0
        return sum(self.hist) / len(self.hist)


class MarkoutTracker:
    """Adverse-selection measurement on our own fills.

    For a fill at price p on side s, the markout after h ticks is ``s * (mid(t+h) - p)``
    per lot. A positive markout means the fill was good (we bought below where the
    market went). EWMAs are kept per side, so a one-sided attack (for example, informed
    sellers hitting our bid) widens only the side under attack.
    """

    __slots__ = ("horizon", "alpha", "decay", "pending", "ewma", "count")

    def __init__(self, horizon: int, halflife: float, time_halflife: float = 150.0) -> None:
        self.horizon = horizon
        self.alpha = ewma_alpha(halflife)
        # Decay towards 0 in *time* as well as per fill. Otherwise a burst of toxic fills
        # widens the quotes, fills stop arriving, and the stale estimate never recovers
        # (a self-reinforcing lock-out found during development).
        self.decay = 1.0 - ewma_alpha(time_halflife)
        self.pending: deque[tuple[int, Side, int, int]] = deque()
        self.ewma = {Side.BUY: 0.0, Side.SELL: 0.0}
        self.count = {Side.BUY: 0, Side.SELL: 0}

    def on_fills(self, fills: tuple[Fill, ...]) -> None:
        for f in fills:
            self.pending.append((f.tick + self.horizon, f.side, f.price, f.qty))

    def on_mid(self, tick: int, mid: float | None) -> None:
        """Call exactly once per tick."""
        self.ewma[Side.BUY] *= self.decay
        self.ewma[Side.SELL] *= self.decay
        if mid is None:
            return
        while self.pending and self.pending[0][0] <= tick:
            _, side, price, qty = self.pending.popleft()
            m = int(side) * (mid - price)
            # weight by size: one big toxic fill counts more than a 1-lot
            w = 1.0 - (1.0 - self.alpha) ** max(1, qty)
            self.ewma[side] += w * (m - self.ewma[side])
            self.count[side] += 1

    def cost(self, side: Side) -> float:
        """Adverse-selection cost (ticks, >= 0) currently attributed to quoting ``side``."""
        return max(0.0, -self.ewma[side])


class ArrivalDecay:
    """Online estimate of ``k`` in the A-S fill-intensity model ``lambda(d) = A·exp(-k·d)``.

    Trades are treated as samples of how far from the prevailing mid liquidity is
    taken. For an exponential, the MLE is ``k = 1 / E[d]``. The estimate is EWMA-smoothed
    and clamped to [k_min, k_max].
    """

    __slots__ = ("alpha", "mean_d", "k_min", "k_max")

    def __init__(self, halflife: float, prior_k: float, k_min: float, k_max: float) -> None:
        self.alpha = ewma_alpha(halflife)
        self.mean_d = 1.0 / prior_k
        self.k_min = k_min
        self.k_max = k_max

    def update(self, trades: tuple[Trade, ...], prev_mid: float | None) -> None:
        if prev_mid is None:
            return
        for tr in trades:
            d = abs(tr.price - prev_mid)
            self.mean_d += self.alpha * (d - self.mean_d)

    @property
    def k(self) -> float:
        k = 1.0 / max(self.mean_d, 1e-9)
        return max(self.k_min, min(self.k_max, k))


class ShockDetector:
    """Flags jumps: a mid move > z·sigma, or aggressive trades on one side sweeping
    ``sweep_ticks`` or more price ticks within a single tick (a multi-level sweep)."""

    __slots__ = ("z", "sweep_ticks", "cooldown", "remaining", "count", "last_kind")

    def __init__(self, z: float, sweep_ticks: int, cooldown: int) -> None:
        self.z = z
        self.sweep_ticks = sweep_ticks
        self.cooldown = cooldown
        self.remaining = 0
        self.count = 0
        self.last_kind = ""  # "jump" (mid moved > z·sigma) or "sweep" (multi-tick same-side sweep)

    @staticmethod
    def sweep_range(trades: tuple[Trade, ...]) -> int:
        """Largest price range covered by same-side aggressor trades in one batch."""
        best = 0
        for side in (Side.BUY, Side.SELL):
            px = [t.price for t in trades if t.aggressor_side is side]
            if len(px) > 1:
                best = max(best, max(px) - min(px))
        return best

    def update(self, dmid: float, sigma: float, trades: tuple[Trade, ...]) -> bool:
        jump = abs(dmid) > self.z * sigma
        sweep = not jump and bool(trades) and self.sweep_range(trades) >= self.sweep_ticks
        fired = jump or sweep
        if fired:
            self.last_kind = "jump" if jump else "sweep"
            self.remaining = self.cooldown
            self.count += 1
        elif self.remaining > 0:
            self.remaining -= 1
        return fired

    @property
    def active(self) -> bool:
        return self.remaining > 0

    @property
    def intensity(self) -> float:
        """1.0 right after a shock, decaying linearly to 0 over the cooldown."""
        return self.remaining / self.cooldown if self.cooldown else 0.0
