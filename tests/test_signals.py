"""Unit and property tests of the online signal estimators."""

import math

from hypothesis import given
from hypothesis import strategies as st

from mm_agent.agent.signals import (
    ArrivalDecay,
    EwmaVariance,
    FlowImbalance,
    MarkoutTracker,
    ShockDetector,
    Vpin,
    ewma_alpha,
    robust_microprice,
)
from mm_agent.agent.toxicity import ToxicityModel
from mm_agent.core.types import Fill, Level, MarketView, Side, Trade


def mv(bids, asks):
    return MarketView(1, tuple(Level(p, q) for p, q in bids), tuple(Level(p, q) for p, q in asks), (), (), (), 0, 0)


def tr(price, qty, side, tick=1):
    return Trade(tick, price, qty, side, "b", "s")


trades_st = st.lists(st.builds(tr, st.integers(90, 110), st.integers(1, 50), st.sampled_from([Side.BUY, Side.SELL])), max_size=20)


def test_ewma_alpha_halflife():
    a = ewma_alpha(10)
    assert math.isclose((1 - a) ** 10, 0.5)
    assert ewma_alpha(0) == 1.0


def test_ewma_variance_converges_and_floors():
    v = EwmaVariance(halflife=5, prior=0.0, floor=0.1)
    for _ in range(200):
        v.update(2.0)
    assert math.isclose(v.sigma2, 4.0, rel_tol=1e-3)
    v2 = EwmaVariance(5, 0.0, 0.1)
    assert v2.sigma2 == 0.1  # floor
    v2.update(float("nan"))
    assert v2.sigma2 == 0.1  # NaN ignored


def test_microprice_leans_to_heavier_side_and_handles_empty():
    assert robust_microprice(mv([], [(101, 5)]), 3, 25) is None
    assert robust_microprice(mv([(99, 10)], [(101, 10)]), 3, 25) == 100
    assert robust_microprice(mv([(99, 30)], [(101, 5)]), 3, 1000) > 100
    assert robust_microprice(mv([(99, 5)], [(101, 30)]), 3, 1000) < 100


def test_microprice_cap_bounds_spoof_impact():
    honest = mv([(99, 10), (98, 10)], [(101, 10), (102, 10)])
    spoofed = mv([(99, 10), (98, 10_000)], [(101, 10), (102, 10)])
    naive_shift = robust_microprice(spoofed, 3, 10**9) - robust_microprice(honest, 3, 10**9)
    robust_shift = robust_microprice(spoofed, 3, 25) - robust_microprice(honest, 3, 25)
    assert robust_shift < naive_shift
    assert robust_shift < 0.3  # a 10,000-lot fake order moves fair value by < 0.3 tick


@given(trades_st)
def test_flow_imbalance_bounded(trades):
    f = FlowImbalance(5)
    for _ in range(3):
        f.update(tuple(trades))
        assert -1.0 <= f.value <= 1.0


def test_flow_imbalance_sign():
    f = FlowImbalance(5)
    f.update((tr(100, 10, Side.BUY),))
    assert f.value > 0
    f2 = FlowImbalance(5)
    f2.update((tr(100, 10, Side.SELL),))
    assert f2.value < 0
    assert FlowImbalance(5).value == 0.0


@given(st.lists(trades_st, max_size=30))
def test_vpin_in_unit_interval(batches):
    v = Vpin(10, 5)
    for b in batches:
        v.update(tuple(b))
        assert 0.0 <= v.value <= 1.0


def test_vpin_detects_one_sided_flow():
    bal, one = Vpin(10, 5, init_bucket=10), Vpin(10, 5, init_bucket=10)
    for i in range(100):
        bal.update((tr(100, 5, Side.BUY if i % 2 else Side.SELL),))
        one.update((tr(100, 5, Side.BUY),))
    assert one.value > 0.9 and bal.value < 0.3


def test_markout_sign_and_time_decay():
    m = MarkoutTracker(horizon=2, halflife=1, time_halflife=10)
    m.on_fills((Fill(1, 1, "me", Side.BUY, 100, 5, False),))
    m.on_mid(2, 99.0)
    assert m.cost(Side.BUY) == 0.0  # not due yet
    m.on_mid(3, 95.0)  # bought at 100, market at 95 -> adverse 5
    c0 = m.cost(Side.BUY)
    assert c0 > 3 and m.cost(Side.SELL) == 0.0
    for t in range(4, 60):
        m.on_mid(t, 95.0)
    assert m.cost(Side.BUY) < c0 / 8  # decays with time even without fills (no lock-out)


def test_arrival_decay_mle_and_clamp():
    a = ArrivalDecay(halflife=1, prior_k=1.0, k_min=0.1, k_max=3.0)
    for _ in range(50):
        a.update((tr(104, 1, Side.BUY),), 100.0)
    assert math.isclose(a.k, 0.25, rel_tol=1e-3)
    a.update((tr(100, 1, Side.BUY),), 100.0)
    assert a.k <= 3.0
    a.update((tr(100, 1, Side.BUY),), None)  # no reference: ignored


def test_shock_detector_jump_and_sweep():
    s = ShockDetector(z=5, sweep_ticks=4, cooldown=3)
    assert not s.update(1.0, 1.0, ())
    assert s.update(6.0, 1.0, ())
    assert s.active and s.intensity == 1.0
    for _ in range(3):
        s.update(0, 1.0, ())
    assert not s.active
    sweep = (tr(100, 5, Side.BUY), tr(102, 5, Side.BUY), tr(104, 5, Side.BUY))
    assert s.update(0, 1.0, sweep)
    # ordinary two-sided flow across prices is NOT a sweep
    mixed = (tr(100, 5, Side.BUY), tr(104, 5, Side.SELL))
    s2 = ShockDetector(5, 4, 3)
    assert not s2.update(0, 1.0, mixed)


@given(st.floats(0, 1), st.floats(-5, 20), st.floats(0.01, 10), st.floats(-1, 1))
def test_toxicity_in_unit_interval(vpin, mo, sigma, ofi):
    t = ToxicityModel(-3, 1.2, 1.5, 2.0)
    for _ in range(3):
        assert 0.0 <= t.score(vpin, mo, sigma, ofi) <= 1.0


def test_toxicity_monotone_in_markout():
    a = ToxicityModel(-3, 1.2, 1.5, 2.0).score(0.3, 0.0, 1.0, 0.0)
    b = ToxicityModel(-3, 1.2, 1.5, 2.0).score(0.3, 3.0, 1.0, 0.0)
    assert b > a


def test_shock_detector_classifies_jump_vs_sweep():
    s = ShockDetector(z=5, sweep_ticks=4, cooldown=3)
    s.update(10.0, 1.0, ())
    assert s.last_kind == "jump"
    sweep = (tr(100, 5, Side.SELL), tr(96, 5, Side.SELL))
    s.update(0.0, 1.0, sweep)
    assert s.last_kind == "sweep"
