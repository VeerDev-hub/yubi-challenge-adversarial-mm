"""Unit tests for matching semantics: price-time priority, partial fills, STP, post-only, IOC."""

import pytest

from mm_agent.core.types import CancelAll, NewOrder, Side, TimeInForce
from mm_agent.exchange import Exchange, LimitOrderBook


def test_empty_book_queries():
    b = LimitOrderBook()
    assert b.best_bid() is None and b.best_ask() is None
    assert b.depth(Side.BUY, 5) == () and b.depth(Side.SELL, 5) == ()
    assert b.match(Side.BUY, 100, 5, "x") == ([], 5, False)


def test_price_priority_then_time_priority():
    ex = Exchange()
    a1 = ex.submit("a", NewOrder(Side.SELL, 101, 5)).order_id
    a2 = ex.submit("b", NewOrder(Side.SELL, 100, 5)).order_id  # better price
    a3 = ex.submit("c", NewOrder(Side.SELL, 100, 5)).order_id  # same price, later
    ack = ex.submit("t", NewOrder(Side.BUY, 101, 12, TimeInForce.IOC))
    filled = [(f.order_id, f.qty, f.price) for f in ack.fills]
    # the incoming side's fills reference the incoming id, so check the resting side instead
    assert [f.price for f in ack.fills] == [100, 100, 101]
    assert [f.qty for f in ack.fills] == [5, 5, 2]
    assert ex.book.orders[a1].remaining == 3
    assert a2 not in ex.book and a3 not in ex.book
    rest_fills = ex.drain_fills("b") + ex.drain_fills("c")
    assert [f.order_id for f in rest_fills] == [a2, a3]
    assert filled  # sanity


def test_execution_at_resting_price():
    ex = Exchange()
    ex.submit("m", NewOrder(Side.BUY, 99, 3))
    ack = ex.submit("t", NewOrder(Side.SELL, 90, 3))
    assert all(f.price == 99 for f in ack.fills)
    assert ex.cash["m"] == -297 and ex.cash["t"] == 297


def test_partial_fill_rests_remainder():
    ex = Exchange()
    ex.submit("m", NewOrder(Side.SELL, 100, 2))
    ack = ex.submit("t", NewOrder(Side.BUY, 100, 5))
    assert ack.resting == 3
    assert ex.book.best_bid() == 100 and ex.book.best_ask() is None


def test_ioc_never_rests():
    ex = Exchange()
    ack = ex.submit("t", NewOrder(Side.BUY, 100, 5, TimeInForce.IOC))
    assert ack.accepted and ack.resting == 0 and len(ex.book) == 0


def test_post_only_rejects_crossing():
    ex = Exchange()
    ex.submit("m", NewOrder(Side.SELL, 100, 2))
    ack = ex.submit("p", NewOrder(Side.BUY, 100, 1, post_only=True))
    assert not ack.accepted and ack.reason == "post_only_would_cross"
    assert ex.position["p"] == 0


def test_self_trade_prevention_cancel_newest():
    ex = Exchange()
    ex.submit("m", NewOrder(Side.SELL, 100, 2))
    ack = ex.submit("m", NewOrder(Side.BUY, 101, 2))
    assert ack.reason == "stp_cancel_newest" and ack.fills == () and ack.resting == 0
    assert ex.position["m"] == 0
    ex.check_invariants()


def test_stp_after_partial_matches_against_others():
    ex = Exchange()
    ex.submit("o", NewOrder(Side.SELL, 100, 1))
    ex.submit("m", NewOrder(Side.SELL, 100, 1))
    ack = ex.submit("m", NewOrder(Side.BUY, 100, 5))
    assert sum(f.qty for f in ack.fills) == 1 and ack.resting == 0
    assert ex.position["m"] == 1


@pytest.mark.parametrize("price,qty,reason", [
    (0, 1, "price_out_of_range"),
    (-5, 1, "price_out_of_range"),
    (100, 0, "non_positive_qty"),
    (100, -3, "non_positive_qty"),
    (100.5, 1, "price_not_integer_ticks"),
    (100, 1.0, "qty_not_integer_lots"),
    (True, 1, "price_not_integer_ticks"),
])
def test_validation_rejects(price, qty, reason):
    ex = Exchange()
    ack = ex.submit("x", NewOrder(Side.BUY, price, qty))
    assert not ack.accepted and ack.reason == reason
    assert len(ex.book) == 0


def test_cancel_only_own_orders():
    ex = Exchange()
    oid = ex.submit("a", NewOrder(Side.BUY, 99, 1)).order_id
    assert not ex.cancel("b", oid)
    assert oid in ex.book
    assert ex.cancel("a", oid)
    assert not ex.cancel("a", oid)  # double cancel is a no-op


def test_cancel_all_and_depth_aggregation():
    ex = Exchange()
    for p in (98, 99, 99, 97):
        ex.submit("a", NewOrder(Side.BUY, p, 2))
    ex.submit("b", NewOrder(Side.BUY, 99, 1))
    assert [(l.price, l.qty) for l in ex.book.depth(Side.BUY, 2)] == [(99, 5), (98, 2)]
    ex.process("a", [CancelAll()])
    assert [(l.price, l.qty) for l in ex.book.depth(Side.BUY, 5)] == [(99, 1)]
    ex.check_invariants()


def test_view_drains_fills_and_trades_once():
    ex = Exchange()
    ex.submit("m", NewOrder(Side.SELL, 100, 2))
    ex.submit("t", NewOrder(Side.BUY, 100, 2))
    v1 = ex.view("m")
    assert len(v1.fills) == 1 and len(v1.trades) == 1 and v1.position == -2
    v2 = ex.view("m")
    assert v2.fills == () and v2.trades == ()
