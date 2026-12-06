"""Property-based proofs of the risk-gate invariants (I1-I7).

The strongest test here is ``test_inventory_cap_under_adversarial_fills``. Over many
decision rounds, an adversary chooses *which* resting orders fill and by *how much*
(any subset, any partial size), and the strategy submits arbitrary order lists. The
inventory cap must hold after every fill, whatever the adversary does.
"""

import math

from hypothesis import given
from hypothesis import strategies as st

from mm_agent.agent.config import RiskConfig
from mm_agent.agent.risk import RiskManager
from mm_agent.core.types import CancelAll, CancelOrder, MarketView, NewOrder, OwnOrder, Side

CFG = RiskConfig(max_position=30, max_order_size=10, max_open_orders_per_side=3,
                 price_collar_ticks=50, max_messages_per_tick=6, max_drawdown=1e9, max_loss=1e9)
REF = 1000.0


def view(position: int, open_orders=(), cash: int = 0) -> MarketView:
    return MarketView(tick=1, bids=(), asks=(), trades=(), fills=(), open_orders=tuple(open_orders),
                      position=position, cash=cash)


new_orders = st.builds(
    NewOrder,
    side=st.sampled_from([Side.BUY, Side.SELL]),
    price=st.integers(900, 1100),
    qty=st.integers(-5, 40),
    post_only=st.booleans(),
)


def apply(decision, open_: dict[int, OwnOrder], next_id: list[int]) -> None:
    """Shadow exchange: apply approved actions to the open-order map."""
    for a in decision.approved:
        if isinstance(a, CancelAll):
            open_.clear()
        elif isinstance(a, CancelOrder):
            open_.pop(a.order_id, None)
        elif isinstance(a, NewOrder):
            next_id[0] += 1
            open_[next_id[0]] = OwnOrder(next_id[0], a.side, a.price, a.qty)


def worst_case_ok(q: int, open_: dict[int, OwnOrder], Q: int) -> bool:
    ob = sum(o.remaining for o in open_.values() if o.side is Side.BUY)
    oa = sum(o.remaining for o in open_.values() if o.side is Side.SELL)
    return q + ob <= Q and q - oa >= -Q


@given(rounds=st.lists(
    st.tuples(
        st.lists(new_orders, max_size=8),
        st.booleans(),  # cancel-all first?
        st.lists(st.tuples(st.integers(0, 50), st.floats(0, 1)), max_size=6),  # adversary's fills
    ), min_size=1, max_size=25))
def test_inventory_cap_under_adversarial_fills(rounds):
    rm = RiskManager(CFG)
    q, open_, nid = 0, {}, [0]
    for orders, cancel_first, fills in rounds:
        acts = ([CancelAll()] if cancel_first else []) + orders
        dec = rm.check(view(q, open_.values()), acts, REF)
        apply(dec, open_, nid)
        assert worst_case_ok(q, open_, CFG.max_position)  # I1 (worst case)
        # adversary fills any orders by any amount
        for idx, frac in fills:
            if not open_:
                break
            oid = sorted(open_)[idx % len(open_)]
            o = open_[oid]
            fq = max(1, int(o.remaining * frac))
            q += int(o.side) * fq
            assert abs(q) <= CFG.max_position  # I1 (realised)
            rem = o.remaining - fq
            if rem:
                open_[oid] = OwnOrder(oid, o.side, o.price, rem)
            else:
                del open_[oid]


@given(q=st.integers(-30, 30), orders=st.lists(new_orders, max_size=12))
def test_every_approved_order_is_safe(q, orders):
    rm = RiskManager(CFG)
    dec = rm.check(view(q), orders, REF)
    bids = [a for a in dec.approved if isinstance(a, NewOrder) and a.side is Side.BUY]
    asks = [a for a in dec.approved if isinstance(a, NewOrder) and a.side is Side.SELL]
    for a in bids + asks:
        assert a.post_only  # I3
        assert 1 <= a.qty <= CFG.max_order_size  # I5
        assert a.price >= 1 and abs(a.price - REF) <= CFG.price_collar_ticks  # I4
    if bids and asks:
        assert max(b.price for b in bids) < min(a.price for a in asks)  # I2: never self-cross
    assert len(bids) <= CFG.max_open_orders_per_side and len(asks) <= CFG.max_open_orders_per_side
    assert len(dec.approved) <= CFG.max_messages_per_tick  # I5 throttle
    assert len(dec.approved) + len(dec.rejected) == len(orders)


@given(q=st.integers(-30, 30), orders=st.lists(new_orders, max_size=8),
       bad=st.sampled_from([None, math.nan, math.inf, -math.inf]))
def test_fail_closed_on_bad_reference(q, orders, bad):
    rm = RiskManager(CFG)
    dec = rm.check(view(q), orders, bad)
    assert not any(isinstance(a, NewOrder) for a in dec.approved)  # I7


def test_fail_closed_on_non_finite_equity():
    rm = RiskManager(CFG)
    rm.update_equity(float("nan"), 1)
    dec = rm.check(view(0), [NewOrder(Side.BUY, 1000, 1, post_only=True)], REF)
    assert dec.approved == []


def test_cancels_always_pass_even_when_throttled():
    rm = RiskManager(RiskConfig(max_messages_per_tick=1))
    opens = [OwnOrder(i, Side.BUY, 990 - i, 1) for i in range(1, 4)]
    acts = [CancelOrder(1), CancelOrder(2), CancelOrder(3), NewOrder(Side.BUY, 990, 1, post_only=True)]
    dec = rm.check(view(0, opens), acts, REF)
    assert [a for a in dec.approved if isinstance(a, CancelOrder)] == acts[:3]
    assert dec.rejected and dec.rejected[0][1] == "throttle"


def test_unknown_cancel_is_dropped_not_forwarded():
    rm = RiskManager(CFG)
    dec = rm.check(view(0), [CancelOrder(999)], REF)
    assert dec.approved == []


def test_kill_switch_latches_on_drawdown():
    rm = RiskManager(RiskConfig(max_drawdown=100, max_loss=1e9))
    rm.update_equity(50, 1)
    rm.update_equity(-60, 2)  # drawdown 110 > 100
    assert rm.halted and rm.trigger_reason == "max_drawdown" and rm.trigger_tick == 2
    rm.update_equity(10_000, 3)
    assert rm.halted  # latched


def test_kill_switch_latches_on_max_loss():
    rm = RiskManager(RiskConfig(max_drawdown=1e9, max_loss=100))
    rm.update_equity(-101, 5)
    assert rm.halted and rm.trigger_reason == "max_loss"


@given(q=st.integers(-30, 30),
       opens=st.lists(st.tuples(st.sampled_from([Side.BUY, Side.SELL]), st.integers(1, 10)), max_size=4),
       orders=st.lists(new_orders, max_size=8),
       fills=st.lists(st.floats(0, 1), max_size=6))
def test_reduce_only_never_increases_exposure(q, opens, orders, fills):
    """I6: once halted, whatever fills, |q| never grows and never flips sign."""
    rm = RiskManager(RiskConfig(max_position=30, max_order_size=10, max_drawdown=0, max_loss=1e9))
    rm.update_equity(-1, 1)  # trigger
    assert rm.halted
    open_ = {i + 1: OwnOrder(i + 1, s, 1000 + (5 if s is Side.SELL else -5), r) for i, (s, r) in enumerate(opens)}
    dec = rm.check(view(q, open_.values()), orders, REF)
    nid = [100]
    apply(dec, open_, nid)
    ob = sum(o.remaining for o in open_.values() if o.side is Side.BUY)
    oa = sum(o.remaining for o in open_.values() if o.side is Side.SELL)
    # worst case in either direction keeps |q| bounded by its current value, same sign
    if q >= 0:
        assert ob == 0 and oa <= q
    if q <= 0:
        assert oa == 0 and ob <= -q
    for o in dec.approved:
        if isinstance(o, NewOrder):
            assert (o.side is Side.SELL and q > 0) or (o.side is Side.BUY and q < 0)
