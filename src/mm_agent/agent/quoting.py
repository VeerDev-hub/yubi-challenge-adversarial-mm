"""Quote construction: Avellaneda-Stoikov (2008) with a rolling horizon and a
toxicity / adverse-selection overlay.

Pure functions only. That makes them trivially unit- and property-testable
(``tests/test_quoting.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .config import MMConfig


@dataclass(frozen=True, slots=True)
class QuoteInputs:
    fair: float  # alpha-adjusted fair value (ticks)
    sigma2: float  # per-tick variance of mid (ticks^2)
    k: float  # arrival-intensity decay (1/ticks)
    q: int  # current inventory (lots)
    max_position: int
    tau: float = 0.0  # toxicity in [0, 1]
    as_bid: float = 0.0  # adverse-selection cost on the bid side (ticks, >= 0)
    as_ask: float = 0.0
    shock: float = 0.0  # shock intensity in [0, 1]
    ofi: float = 0.0  # signed aggressor-flow imbalance in [-1, 1]
    touch_bid: int | None = None  # best bid of *other* participants
    touch_ask: int | None = None  # best ask of *other* participants


@dataclass(frozen=True, slots=True)
class TargetQuotes:
    bid_px: int | None
    bid_sz: int
    ask_px: int | None
    ask_sz: int
    reservation: float
    half_spread_bid: float
    half_spread_ask: float


def reservation_price(fair: float, q: int, gamma: float, sigma2: float, horizon: float) -> float:
    """A-S reservation price ``r = s - q * gamma * sigma^2 * H``."""
    return fair - q * gamma * sigma2 * horizon


def base_half_spread(gamma: float, sigma2: float, horizon: float, k: float) -> float:
    """A-S optimal half-spread ``gamma*sigma^2*H/2 + (1/gamma)*ln(1 + gamma/k)``.

    As gamma -> 0 the second term tends to 1/k, the risk-neutral monopolist's half-spread.
    """
    if gamma <= 1e-12:
        return 1.0 / k
    return 0.5 * gamma * sigma2 * horizon + math.log1p(gamma / k) / gamma


def compute_quotes(x: QuoteInputs, cfg: MMConfig) -> TargetQuotes:
    gamma, H = cfg.gamma, cfg.horizon
    if cfg.use_skew:
        skew = x.q * gamma * x.sigma2 * H
        skew = max(-cfg.max_skew_ticks, min(cfg.max_skew_ticks, skew))
    else:
        skew = 0.0
    r = x.fair - skew

    h = base_half_spread(gamma, x.sigma2, H, x.k)
    mult = 1.0
    if cfg.use_shock:
        mult *= 1.0 + (cfg.shock_spread_mult - 1.0) * x.shock
    hb = h * mult
    ha = h * mult
    if cfg.use_toxicity:
        # Asymmetric toxicity overlay: aggressive buying (ofi > 0) endangers our ask,
        # aggressive selling endangers our bid. The side being hit is widened by up to
        # the full multiplier; the other side keeps a small symmetric share.
        hit_ask = 0.5 * (1.0 + x.ofi)  # in [0, 1]
        hit_bid = 1.0 - hit_ask
        hb *= 1.0 + cfg.tox_spread_mult * x.tau * (0.25 + 0.75 * hit_bid)
        ha *= 1.0 + cfg.tox_spread_mult * x.tau * (0.25 + 0.75 * hit_ask)
    if cfg.use_toxicity:
        hb += cfg.markout_spread_weight * x.as_bid
        ha += cfg.markout_spread_weight * x.as_ask
    hb = min(cfg.max_half_spread, max(cfg.min_half_spread, hb))
    ha = min(cfg.max_half_spread, max(cfg.min_half_spread, ha))

    # Conservative rounding: never quote a better price than the model asked for.
    bid = math.floor(r - hb)
    ask = math.ceil(r + ha)
    # Edge-constrained touch pricing. In a competitive book the fill probability is
    # roughly a step function of queue position, so stepping in front of the touch by
    # more than one tick gives edge away for nothing. The model price is a *limit*: we
    # improve the touch by at most one tick, and only while the required edge holds.
    if x.touch_bid is not None:
        bid = min(bid, x.touch_bid + 1)
    if x.touch_ask is not None:
        ask = max(ask, x.touch_ask - 1)
    if ask <= bid:  # only reachable with degenerate inputs; keep the market uncrossed
        ask = bid + 1

    size = float(cfg.base_size)
    if cfg.use_toxicity:
        size *= 1.0 - cfg.tox_size_cut * x.tau
    Q = max(1, x.max_position)
    # Inventory-aware sizing: shrink the side that would grow |q|, fully at the cap.
    bid_scale = min(1.0, max(0.0, 1.0 - x.q / Q)) if cfg.use_skew else 1.0
    ask_scale = min(1.0, max(0.0, 1.0 + x.q / Q)) if cfg.use_skew else 1.0
    bsz = int(size * bid_scale)
    asz = int(size * ask_scale)
    # Always keep at least one lot on the inventory-reducing side
    if x.q > 0:
        asz = max(asz, 1)
    elif x.q < 0:
        bsz = max(bsz, 1)

    return TargetQuotes(
        bid_px=bid if bsz > 0 and bid >= 1 else None,
        bid_sz=bsz,
        ask_px=ask if asz > 0 else None,
        ask_sz=asz,
        reservation=r,
        half_spread_bid=hb,
        half_spread_ask=ha,
    )
