"""Edge cases: empty or one-sided books, degenerate prices, malformed live input, reports."""

import io
import json
import math

import pytest

from mm_agent.agent import AdaptiveMarketMaker, NaiveMarketMaker
from mm_agent.core.types import CancelAll, Level, MarketView, NewOrder, OwnOrder, Side
from mm_agent.live.adapter import encode, parse_view, serve


def view(t=1, bids=(), asks=(), position=0, open_orders=(), cash=0):
    return MarketView(t, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks), (), (),
                      tuple(open_orders), position, cash)


@pytest.mark.parametrize("mm", [AdaptiveMarketMaker, NaiveMarketMaker])
def test_empty_book_no_reference_no_orders(mm):
    assert mm().on_step(view()) == []


def test_empty_book_with_resting_orders_cancels_all():
    acts = AdaptiveMarketMaker().on_step(view(open_orders=[OwnOrder(1, Side.BUY, 100, 1)]))
    assert acts == [CancelAll()]


def test_book_disappears_after_warmup_uses_last_reference():
    mm = AdaptiveMarketMaker()
    mm.on_step(view(1, [(9_999, 5)], [(10_001, 5)]))
    acts = mm.on_step(view(2))  # liquidity vanished
    news = [a for a in acts if isinstance(a, NewOrder)]
    assert news and all(abs(a.price - 10_000) < 200 for a in news)


def test_one_sided_book_still_safe():
    mm = AdaptiveMarketMaker()
    for t in range(1, 5):
        acts = mm.on_step(view(t, [(9_999, 5)], []))
    for a in acts:
        if isinstance(a, NewOrder):
            assert a.post_only and a.price >= 1


def test_price_near_zero_never_quotes_non_positive():
    mm = AdaptiveMarketMaker()
    for t in range(1, 20):
        acts = mm.on_step(view(t, [(1, 5)], [(3, 5)]))
        for a in acts:
            if isinstance(a, NewOrder):
                assert a.price >= 1


def test_one_tick_wide_market_does_not_cross():
    mm = AdaptiveMarketMaker()
    for t in range(1, 10):
        acts = mm.on_step(view(t, [(10_000, 50)], [(10_001, 50)]))
        bids = [a.price for a in acts if isinstance(a, NewOrder) and a.side is Side.BUY]
        asks = [a.price for a in acts if isinstance(a, NewOrder) and a.side is Side.SELL]
        assert all(b < 10_001 for b in bids) and all(a > 10_000 for a in asks)


def test_at_position_limit_only_reducing_orders():
    mm = AdaptiveMarketMaker()
    lim = mm.risk.cfg.max_position
    acts = mm.on_step(view(1, [(9_999, 5)], [(10_001, 5)], position=lim))
    assert not any(isinstance(a, NewOrder) and a.side is Side.BUY for a in acts)
    assert any(isinstance(a, NewOrder) and a.side is Side.SELL for a in acts)


# ----------------------------------------------------------------------------- live adapter


def test_live_adapter_roundtrip_and_errors():
    lines = [
        json.dumps({"tick": 1, "bids": [[9999, 5]], "asks": [[10001, 5]], "position": 0, "cash": 0}),
        "not json",
        json.dumps({"tick": 2, "bids": [[9999, 5], [10000, 1]], "asks": []}),  # bids not descending
        json.dumps({"tick": 3, "bids": [[9999.5, 5]], "asks": []}),  # non-integer price
        json.dumps({"tick": 4, "bids": [[9999, 5]], "asks": [[10001, 5]],
                    "trades": [{"price": 10001, "qty": 2, "aggressor": "BUY"}],
                    "fills": [{"order_id": 1, "side": "SELL", "price": 10001, "qty": 2}], "position": -2, "cash": 20002}),
        "",
    ]
    out = io.StringIO()
    n = serve(io.StringIO("\n".join(lines)), out)
    res = [json.loads(l) for l in out.getvalue().splitlines()]
    assert n == 2 and len(res) == 5
    assert isinstance(res[0], list) and all(a["post_only"] for a in res[0] if a["type"] == "new")
    assert all("error" in r for r in res[1:4])
    assert isinstance(res[4], list)


def test_parse_view_and_encode():
    v = parse_view({"tick": 5, "bids": [[10, 1]], "asks": [[12, 1]], "open_orders": [
        {"order_id": 3, "side": "B", "price": 10, "remaining": 1}]})
    assert v.mid == 11 and v.open_orders[0].side is Side.BUY
    assert encode([CancelAll()]) == [{"type": "cancel_all"}]
    with pytest.raises(ValueError):
        parse_view({"tick": 1, "bids": [[10, 1]], "asks": [], "fills": [{"side": "X", "price": 1, "qty": 1}]})


# ----------------------------------------------------------------------------- analytics


def test_metrics_helpers():
    from mm_agent.analytics.metrics import max_drawdown, percentile, sharpe
    from mm_agent.analytics.stats import bootstrap_ci, compare

    assert max_drawdown([0, 10, 5, 12, 2]) == 10
    assert percentile([1, 2, 3, 4], 50) == 2.5 and math.isnan(percentile([], 50))
    assert sharpe([0, 1, 2, 3]) == 0.0  # zero variance
    lo, hi = bootstrap_ci([1.0] * 10)
    assert lo == hi == 1.0
    c = compare([2, 3, 4], [1, 1, 1])
    assert c["mean_diff"] == 2 and c["win_rate"] == 1.0 and c["significant"]
    with pytest.raises(ValueError):
        compare([1], [1, 2])


def test_small_evaluation_writes_reports(tmp_path):
    from mm_agent.analytics.report import write_all
    from mm_agent.evaluate import evaluate

    s = evaluate(seeds=2, steps=300, workers=1, stress_steps=200, scenarios=["toxic", "flash_crash"], log=lambda *_: None)
    assert s["invariants"]["violations"] == 0
    paths = write_all(s, tmp_path)
    assert json.loads(paths["json"].read_text(encoding="utf-8"))["invariants"]["violations"] == 0
    h = paths["html"].read_text(encoding="utf-8")
    assert h.startswith("<!DOCTYPE html>") and "<svg" in h and "Table view" in h
    assert "Paired comparisons" in paths["md"].read_text(encoding="utf-8")
