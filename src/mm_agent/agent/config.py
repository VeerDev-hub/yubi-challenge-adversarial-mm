"""Agent and risk configuration.

Defaults were chosen on development seeds 0-99 and then frozen. Evaluation runs on
disjoint seeds (>= 10_000) with randomised scenario parameters (see
``docs/SYSTEM_DESIGN.md`` section 8). No value here is specific to a scenario.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields, replace


@dataclass(frozen=True, slots=True)
class RiskConfig:
    max_position: int = 60  # |inventory| hard cap, lots (invariant I1)
    max_order_size: int = 20  # lots per order (I5)
    max_open_orders_per_side: int = 2
    price_collar_ticks: int = 200  # |order price - reference| bound (I4)
    max_messages_per_tick: int = 8  # throttle (I5)
    max_drawdown: float = 60_000.0  # tick·lots peak-to-trough equity, triggers reduce-only (I6)
    max_loss: float = 90_000.0  # tick·lots absolute loss, triggers reduce-only (I6)


@dataclass(frozen=True, slots=True)
class MMConfig:
    # --- Avellaneda-Stoikov core
    gamma: float = 0.04  # risk aversion per lot
    horizon: float = 20.0  # rolling risk horizon H (ticks of time)
    base_size: int = 5
    min_half_spread: float = 1.0  # ticks
    max_half_spread: float = 40.0
    max_skew_ticks: float = 25.0
    # --- volatility
    vol_halflife: float = 30.0
    vol_prior: float = 1.0
    vol_floor: float = 0.05
    # --- arrival intensity k
    k_halflife: float = 200.0
    k_prior: float = 1.5
    k_min: float = 0.05
    k_max: float = 3.0
    # --- fair value
    micro_levels: int = 3
    micro_level_cap: int = 25
    alpha_beta: float = 1.5  # fair-value lean, in sigma units per unit of OFI
    ofi_halflife: float = 8.0
    # --- toxicity
    vpin_buckets: int = 20
    vpin_bucket_ticks: float = 5.0
    markout_horizon: int = 10
    markout_halflife: float = 25.0  # in fills
    markout_time_halflife: float = 150.0  # in ticks
    tox_w0: float = -3.0
    tox_w_vpin: float = 1.2
    tox_w_markout: float = 1.5
    tox_w_ofi: float = 2.0
    tox_spread_mult: float = 1.0  # hit-side half-spread *= 1 + mult * tau (dev-seed grid: flat in [0.5, 1.5])
    tox_size_cut: float = 0.0  # size *= 1 - cut * tau (dev-seed grid: any cut lost more spread than it saved)
    markout_spread_weight: float = 0.8  # extra half-spread per tick of adverse markout
    # --- shocks
    shock_z: float = 6.0
    shock_sweep_ticks: int = 4
    shock_cooldown: int = 8
    shock_spread_mult: float = 2.0
    shock_pull_ticks: int = 2  # ticks fully out of the market after a shock
    shock_pull_on_sweep: bool = True  # False: a sweep only widens; only a mid jump pulls quotes
    # --- order management
    requote_size_tolerance: float = 0.5
    # --- quote ladder: optional deeper level(s) that catch sweeps at a better price
    ladder_levels: int = 1  # 1 = touch quote only
    ladder_gap_mult: float = 1.0  # level-k gap = max(1, round(mult * half_spread)) ticks
    ladder_size_mult: float = 1.0  # deeper-level size relative to the touch level
    # --- feature flags (used for ablation baselines)
    use_skew: bool = True
    use_toxicity: bool = True
    use_alpha: bool = True
    use_shock: bool = True
    use_robust_micro: bool = True
    # Learning k from trade distances is circular in a competitive book (it converges to
    # 1 / prevailing half-spread). Off by default; kept for the ablation study.
    learn_k: bool = False

    def with_(self, **kw) -> "MMConfig":
        return replace(self, **kw)


@dataclass(frozen=True, slots=True)
class NaiveConfig:
    half_spread: int = 2
    size: int = 5


def to_dict(cfg) -> dict:
    return asdict(cfg)


def from_dict(cls, d: dict):
    names = {f.name for f in fields(cls)}
    unknown = set(d) - names
    if unknown:
        raise ValueError(f"unknown {cls.__name__} keys: {sorted(unknown)}")
    return cls(**d)


__all__ = ["MMConfig", "NaiveConfig", "RiskConfig", "from_dict", "to_dict"]
