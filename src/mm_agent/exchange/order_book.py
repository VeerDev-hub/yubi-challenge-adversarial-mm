"""Price-time priority limit order book.

Data-structure choice
---------------------
* Each price level is a ``dict[order_id, Order]``. Python dicts keep insertion
  order, so a level is simultaneously a FIFO queue (time priority) and a hash map
  (O(1) cancel by id). That gives O(1) cancel without a lazy-deletion scheme.
* Active price levels per side live in an ascending ``list[int]`` maintained with
  ``bisect``: O(log L) search, O(L) insert/delete with a tiny constant (memmove).
  L, the number of distinct price levels, is small (tens) in this workload.
* ``level_qty`` caches the aggregate quantity per level so depth snapshots are
  O(depth), not O(orders).

The book knows nothing about owners' cash or positions. Accounting lives in
:mod:`mm_agent.exchange.exchange`.
"""

from __future__ import annotations

from bisect import bisect_left, insort
from dataclasses import dataclass

from ..core.types import Level, Order, Side


@dataclass(slots=True)
class Match:
    resting: Order
    qty: int
    price: int


class LimitOrderBook:
    __slots__ = ("_levels", "_prices", "_level_qty", "orders")

    def __init__(self) -> None:
        # index 0 -> BUY side, index 1 -> SELL side
        self._levels: tuple[dict[int, dict[int, Order]], dict[int, dict[int, Order]]] = ({}, {})
        self._prices: tuple[list[int], list[int]] = ([], [])
        self._level_qty: tuple[dict[int, int], dict[int, int]] = ({}, {})
        self.orders: dict[int, Order] = {}

    # ------------------------------------------------------------------ queries
    @staticmethod
    def _idx(side: Side) -> int:
        return 0 if side is Side.BUY else 1

    def best_bid(self) -> int | None:
        p = self._prices[0]
        return p[-1] if p else None

    def best_ask(self) -> int | None:
        p = self._prices[1]
        return p[0] if p else None

    def best(self, side: Side) -> int | None:
        return self.best_bid() if side is Side.BUY else self.best_ask()

    def depth(self, side: Side, n: int) -> tuple[Level, ...]:
        """Top ``n`` aggregated levels, best first."""
        i = self._idx(side)
        prices = self._prices[i]
        lq = self._level_qty[i]
        if side is Side.BUY:
            sel = prices[-1 : -n - 1 : -1] if n else []
        else:
            sel = prices[:n]
        return tuple(Level(p, lq[p]) for p in sel)

    def level_orders(self, side: Side, price: int) -> list[Order]:
        lvl = self._levels[self._idx(side)].get(price)
        return list(lvl.values()) if lvl else []

    def total_qty(self, side: Side) -> int:
        return sum(self._level_qty[self._idx(side)].values())

    def __len__(self) -> int:
        return len(self.orders)

    def __contains__(self, order_id: int) -> bool:
        return order_id in self.orders

    # ------------------------------------------------------------------ mutation
    def add(self, order: Order) -> None:
        """Rest an order. The caller guarantees it does not cross (matching ran first)."""
        if order.remaining <= 0:
            raise ValueError("cannot rest an order with non-positive remaining qty")
        if order.order_id in self.orders:
            raise ValueError(f"duplicate order id {order.order_id}")
        i = self._idx(order.side)
        levels = self._levels[i]
        lvl = levels.get(order.price)
        if lvl is None:
            lvl = {}
            levels[order.price] = lvl
            insort(self._prices[i], order.price)
            self._level_qty[i][order.price] = 0
        lvl[order.order_id] = order
        self._level_qty[i][order.price] += order.remaining
        self.orders[order.order_id] = order

    def cancel(self, order_id: int) -> Order | None:
        order = self.orders.pop(order_id, None)
        if order is None:
            return None
        i = self._idx(order.side)
        lvl = self._levels[i][order.price]
        del lvl[order_id]
        self._level_qty[i][order.price] -= order.remaining
        if not lvl:
            self._drop_level(i, order.price)
        return order

    def _drop_level(self, i: int, price: int) -> None:
        del self._levels[i][price]
        del self._level_qty[i][price]
        prices = self._prices[i]
        del prices[bisect_left(prices, price)]

    def match(
        self, side: Side, limit_price: int | None, qty: int, owner: str
    ) -> tuple[list[Match], int, bool]:
        """Match an incoming order against the opposite side.

        Returns ``(matches, unfilled_qty, stp_triggered)``. Execution happens at the
        *resting* order's price. Self-trade prevention uses cancel-newest: matching
        stops as soon as the next resting order belongs to the incoming owner, and
        the caller must not rest the remainder.
        """
        if qty <= 0:
            return [], 0, False
        opp = 1 - self._idx(side)
        prices = self._prices[opp]
        levels = self._levels[opp]
        lq = self._level_qty[opp]
        matches: list[Match] = []
        remaining = qty
        stp = False
        while remaining > 0 and prices:
            best = prices[0] if side is Side.BUY else prices[-1]
            if limit_price is not None:
                if side is Side.BUY and best > limit_price:
                    break
                if side is Side.SELL and best < limit_price:
                    break
            lvl = levels[best]
            while remaining > 0 and lvl:
                oid = next(iter(lvl))
                resting = lvl[oid]
                if resting.owner == owner:
                    stp = True
                    break
                q = resting.remaining if resting.remaining < remaining else remaining
                resting.remaining -= q
                remaining -= q
                lq[best] -= q
                matches.append(Match(resting, q, best))
                if resting.remaining == 0:
                    del lvl[oid]
                    del self.orders[oid]
            if not lvl:
                self._drop_level(opp, best)
            if stp:
                break
        return matches, remaining, stp

    # ------------------------------------------------------------------ invariants
    def check_invariants(self) -> None:
        """Raise AssertionError if any structural invariant is broken (used by tests)."""
        bb, ba = self.best_bid(), self.best_ask()
        assert bb is None or ba is None or bb < ba, f"crossed book {bb} >= {ba}"
        seen = 0
        for i in (0, 1):
            prices = self._prices[i]
            assert prices == sorted(set(prices)), "price index unsorted / duplicated"
            assert set(prices) == set(self._levels[i]) == set(self._level_qty[i])
            for p, lvl in self._levels[i].items():
                assert lvl, "empty level retained"
                assert self._level_qty[i][p] == sum(o.remaining for o in lvl.values())
                last_seq = -1
                for o in lvl.values():
                    assert o.price == p and o.remaining > 0
                    assert 0 < o.remaining <= o.qty
                    assert o.seq > last_seq, "time priority violated within level"
                    last_seq = o.seq
                    assert self.orders.get(o.order_id) is o
                    seen += 1
        assert seen == len(self.orders), "order index out of sync with levels"
