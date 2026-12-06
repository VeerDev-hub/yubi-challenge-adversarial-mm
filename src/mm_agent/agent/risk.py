"""Independent pre-trade risk gate: the last line of defence before the exchange.

It sits between the strategy logic and the venue, and is deliberately ignorant of
*why* an order was generated. Every check is evaluated against the **worst case**,
which assumes that every resting order and every newly approved order fills.

Guarantees (see ``docs/SYSTEM_DESIGN.md`` section 7; tested in ``tests/test_risk.py``):

* I1: ``|position| <= max_position`` at every instant, because
  ``q + Σopen_bid ≤ Q`` and ``q − Σopen_ask ≥ −Q`` hold after every approval.
* I2: never crosses own quotes, which means no self-trade.
* I3: the agent only ever posts liquidity (``post_only``).
* I4: every price is ≥ 1 tick and inside a collar around the reference price.
* I5: order size ≤ ``max_order_size``; total messages per decision ≤ throttle.
* I6: once the kill switch latches, only inventory-reducing orders are allowed, so
  ``|q|`` can never grow again.
* I7: a non-finite reference or equity means no new orders at all (fail closed).

Cancels are always allowed (they can only reduce risk) and are applied first.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum

from ..core.types import Action, CancelAll, CancelOrder, MarketView, NewOrder, OwnOrder, Side
from .config import RiskConfig


class RiskState(str, Enum):
    ACTIVE = "active"
    REDUCE_ONLY = "reduce_only"


@dataclass(slots=True)
class RiskDecision:
    approved: list[Action]
    rejected: list[tuple[Action, str]] = field(default_factory=list)


class RiskManager:
    def __init__(self, cfg: RiskConfig) -> None:
        self.cfg = cfg
        self.state = RiskState.ACTIVE
        self.peak_equity = 0.0
        self.trigger_tick: int | None = None
        self.trigger_reason = ""
        self.reject_counts: dict[str, int] = {}
        self._fail_closed = False

    # ------------------------------------------------------------------ kill switch
    def update_equity(self, equity: float, tick: int) -> None:
        if not math.isfinite(equity):
            self._fail_closed = True
            return
        self._fail_closed = False
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.state is RiskState.ACTIVE:
            if self.peak_equity - equity > self.cfg.max_drawdown:
                self._latch(tick, "max_drawdown")
            elif equity < -self.cfg.max_loss:
                self._latch(tick, "max_loss")

    def _latch(self, tick: int, reason: str) -> None:
        self.state = RiskState.REDUCE_ONLY
        self.trigger_tick = tick
        self.trigger_reason = reason

    @property
    def halted(self) -> bool:
        return self.state is RiskState.REDUCE_ONLY

    # ------------------------------------------------------------------ gate
    def _reject(self, dec: RiskDecision, a: Action, why: str) -> None:
        dec.rejected.append((a, why))
        self.reject_counts[why] = self.reject_counts.get(why, 0) + 1

    def check(self, view: MarketView, actions: list[Action], ref_price: float | None) -> RiskDecision:
        cfg = self.cfg
        dec = RiskDecision(approved=[])
        q = view.position
        open_: dict[int, OwnOrder] = {o.order_id: o for o in view.open_orders}
        msgs = 0

        # 1) cancels first: always allowed, applied to the working copy of open orders
        for a in actions:
            if isinstance(a, CancelAll):
                if open_:
                    dec.approved.append(a)
                    msgs += 1
                open_.clear()
            elif isinstance(a, CancelOrder):
                if a.order_id in open_:
                    dec.approved.append(a)
                    msgs += 1
                    del open_[a.order_id]

        # 2) reduce-only: purge any resting order that could increase |q|
        if self.halted:
            budget_bid = max(0, -q)  # lots we may still buy
            budget_ask = max(0, q)
            for o in sorted(open_.values(), key=lambda o: o.order_id):
                if o.side is Side.BUY and o.remaining <= budget_bid:
                    budget_bid -= o.remaining
                    continue
                if o.side is Side.SELL and o.remaining <= budget_ask:
                    budget_ask -= o.remaining
                    continue
                dec.approved.append(CancelOrder(o.order_id))
                msgs += 1
                del open_[o.order_id]

        open_bid = sum(o.remaining for o in open_.values() if o.side is Side.BUY)
        open_ask = sum(o.remaining for o in open_.values() if o.side is Side.SELL)
        n_bid = sum(1 for o in open_.values() if o.side is Side.BUY)
        n_ask = len(open_) - n_bid
        own_bid_max = max((o.price for o in open_.values() if o.side is Side.BUY), default=None)
        own_ask_min = min((o.price for o in open_.values() if o.side is Side.SELL), default=None)

        fail_closed = self._fail_closed or ref_price is None or not math.isfinite(ref_price)
        Q = cfg.max_position

        # 3) new orders
        for a in actions:
            if not isinstance(a, NewOrder):
                continue
            if fail_closed:
                self._reject(dec, a, "fail_closed")
                continue
            if msgs >= cfg.max_messages_per_tick:
                self._reject(dec, a, "throttle")
                continue
            if not a.post_only:
                self._reject(dec, a, "taker_not_allowed")
                continue
            if a.qty <= 0:
                self._reject(dec, a, "non_positive_qty")
                continue
            if a.price < 1 or abs(a.price - ref_price) > cfg.price_collar_ticks:
                self._reject(dec, a, "price_collar")
                continue
            qty = min(a.qty, cfg.max_order_size)
            if a.side is Side.BUY:
                if n_bid >= cfg.max_open_orders_per_side:
                    self._reject(dec, a, "max_open_orders")
                    continue
                if own_ask_min is not None and a.price >= own_ask_min:
                    self._reject(dec, a, "self_cross")
                    continue
                cap = Q - q - open_bid  # worst-case headroom
                if self.halted:
                    cap = min(cap, -q - open_bid)
                qty = min(qty, cap)
                if qty <= 0:
                    self._reject(dec, a, "reduce_only" if self.halted else "position_limit")
                    continue
                open_bid += qty
                n_bid += 1
                own_bid_max = a.price if own_bid_max is None else max(own_bid_max, a.price)
            else:
                if n_ask >= cfg.max_open_orders_per_side:
                    self._reject(dec, a, "max_open_orders")
                    continue
                if own_bid_max is not None and a.price <= own_bid_max:
                    self._reject(dec, a, "self_cross")
                    continue
                cap = Q + q - open_ask
                if self.halted:
                    cap = min(cap, q - open_ask)
                qty = min(qty, cap)
                if qty <= 0:
                    self._reject(dec, a, "reduce_only" if self.halted else "position_limit")
                    continue
                open_ask += qty
                n_ask += 1
                own_ask_min = a.price if own_ask_min is None else min(own_ask_min, a.price)
            dec.approved.append(a if qty == a.qty else NewOrder(a.side, a.price, qty, a.tif, a.post_only, a.tag))
            msgs += 1
        return dec
