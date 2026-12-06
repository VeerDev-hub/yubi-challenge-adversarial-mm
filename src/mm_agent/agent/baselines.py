"""Baselines for the comparison and ablation study.

* ``NaiveMarketMaker``: fixed symmetric spread around the touch mid, fixed size, no
  inventory skew, no toxicity awareness. It goes through the *same* risk gate, so it
  cannot breach limits either. It shows what the adaptive layers are worth.
* ``plain_avellaneda_stoikov``: the adaptive agent with every adversarial-defence
  feature switched off (an ablation that isolates the toxicity / shock / alpha layers).
"""

from __future__ import annotations

import math

from ..core.types import Action, CancelAll, MarketView
from .config import MMConfig, NaiveConfig, RiskConfig
from .market_maker import AdaptiveMarketMaker
from .order_manager import reconcile
from .risk import RiskManager


class NaiveMarketMaker:
    def __init__(self, name: str = "naive", cfg: NaiveConfig | None = None, risk: RiskConfig | None = None) -> None:
        self.name = name
        self.cfg = cfg or NaiveConfig()
        self.risk = RiskManager(risk or RiskConfig())
        self.last_mid: float | None = None

    def on_step(self, view: MarketView) -> list[Action]:
        mid = view.mid if view.mid is not None else self.last_mid
        if mid is None:
            return [CancelAll()] if view.open_orders else []
        self.last_mid = mid
        self.risk.update_equity(view.cash + view.position * mid, view.tick)
        h, s = self.cfg.half_spread, self.cfg.size
        bid = math.floor(mid - h)
        ask = math.ceil(mid + h)
        bb, ba = view.best_bid, view.best_ask
        # stay passive against the current touch
        if ba is not None and bid >= ba:
            bid = ba - 1
        if bb is not None and ask <= bb:
            ask = bb + 1
        acts = reconcile(view.open_orders, (bid if bid >= 1 else None, s), (ask, s))
        return self.risk.check(view, acts, mid).approved


def plain_avellaneda_stoikov(name: str = "as_plain", risk: RiskConfig | None = None) -> AdaptiveMarketMaker:
    cfg = MMConfig().with_(
        use_toxicity=False, use_alpha=False, use_shock=False, use_robust_micro=False
    )
    return AdaptiveMarketMaker(name, cfg, risk)


def make_strategy(kind: str, name: str | None = None, risk: RiskConfig | None = None, record: bool = True):
    """Factory used by the simulator, CLI and tests."""
    if kind == "adaptive":
        return AdaptiveMarketMaker(name or "adaptive", MMConfig(), risk, record=record)
    if kind == "as_plain":
        return plain_avellaneda_stoikov(name or "as_plain", risk)
    if kind == "naive":
        return NaiveMarketMaker(name or "naive", risk=risk)
    raise ValueError(f"unknown strategy kind {kind!r}")


STRATEGY_KINDS = ("adaptive", "as_plain", "naive")
