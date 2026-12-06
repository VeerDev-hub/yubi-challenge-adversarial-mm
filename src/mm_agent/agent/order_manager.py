"""Diff target quotes against live orders and emit the minimal set of messages.

The order manager keeps a resting order when its price is unchanged and its size is
still within tolerance of the target. Re-quoting needlessly would send the order to
the back of the queue (it loses time priority) and would cost message budget.
Cancels are always emitted before new orders, so own quotes cannot cross even for a
moment.
"""

from __future__ import annotations

from ..core.types import Action, CancelOrder, NewOrder, OwnOrder, Side


def diff_side(
    side: Side,
    target_px: int | None,
    target_sz: int,
    live: list[OwnOrder],
    size_tol: float,
) -> tuple[list[Action], list[Action]]:
    """Return ``(cancels, news)`` for one side."""
    cancels: list[Action] = []
    news: list[Action] = []
    if target_px is None or target_sz <= 0:
        cancels.extend(CancelOrder(o.order_id) for o in live)
        return cancels, news
    keep: OwnOrder | None = None
    for o in live:
        ok = (
            keep is None
            and o.price == target_px
            and o.remaining <= target_sz
            and o.remaining >= max(1, int(target_sz * (1.0 - size_tol)))
        )
        if ok:
            keep = o
        else:
            cancels.append(CancelOrder(o.order_id))
    if keep is None:
        news.append(NewOrder(side, target_px, target_sz, post_only=True, tag=side.name.lower()))
    return cancels, news


def reconcile(
    open_orders: tuple[OwnOrder, ...],
    bid: tuple[int | None, int],
    ask: tuple[int | None, int],
    size_tol: float = 0.5,
) -> list[Action]:
    bids = [o for o in open_orders if o.side is Side.BUY]
    asks = [o for o in open_orders if o.side is Side.SELL]
    cb, nb = diff_side(Side.BUY, bid[0], bid[1], bids, size_tol)
    ca, na = diff_side(Side.SELL, ask[0], ask[1], asks, size_tol)
    return cb + ca + nb + na
