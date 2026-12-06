"""The adaptive, adversarially-robust market maker.

Decision pipeline per tick (see ``docs/SYSTEM_DESIGN.md`` section 6):

    MarketView → signals → toxicity τ → A-S quotes + overlay → order diff → risk gate → actions

The class imports only ``core`` and its own ``agent`` package, so the same object
runs unchanged in the simulator, the JSON-lines live adapter, or a tournament harness.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

from ..core.types import Action, CancelAll, MarketView, Side
from .config import MMConfig, RiskConfig
from .order_manager import reconcile, reconcile_levels
from .quoting import QuoteInputs, TargetQuotes, compute_quotes
from .risk import RiskManager
from .signals import (
    ArrivalDecay,
    EwmaVariance,
    FlowImbalance,
    MarkoutTracker,
    ShockDetector,
    Vpin,
    robust_microprice,
)
from .toxicity import ToxicityModel


@dataclass(slots=True)
class Telemetry:
    """Per-tick internal state, sampled by the analytics layer for reports."""

    latencies_ns: list[int] = field(default_factory=list)
    tau: list[float] = field(default_factory=list)
    half_spread: list[float] = field(default_factory=list)
    reconcile_mismatches: int = 0
    shocks: int = 0
    pulled_ticks: int = 0


class AdaptiveMarketMaker:
    def __init__(
        self,
        name: str = "adaptive",
        cfg: MMConfig | None = None,
        risk: RiskConfig | None = None,
        record: bool = True,
    ) -> None:
        self.name = name
        self.cfg = cfg = cfg or MMConfig()
        self.risk = RiskManager(risk or RiskConfig())
        self.vol = EwmaVariance(cfg.vol_halflife, cfg.vol_prior, cfg.vol_floor)
        self.flow = FlowImbalance(cfg.ofi_halflife)
        self.vpin = Vpin(cfg.vpin_buckets, cfg.vpin_bucket_ticks)
        self.markouts = MarkoutTracker(cfg.markout_horizon, cfg.markout_halflife, cfg.markout_time_halflife)
        self.kdec = ArrivalDecay(cfg.k_halflife, cfg.k_prior, cfg.k_min, cfg.k_max)
        self.shock = ShockDetector(cfg.shock_z, cfg.shock_sweep_ticks, cfg.shock_cooldown)
        self.tox = ToxicityModel(cfg.tox_w0, cfg.tox_w_vpin, cfg.tox_w_markout, cfg.tox_w_ofi)
        self.last_mid: float | None = None
        self.position = 0  # internally reconstructed from fills (reconciled vs. venue)
        self.tau = 0.0
        self.last_quotes: TargetQuotes | None = None
        self.record = record
        self.telemetry = Telemetry()

    # ------------------------------------------------------------------ main entry
    def on_step(self, view: MarketView) -> list[Action]:
        t0 = time.perf_counter_ns()
        actions = self._decide(view)
        if self.record:
            self.telemetry.latencies_ns.append(time.perf_counter_ns() - t0)
            self.telemetry.tau.append(self.tau)
            lq = self.last_quotes
            self.telemetry.half_spread.append(
                (lq.half_spread_bid + lq.half_spread_ask) / 2.0 if lq else float("nan")
            )
        return actions

    def _decide(self, view: MarketView) -> list[Action]:
        cfg = self.cfg
        # --- reconcile position (invariant S2)
        for f in view.fills:
            self.position += int(f.side) * f.qty
        if self.position != view.position:
            self.telemetry.reconcile_mismatches += 1
            self.position = view.position  # venue ledger is authoritative

        mid = view.mid
        prev_mid = self.last_mid
        ref = mid if mid is not None else prev_mid

        # --- signals
        dmid = (mid - prev_mid) if (mid is not None and prev_mid is not None) else 0.0
        sigma_before = self.vol.sigma
        self.vol.update(dmid)
        self.flow.update(view.trades)
        self.vpin.update(view.trades)
        if cfg.learn_k:
            self.kdec.update(view.trades, prev_mid)
        self.markouts.on_fills(view.fills)
        self.markouts.on_mid(view.tick, mid)
        shock_now = cfg.use_shock and self.shock.update(dmid, sigma_before, view.trades)
        if shock_now:
            self.telemetry.shocks += 1
        if mid is not None:
            self.last_mid = mid

        # --- risk bookkeeping (mark-to-mid equity)
        equity = view.cash + view.position * ref if ref is not None else float("nan")
        self.risk.update_equity(equity, view.tick)

        if ref is None:
            return [CancelAll()] if view.open_orders else []

        # --- fair value
        if cfg.use_robust_micro:
            micro = robust_microprice(view, cfg.micro_levels, cfg.micro_level_cap)
        else:
            micro = robust_microprice(view, 1, 10**9)
        fair = micro if micro is not None else ref
        ofi = self.flow.value
        sigma2 = self.vol.sigma2
        if cfg.use_alpha:
            fair += cfg.alpha_beta * ofi * math.sqrt(sigma2)

        # --- toxicity
        as_bid = self.markouts.cost(Side.BUY)
        as_ask = self.markouts.cost(Side.SELL)
        if cfg.use_toxicity:
            self.tau = self.tox.score(self.vpin.value, max(as_bid, as_ask), math.sqrt(sigma2), ofi)
        else:
            self.tau = 0.0

        touch_bid, touch_ask = self._others_touch(view)

        # --- shock handling: pull quotes for a few ticks right after a jump
        shock_int = self.shock.intensity if cfg.use_shock else 0.0
        if cfg.use_shock and self.shock.remaining > cfg.shock_cooldown - cfg.shock_pull_ticks and (
            cfg.shock_pull_on_sweep or self.shock.last_kind == "jump"
        ):
            self.telemetry.pulled_ticks += 1
            self.last_quotes = None
            target_bid: tuple[int | None, int] = (None, 0)
            target_ask: tuple[int | None, int] = (None, 0)
            # still allow inventory-reducing quotes far from the action
            tq = self._quotes(fair, sigma2, view, as_bid, as_ask, 1.0, touch_bid, touch_ask)
            if view.position > 0:
                target_ask = (tq.ask_px, tq.ask_sz)
            elif view.position < 0:
                target_bid = (tq.bid_px, tq.bid_sz)
        else:
            tq = self._quotes(fair, sigma2, view, as_bid, as_ask, shock_int, touch_bid, touch_ask)
            self.last_quotes = tq
            target_bid = (tq.bid_px, tq.bid_sz)
            target_ask = (tq.ask_px, tq.ask_sz)

        # post-only safety: never price through the opposite touch
        target_bid, target_ask = self._clip_to_touch(touch_bid, touch_ask, target_bid, target_ask)

        if self.risk.halted:
            target_bid, target_ask = self._reduce_only_targets(view, target_bid, target_ask)

        if cfg.ladder_levels > 1 and self.last_quotes is not None and not self.risk.halted:
            bids, asks = self._ladder(target_bid, target_ask, self.last_quotes)
            actions = reconcile_levels(view.open_orders, bids, asks, cfg.requote_size_tolerance)
        else:
            actions = reconcile(view.open_orders, target_bid, target_ask, cfg.requote_size_tolerance)
        return self.risk.check(view, actions, ref).approved

    # ------------------------------------------------------------------ helpers
    def _quotes(self, fair, sigma2, view, as_bid, as_ask, shock_int, touch_bid, touch_ask) -> TargetQuotes:
        return compute_quotes(
            QuoteInputs(
                fair=fair,
                sigma2=sigma2,
                k=self.kdec.k,
                q=view.position,
                max_position=self.risk.cfg.max_position,
                tau=self.tau,
                as_bid=as_bid,
                as_ask=as_ask,
                shock=shock_int,
                ofi=self.flow.value if self.cfg.use_alpha or self.cfg.use_toxicity else 0.0,
                touch_bid=touch_bid,
                touch_ask=touch_ask,
            ),
            self.cfg,
        )

    @staticmethod
    def _others_touch(view: MarketView) -> tuple[int | None, int | None]:
        """Best bid/ask of *other* participants.

        Levels in the view aggregate everyone's size, so our own resting quantity is
        subtracted to find the first level where somebody else is quoting.
        """
        own_qty: dict[tuple[Side, int], int] = {}
        for o in view.open_orders:
            own_qty[(o.side, o.price)] = own_qty.get((o.side, o.price), 0) + o.remaining
        best_bid = next((l.price for l in view.bids if l.qty > own_qty.get((Side.BUY, l.price), 0)), None)
        best_ask = next((l.price for l in view.asks if l.qty > own_qty.get((Side.SELL, l.price), 0)), None)
        return best_bid, best_ask

    @staticmethod
    def _clip_to_touch(best_bid, best_ask, bid, ask):
        """Keep quotes passive (post-only) and uncrossed against the others' touch."""
        bpx, bsz = bid
        apx, asz = ask
        if bpx is not None and best_ask is not None and bpx >= best_ask:
            bpx = best_ask - 1
        if apx is not None and best_bid is not None and apx <= best_bid:
            apx = best_bid + 1
        if bpx is not None and apx is not None and bpx >= apx:
            bpx = apx - 1
        if bpx is not None and bpx < 1:
            bpx = None
        return (bpx, bsz), (apx, asz)

    def _ladder(self, bid, ask, tq: TargetQuotes):
        """Touch level plus deeper levels spaced by a multiple of the model half-spread.
        Deeper levels inherit the touch level's inventory-aware size scaling, and the risk
        gate still bounds the worst case over *all* levels (I1)."""
        cfg = self.cfg
        bids = [bid] if bid[0] is not None and bid[1] > 0 else []
        asks = [ask] if ask[0] is not None and ask[1] > 0 else []
        gb = max(1, round(cfg.ladder_gap_mult * tq.half_spread_bid))
        ga = max(1, round(cfg.ladder_gap_mult * tq.half_spread_ask))
        for k in range(1, cfg.ladder_levels):
            if bids:
                px = bid[0] - k * gb
                sz = max(1, int(bid[1] * cfg.ladder_size_mult))
                if px >= 1:
                    bids.append((px, sz))
            if asks:
                asks.append((ask[0] + k * ga, max(1, int(ask[1] * cfg.ladder_size_mult))))
        return bids, asks

    @staticmethod
    def _reduce_only_targets(view, bid, ask):
        q = view.position
        if q > 0:
            return (None, 0), (ask[0], min(q, max(ask[1], 1)))
        if q < 0:
            return (bid[0], min(-q, max(bid[1], 1))), (None, 0)
        return (None, 0), (None, 0)
