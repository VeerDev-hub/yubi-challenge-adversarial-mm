"""Multi-participant exchange: order validation, matching, self-trade prevention,
post-only / IOC semantics, an exact integer ledger, and per-owner market views.

Invariants this module owns (tested in ``tests/test_exchange_stateful.py``):

* E1: the book is never crossed at rest.
* E2: an order's filled quantity never exceeds its size, and cancelled orders never fill.
* E3: the ledger is zero-sum (``sum(cash) == 0`` and ``sum(position) == 0``) exactly.
* E4: price-time priority.
"""

from __future__ import annotations

from collections import defaultdict

from ..core.types import (
    Action,
    CancelAll,
    CancelOrder,
    Fill,
    MarketView,
    NewOrder,
    Order,
    OrderAck,
    OwnOrder,
    Side,
    TimeInForce,
    Trade,
)
from .order_book import LimitOrderBook


class Exchange:
    def __init__(self, tick_size: float = 0.01, min_price: int = 1, max_price: int = 10**9) -> None:
        self.tick_size = tick_size
        self.min_price = min_price
        self.max_price = max_price
        self.book = LimitOrderBook()
        self._next_id = 1
        self._seq = 0
        self.tick = 0
        self.cash: defaultdict[str, int] = defaultdict(int)
        self.position: defaultdict[str, int] = defaultdict(int)
        self.volume: defaultdict[str, int] = defaultdict(int)
        self._open: defaultdict[str, dict[int, Order]] = defaultdict(dict)
        self._pending_fills: defaultdict[str, list[Fill]] = defaultdict(list)
        self.tape: list[Trade] = []
        self._tape_cursor: defaultdict[str, int] = defaultdict(int)
        self.messages: defaultdict[str, int] = defaultdict(int)
        self.rejects: defaultdict[str, int] = defaultdict(int)
        self.n_messages = 0

    # ------------------------------------------------------------------ entry points
    def process(self, owner: str, actions: list[Action]) -> list[OrderAck]:
        acks: list[OrderAck] = []
        for a in actions:
            if isinstance(a, NewOrder):
                acks.append(self.submit(owner, a))
            elif isinstance(a, CancelOrder):
                self.cancel(owner, a.order_id)
            elif isinstance(a, CancelAll):
                self.cancel_all(owner)
            else:  # pragma: no cover - defensive
                raise TypeError(f"unknown action {a!r}")
        return acks

    def submit(self, owner: str, req: NewOrder) -> OrderAck:
        self.n_messages += 1
        self.messages[owner] += 1
        reason = self._validate(req)
        if reason:
            self.rejects[owner] += 1
            return OrderAck(False, None, reason)

        side = req.side
        if req.post_only:
            opp = self.book.best(side.opposite)
            if opp is not None and ((side is Side.BUY and req.price >= opp) or (side is Side.SELL and req.price <= opp)):
                self.rejects[owner] += 1
                return OrderAck(False, None, "post_only_would_cross")

        oid = self._next_id
        self._next_id += 1
        self._seq += 1
        order = Order(oid, owner, side, req.price, req.qty, req.qty, self._seq)

        matches, unfilled, stp = self.book.match(side, req.price, req.qty, owner)
        fills: list[Fill] = []
        for m in matches:
            r = m.resting
            buyer, seller = (owner, r.owner) if side is Side.BUY else (r.owner, owner)
            notional = m.qty * m.price
            self.cash[buyer] -= notional
            self.cash[seller] += notional
            self.position[buyer] += m.qty
            self.position[seller] -= m.qty
            self.volume[buyer] += m.qty
            self.volume[seller] += m.qty
            self.tape.append(Trade(self.tick, m.price, m.qty, side, buyer, seller))
            f_in = Fill(self.tick, oid, owner, side, m.price, m.qty, True)
            f_rest = Fill(self.tick, r.order_id, r.owner, r.side, m.price, m.qty, False)
            fills.append(f_in)
            self._pending_fills[owner].append(f_in)
            self._pending_fills[r.owner].append(f_rest)
            if r.remaining == 0:
                self._open[r.owner].pop(r.order_id, None)

        order.remaining = unfilled
        resting = 0
        if unfilled > 0 and req.tif is TimeInForce.GTC and not stp:
            self.book.add(order)
            self._open[owner][oid] = order
            resting = unfilled
        return OrderAck(True, oid, "stp_cancel_newest" if stp else "", tuple(fills), resting)

    def cancel(self, owner: str, order_id: int) -> bool:
        self.n_messages += 1
        self.messages[owner] += 1
        order = self.book.orders.get(order_id)
        if order is None or order.owner != owner:
            return False
        self.book.cancel(order_id)
        self._open[owner].pop(order_id, None)
        return True

    def cancel_all(self, owner: str) -> int:
        ids = list(self._open[owner])
        for oid in ids:
            self.book.cancel(oid)
        self._open[owner].clear()
        self.n_messages += 1
        self.messages[owner] += 1
        return len(ids)

    # ------------------------------------------------------------------ views
    def open_orders(self, owner: str) -> list[Order]:
        return list(self._open[owner].values())

    def drain_fills(self, owner: str) -> tuple[Fill, ...]:
        f = self._pending_fills.pop(owner, None)
        return tuple(f) if f else ()

    def drain_trades(self, owner: str) -> tuple[Trade, ...]:
        c = self._tape_cursor[owner]
        out = tuple(self.tape[c:])
        self._tape_cursor[owner] = len(self.tape)
        return out

    def view(self, owner: str, depth: int = 5) -> MarketView:
        return MarketView(
            tick=self.tick,
            bids=self.book.depth(Side.BUY, depth),
            asks=self.book.depth(Side.SELL, depth),
            trades=self.drain_trades(owner),
            fills=self.drain_fills(owner),
            open_orders=tuple(
                OwnOrder(o.order_id, o.side, o.price, o.remaining) for o in self._open[owner].values()
            ),
            position=self.position[owner],
            cash=self.cash[owner],
            tick_size=self.tick_size,
        )

    def mid(self) -> float | None:
        bb, ba = self.book.best_bid(), self.book.best_ask()
        if bb is None or ba is None:
            return None
        return (bb + ba) / 2.0

    # ------------------------------------------------------------------ helpers
    def _validate(self, req: NewOrder) -> str:
        if not isinstance(req.price, int) or isinstance(req.price, bool):
            return "price_not_integer_ticks"
        if not isinstance(req.qty, int) or isinstance(req.qty, bool):
            return "qty_not_integer_lots"
        if req.qty <= 0:
            return "non_positive_qty"
        if not (self.min_price <= req.price <= self.max_price):
            return "price_out_of_range"
        if req.side not in (Side.BUY, Side.SELL):
            return "bad_side"
        return ""

    def check_invariants(self) -> None:
        self.book.check_invariants()
        assert sum(self.cash.values()) == 0, "cash not zero-sum"
        assert sum(self.position.values()) == 0, "positions not zero-sum"
        live = {oid for d in self._open.values() for oid in d}
        assert live == set(self.book.orders), "owner open-order index out of sync with book"
