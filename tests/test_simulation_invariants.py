"""End-to-end invariants on full simulations, across every scenario and strategy.

* I1: |position| ≤ limit at every tick (also asserted at runtime by the engine).
* E3: zero-sum ledger across all participants, exact integers.
* S1: determinism, so the same seed gives bit-identical results.
* S2: the agent's internally reconstructed position always equals the venue ledger.
* I3: the market maker never takes liquidity (every own fill is passive).
"""

import pytest

from mm_agent.agent import AdaptiveMarketMaker, RiskConfig, make_strategy
from mm_agent.agent.baselines import STRATEGY_KINDS
from mm_agent.sim import EXTRA_SCENARIOS, SCENARIOS, Simulator, build
from mm_agent.sim.runner import Task, run_task

STEPS = 800
ALL = list(SCENARIOS) + list(EXTRA_SCENARIOS)


@pytest.mark.parametrize("scenario", ALL)
@pytest.mark.parametrize("seed", [10_101, 20_202])
def test_adaptive_invariants_every_scenario(scenario, seed):
    sc = build(scenario, seed, STEPS)
    mm = AdaptiveMarketMaker()
    sim = Simulator(sc, [mm], full_check_every=1)  # full structural check every tick
    res = sim.run()
    tr = res.traces[mm.name]
    lim = mm.risk.cfg.max_position
    assert max(abs(q) for q in tr.position) <= lim
    assert sum(sim.ex.cash.values()) == 0 and sum(sim.ex.position.values()) == 0
    assert mm.telemetry.reconcile_mismatches == 0
    assert all(not f.aggressor for f in tr.fills), "market maker crossed the spread"
    assert all(f.price >= 1 for f in tr.fills)


@pytest.mark.parametrize("kind", STRATEGY_KINDS)
def test_every_strategy_respects_limits_under_mixed_adversaries(kind):
    s = make_strategy(kind, risk=RiskConfig(max_position=15))
    res = Simulator(build("mixed_adversarial", 31_337, 1500), [s], full_check_every=10).run()
    assert max(abs(q) for q in res.traces[s.name].position) <= 15


def test_head_to_head_all_strategies_in_one_book():
    rows = run_task(Task("head_to_head", 4242, 1000, "all"))
    assert {r["strategy"] for r in rows} == set(STRATEGY_KINDS)
    for r in rows:
        assert "violation" not in r
        assert r["max_abs_position"] <= r["position_limit"]


def test_determinism_same_seed_identical():
    a = run_task(Task("mixed_adversarial", 777, 600, "adaptive"))[0]
    b = run_task(Task("mixed_adversarial", 777, 600, "adaptive"))[0]
    for k in ("pnl", "fills", "volume", "max_drawdown", "messages", "spread_capture", "final_position"):
        assert a[k] == b[k], k


def test_different_seeds_differ():
    a = run_task(Task("toxic", 1, 600, "adaptive"))[0]
    b = run_task(Task("toxic", 2, 600, "adaptive"))[0]
    assert (a["pnl"], a["fills"]) != (b["pnl"], b["fills"])


def test_scenario_parameters_are_randomised_per_seed():
    """Anti-overfitting: the same scenario name yields a different market per seed."""
    p1 = build("toxic", 1, 100).participants
    p2 = build("toxic", 2, 100).participants
    inf1 = next(p for p in p1 if p.name == "informed")
    inf2 = next(p for p in p2 if p.name == "informed")
    assert inf1.intensity != inf2.intensity
    assert build("toxic", 1, 100).fundamental.sigma_calm != build("toxic", 2, 100).fundamental.sigma_calm


def test_unknown_scenario_rejected():
    with pytest.raises(ValueError):
        build("nope", 1, 10)


@pytest.mark.parametrize("overrides", [
    {"ladder_levels": 3, "ladder_gap_mult": 1.0},
    {"ladder_levels": 2, "ladder_gap_mult": 2.0, "ladder_size_mult": 2.0},
    {"shock_pull_on_sweep": False},
])
def test_tournament_mode_switches_keep_invariants(overrides):
    """Optional modes (quote ladder, no-pull-on-sweep) must not weaken any invariant:
    the worst-case gate covers every resting level."""
    from mm_agent.agent.config import MMConfig

    mm = AdaptiveMarketMaker(cfg=MMConfig().with_(**overrides), risk=RiskConfig(max_position=20))
    sim = Simulator(build("mixed_adversarial", 70_707, 1200), [mm], full_check_every=5)
    res = sim.run()
    tr = res.traces[mm.name]
    assert max(abs(q) for q in tr.position) <= 20
    assert all(not f.aggressor for f in tr.fills)
    assert mm.telemetry.reconcile_mismatches == 0
