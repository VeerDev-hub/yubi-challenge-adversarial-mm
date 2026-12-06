"""Stateful property test of the matching engine (invariants E1-E4).

Hypothesis generates random interleavings of limit, IOC and post-only orders and
cancels across several owners. After every step it checks the engine against an
independent shadow model:

* E1: the book is never crossed.
* E2: no order is ever filled beyond its size; cancelled or filled orders never fill
  again (no double fills).
* E3: the cash and position ledgers are exactly zero-sum, and they equal the sum of
  the reported fills.
* Every fill reported to a resting owner refers to an order that was live at that moment.
"""

from collections import defaultdict

from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from mm_agent.core.types import NewOrder, Side, TimeInForce
from mm_agent.exchange import Exchange

OWNERS = ["a", "b", "c", "d"]


class ExchangeMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.ex = Exchange()
        self.size: dict[int, int] = {}  # order id -> original qty
        self.filled: defaultdict[int, int] = defaultdict(int)
        self.dead: set[int] = set()  # cancelled or fully filled
        self.fill_cash: defaultdict[str, int] = defaultdict(int)
        self.fill_pos: defaultdict[str, int] = defaultdict(int)

    def _record(self, owner: str) -> None:
        for f in self.ex.drain_fills(owner):
            assert f.order_id not in self.dead, f"fill on dead order {f.order_id}"
            self.filled[f.order_id] += f.qty
            assert self.filled[f.order_id] <= self.size[f.order_id], "over-fill"
            if self.filled[f.order_id] == self.size[f.order_id]:
                self.dead.add(f.order_id)
            s = int(f.side)
            self.fill_pos[owner] += s * f.qty
            self.fill_cash[owner] -= s * f.qty * f.price

    def _record_all(self) -> None:
        for o in OWNERS:
            self._record(o)

    @rule(owner=st.sampled_from(OWNERS), side=st.sampled_from([Side.BUY, Side.SELL]),
          price=st.integers(90, 110), qty=st.integers(1, 20),
          tif=st.sampled_from([TimeInForce.GTC, TimeInForce.IOC]), post_only=st.booleans())
    def submit(self, owner, side, price, qty, tif, post_only):
        ack = self.ex.submit(owner, NewOrder(side, price, qty, tif, post_only))
        if ack.accepted:
            self.size[ack.order_id] = qty
        self._record_all()  # record this order's own (aggressor) fills before it can be dead
        if ack.accepted and ack.resting == 0:
            # IOC remainder / STP remainder / fully filled: must never fill again
            self.dead.add(ack.order_id)

    @precondition(lambda self: len(self.ex.book) > 0)
    @rule(data=st.data())
    def cancel(self, data):
        oid = data.draw(st.sampled_from(sorted(self.ex.book.orders)))
        owner = self.ex.book.orders[oid].owner
        assert self.ex.cancel(owner, oid)
        self.dead.add(oid)

    @rule(owner=st.sampled_from(OWNERS))
    def cancel_all(self, owner):
        for o in self.ex.open_orders(owner):
            self.dead.add(o.order_id)
        self.ex.cancel_all(owner)

    @invariant()
    def structural(self):
        self.ex.check_invariants()  # E1, E3 (zero-sum), index consistency, time priority

    @invariant()
    def ledger_matches_fills(self):
        for o in OWNERS:
            assert self.ex.position[o] == self.fill_pos[o]
            assert self.ex.cash[o] == self.fill_cash[o]

    @invariant()
    def resting_orders_consistent(self):
        for oid, order in self.ex.book.orders.items():
            assert oid not in self.dead
            assert order.remaining == self.size[oid] - self.filled[oid]


TestExchangeStateful = ExchangeMachine.TestCase
