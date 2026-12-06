"""Adversarial behaviour tests: the agent's defences must work, measured on held-out seeds.

These are statistical claims, so they are written as *paired* comparisons over several
seeds, which is how the README reports them. They are not single-seed point checks.
"""

from mm_agent.agent import AdaptiveMarketMaker, RiskConfig
from mm_agent.agent.config import MMConfig
from mm_agent.analytics.stats import compare
from mm_agent.core.types import Fill, Level, MarketView, OwnOrder, Side
from mm_agent.sim import Simulator, build
from mm_agent.sim.runner import Task, run_task

SEEDS = range(50_000, 50_006)
STEPS = 1500


def _pnls(scenario, kind):
    return [run_task(Task(scenario, s, STEPS, kind))[0]["pnl"] for s in SEEDS]


def test_beats_naive_under_toxic_flow():
    c = compare(_pnls("toxic", "adaptive"), _pnls("toxic", "naive"))
    assert c["mean_diff"] > 0 and c["win_rate"] >= 0.8


def test_beats_naive_in_trend_with_momentum_chasers():
    c = compare(_pnls("trending", "adaptive"), _pnls("trending", "naive"))
    assert c["significant"] and c["mean_diff"] > 0


def test_flash_crash_loss_bounded_and_limits_held():
    for s in SEEDS:
        r = run_task(Task("flash_crash", s, STEPS, "adaptive"))[0]
        assert r["max_abs_position"] <= r["position_limit"]
        assert r["max_drawdown"] < 5_000  # a small fraction of the kill-switch threshold


def test_shock_detector_pulls_quotes_after_jump():
    """Right after a detected jump, the agent must have no quote on the side the jump makes stale."""
    mm = AdaptiveMarketMaker(cfg=MMConfig(shock_pull_ticks=2, shock_cooldown=8))
    base = dict(trades=(), fills=(), position=0, cash=0)
    for t in range(1, 40):  # calm warm-up
        mm.on_step(MarketView(t, (Level(9_999, 10),), (Level(10_001, 10),), open_orders=(), **base))
    acts = mm.on_step(MarketView(40, (Level(10_079, 10),), (Level(10_081, 10),), open_orders=(), **base))
    assert not any(getattr(a, "qty", 0) for a in acts), "should not quote in the pull window"


def test_spoofed_book_moves_quotes_less_with_robust_microprice():
    def fair_shift(cfg):
        mm = AdaptiveMarketMaker(cfg=cfg)
        honest = MarketView(1, (Level(9_999, 10), Level(9_998, 10)), (Level(10_001, 10), Level(10_002, 10)),
                            (), (), (), 0, 0)
        spoof = MarketView(2, (Level(9_999, 10), Level(9_998, 5_000)), (Level(10_001, 10), Level(10_002, 10)),
                           (), (), (), 0, 0)
        mm.on_step(honest)
        r0 = mm.last_quotes.reservation
        mm.on_step(spoof)
        return mm.last_quotes.reservation - r0

    robust = fair_shift(MMConfig(use_alpha=False))
    naive_l3 = fair_shift(MMConfig(use_alpha=False, micro_level_cap=10**9))
    assert abs(robust) < abs(naive_l3)


def test_kill_switch_then_inventory_only_shrinks():
    """Force the kill switch early; after it latches, |q| must never grow (I6)."""
    mm = AdaptiveMarketMaker(risk=RiskConfig(max_drawdown=15.0, max_loss=1e9))
    res = Simulator(build("toxic", 60_001, 2000), [mm]).run()
    t0 = mm.risk.trigger_tick
    assert t0 is not None, "kill switch should trigger with a tiny drawdown budget"
    pos = res.traces[mm.name].position[t0 - 1:]
    for a, b in zip(pos, pos[1:]):
        assert abs(b) <= abs(a)
        assert a == 0 or b == 0 or (a > 0) == (b > 0)  # never flips sign


def test_adverse_fills_widen_that_side():
    mm = AdaptiveMarketMaker(cfg=MMConfig(markout_horizon=1, use_alpha=False))
    book = dict(bids=(Level(9_995, 10),), asks=(Level(10_005, 10),), trades=(), cash=0)
    mm.on_step(MarketView(1, open_orders=(), fills=(), position=0, **book))
    hb0, ha0 = mm.last_quotes.half_spread_bid, mm.last_quotes.half_spread_ask
    # we keep buying and the market keeps falling: toxic sellers hitting our bid
    pos = 0
    for t in range(2, 30):
        pos += 3
        fills = (Fill(t, t, "adaptive", Side.BUY, 10_000 - t, 3, False),)
        mid_book = dict(bids=(Level(9_995 - 2 * t, 10),), asks=(Level(10_005 - 2 * t, 10),), trades=(), cash=0)
        mm.on_step(MarketView(t, open_orders=(OwnOrder(999, Side.BUY, 1, 1),), fills=fills, position=pos, **mid_book))
    assert mm.last_quotes.half_spread_bid - hb0 > mm.last_quotes.half_spread_ask - ha0
