"""Order-manager diffing: queue priority is preserved, and stale orders are always cancelled."""

from mm_agent.agent.order_manager import reconcile, reconcile_levels
from mm_agent.core.types import CancelOrder, NewOrder, OwnOrder, Side


def test_keeps_matching_order_to_preserve_queue_priority():
    live = (OwnOrder(1, Side.BUY, 99, 5), OwnOrder(2, Side.SELL, 101, 5))
    assert reconcile(live, (99, 5), (101, 5)) == []


def test_reprices_and_cancels_before_new():
    live = (OwnOrder(1, Side.BUY, 99, 5),)
    acts = reconcile(live, (100, 5), (102, 5))
    assert acts[0] == CancelOrder(1)
    assert all(isinstance(a, NewOrder) and a.post_only for a in acts[1:])


def test_partially_filled_order_kept_within_tolerance_else_refreshed():
    assert reconcile((OwnOrder(1, Side.BUY, 99, 3),), (99, 5), (None, 0), size_tol=0.5) == []
    acts = reconcile((OwnOrder(1, Side.BUY, 99, 1),), (99, 5), (None, 0), size_tol=0.5)
    assert acts[0] == CancelOrder(1) and isinstance(acts[1], NewOrder)


def test_no_target_cancels_side():
    acts = reconcile((OwnOrder(1, Side.SELL, 101, 5),), (None, 0), (None, 0))
    assert acts == [CancelOrder(1)]


def test_ladder_diff_keeps_matched_levels_only():
    live = (OwnOrder(1, Side.BUY, 99, 5), OwnOrder(2, Side.BUY, 97, 5), OwnOrder(3, Side.BUY, 90, 5))
    acts = reconcile_levels(live, [(99, 5), (96, 5)], [])
    cancels = {a.order_id for a in acts if isinstance(a, CancelOrder)}
    news = [(a.price, a.qty) for a in acts if isinstance(a, NewOrder)]
    assert cancels == {2, 3} and news == [(96, 5)]
    # cancels strictly precede new orders
    kinds = [isinstance(a, CancelOrder) for a in acts]
    assert kinds == sorted(kinds, reverse=True)
