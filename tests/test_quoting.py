"""Unit and property tests of the quoting maths (Avellaneda-Stoikov + overlay)."""

import math

from hypothesis import given
from hypothesis import strategies as st

from mm_agent.agent.config import MMConfig
from mm_agent.agent.quoting import QuoteInputs, base_half_spread, compute_quotes, reservation_price

CFG = MMConfig()

inputs = st.builds(
    QuoteInputs,
    fair=st.floats(50, 50_000),
    sigma2=st.floats(0.01, 50),
    k=st.floats(0.05, 3.0),
    q=st.integers(-60, 60),
    max_position=st.just(60),
    tau=st.floats(0, 1),
    as_bid=st.floats(0, 20),
    as_ask=st.floats(0, 20),
    shock=st.floats(0, 1),
    ofi=st.floats(-1, 1),
)


def test_reservation_price_skews_against_inventory():
    assert reservation_price(100, 0, 0.1, 1, 10) == 100
    assert reservation_price(100, 5, 0.1, 1, 10) < 100  # long -> lower quotes, to sell
    assert reservation_price(100, -5, 0.1, 1, 10) > 100


def test_half_spread_limits():
    # gamma -> 0 recovers the risk-neutral monopolist half-spread 1/k
    assert math.isclose(base_half_spread(1e-15, 1, 10, 0.5), 2.0)
    assert math.isclose(base_half_spread(1e-6, 0, 10, 0.5), 2.0, rel_tol=1e-4)
    # monotone in volatility
    assert base_half_spread(0.1, 4, 10, 1) > base_half_spread(0.1, 1, 10, 1)


@given(inputs)
def test_quotes_are_well_formed(x):
    t = compute_quotes(x, CFG)
    if t.bid_px is not None and t.ask_px is not None:
        assert t.bid_px < t.ask_px
    if t.bid_px is not None:
        assert isinstance(t.bid_px, int) and t.bid_px >= 1 and t.bid_sz >= 1
        assert t.bid_px <= math.floor(t.reservation - CFG.min_half_spread)  # never inside min edge
    if t.ask_px is not None:
        assert isinstance(t.ask_px, int) and t.ask_sz >= 1
        assert t.ask_px >= math.ceil(t.reservation + CFG.min_half_spread)
    assert CFG.min_half_spread <= t.half_spread_bid <= CFG.max_half_spread
    assert CFG.min_half_spread <= t.half_spread_ask <= CFG.max_half_spread
    assert 0 <= t.bid_sz <= CFG.base_size and 0 <= t.ask_sz <= CFG.base_size


@given(inputs)
def test_inventory_reducing_side_always_quoted(x):
    t = compute_quotes(x, CFG)
    if x.q > 0:
        assert t.ask_px is not None and t.ask_sz >= 1
    if x.q < 0 and t.bid_px is not None:
        assert t.bid_sz >= 1


@given(inputs)
def test_at_limit_no_quote_on_increasing_side(x):
    t = compute_quotes(QuoteInputs(**{**{f: getattr(x, f) for f in x.__slots__}, "q": 60}), CFG)
    assert t.bid_sz == 0 or t.bid_px is None
    t = compute_quotes(QuoteInputs(**{**{f: getattr(x, f) for f in x.__slots__}, "q": -60}), CFG)
    assert t.ask_sz == 0 or t.ask_px is None


@given(inputs, st.floats(0, 1))
def test_toxicity_never_tightens(x, tau2):
    """Higher toxicity must never narrow either half-spread (monotone defence)."""
    lo, hi = sorted((x.tau, tau2))
    a = compute_quotes(QuoteInputs(**{**{f: getattr(x, f) for f in x.__slots__}, "tau": lo}), CFG)
    b = compute_quotes(QuoteInputs(**{**{f: getattr(x, f) for f in x.__slots__}, "tau": hi}), CFG)
    assert b.half_spread_bid >= a.half_spread_bid - 1e-9
    assert b.half_spread_ask >= a.half_spread_ask - 1e-9


def test_toxicity_widens_side_being_hit_more():
    base = dict(fair=10_000, sigma2=1.0, k=1.5, q=0, max_position=60, tau=0.8)
    buyers = compute_quotes(QuoteInputs(**base, ofi=1.0), CFG)  # aggressive buying -> ask at risk
    assert buyers.half_spread_ask > buyers.half_spread_bid
    sellers = compute_quotes(QuoteInputs(**base, ofi=-1.0), CFG)
    assert sellers.half_spread_bid > sellers.half_spread_ask


def test_adverse_markout_widens_only_that_side():
    base = dict(fair=10_000, sigma2=1.0, k=1.5, q=0, max_position=60)
    t = compute_quotes(QuoteInputs(**base, as_bid=5.0), CFG)
    assert t.half_spread_bid > t.half_spread_ask


def test_touch_improvement_capped_at_one_tick():
    # model would quote far inside a wide market; we only step one tick in front
    x = QuoteInputs(fair=10_000, sigma2=0.1, k=3.0, q=0, max_position=60, touch_bid=9_990, touch_ask=10_010)
    t = compute_quotes(x, CFG)
    assert t.bid_px == 9_991 and t.ask_px == 10_009


def test_touch_never_overrides_required_edge():
    # touch is tighter than our required edge -> we sit behind, not at the touch
    x = QuoteInputs(fair=10_000, sigma2=1.0, k=1.5, q=0, max_position=60, tau=1.0, touch_bid=9_999, touch_ask=10_001)
    t = compute_quotes(x, CFG)
    assert t.bid_px <= math.floor(10_000 - t.half_spread_bid)
    assert t.ask_px >= math.ceil(10_000 + t.half_spread_ask)


def test_feature_flags_disable_overlay():
    cfg = CFG.with_(use_toxicity=False, use_skew=False, use_shock=False)
    x = QuoteInputs(fair=10_000, sigma2=1.0, k=1.5, q=30, max_position=60, tau=1.0, as_bid=9, shock=1.0, ofi=1.0)
    t = compute_quotes(x, cfg)
    assert t.reservation == 10_000
    assert t.half_spread_bid == t.half_spread_ask
