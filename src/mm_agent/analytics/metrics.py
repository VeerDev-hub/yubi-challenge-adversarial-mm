"""Per-run performance metrics and PnL attribution.

Units: PnL is in tick·lots. With a 0.01 tick and a 100-unit lot, 1 tick·lot = 1 currency unit.

PnL attribution for a market maker (all evaluated on our own fills):

* **spread capture** = Σ side·(mid_before − price)·qty: the edge at the moment of the fill.
* **adverse selection** = Σ side·(mid_{t+h} − mid_before)·qty: how far the market moved
  against the fill within h ticks. Negative values mean we were picked off.
* **inventory / residual** = total − spread capture − adverse selection: the PnL of
  carrying the position beyond h.
"""

from __future__ import annotations

import math

from ..sim.engine import SimResult


def percentile(xs: list[float], p: float) -> float:
    """Linear-interpolated percentile, p in [0, 100]."""
    if not xs:
        return float("nan")
    s = sorted(xs)
    if len(s) == 1:
        return float(s[0])
    k = (len(s) - 1) * p / 100.0
    lo = math.floor(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def max_drawdown(equity: list[float]) -> float:
    peak, mdd = -math.inf, 0.0
    for e in equity:
        if e > peak:
            peak = e
        if peak - e > mdd:
            mdd = peak - e
    return mdd


def sharpe(equity: list[float]) -> float:
    """Per-episode information ratio of tick PnL: mean/std·sqrt(n)."""
    if len(equity) < 3:
        return 0.0
    d = [b - a for a, b in zip(equity, equity[1:])]
    n = len(d)
    m = sum(d) / n
    v = sum((x - m) ** 2 for x in d) / (n - 1)
    if v <= 1e-12:
        return 0.0
    return m / math.sqrt(v) * math.sqrt(n)


def summarize(res: SimResult, name: str, strategy=None, horizon: int = 10) -> dict:
    tr = res.traces[name]
    mids = res.mid  # mids[t-1] is the mid at end of tick t
    n = len(mids)

    def mid_at(t: int) -> float:  # end-of-tick mid, clamped to the run
        return mids[max(0, min(n - 1, t - 1))]

    spread = adverse = 0.0
    volume = 0
    for f in tr.fills:
        s = int(f.side)
        before = mid_at(f.tick - 1) if f.tick > 1 else mids[0]
        after = mid_at(f.tick + horizon)
        spread += s * (before - f.price) * f.qty
        adverse += s * (after - before) * f.qty
        volume += f.qty

    cash = res.final_cash[name]
    q = res.final_position[name]
    pnl = cash + q * res.final_value  # mark-to-fundamental: immune to end-of-run mid games
    out = {
        "strategy": name,
        "scenario": res.scenario,
        "seed": res.seed,
        "pnl": pnl,
        "pnl_mark_to_mid": tr.equity[-1] if tr.equity else 0.0,
        "sharpe": sharpe(tr.equity),
        "max_drawdown": max_drawdown(tr.equity),
        "fills": len(tr.fills),
        "volume": volume,
        "spread_capture": spread,
        "adverse_selection": adverse,
        "inventory_pnl": pnl - spread - adverse,
        "edge_per_lot": (spread + adverse) / volume if volume else 0.0,
        "max_abs_position": max((abs(x) for x in tr.position), default=0),
        "mean_abs_position": sum(abs(x) for x in tr.position) / max(1, len(tr.position)),
        "final_position": q,
        "messages": tr.messages,
        "fill_ratio": len(tr.fills) / tr.messages if tr.messages else 0.0,
        "position_limit": tr.max_position,
        "wall_seconds": res.wall_seconds,
        "engine_messages": res.n_messages,
        "engine_trades": res.n_trades,
        "invariant_checks": res.invariant_checks,
    }
    if strategy is not None:
        risk = getattr(strategy, "risk", None)
        if risk is not None:
            out["kill_switch_tick"] = risk.trigger_tick
            out["risk_rejects"] = dict(risk.reject_counts)
        tel = getattr(strategy, "telemetry", None)
        if tel is not None:
            lat = tel.latencies_ns
            out["latency_us_p50"] = percentile(lat, 50) / 1e3
            out["latency_us_p99"] = percentile(lat, 99) / 1e3
            out["latency_us_p999"] = percentile(lat, 99.9) / 1e3
            out["mean_tau"] = sum(tel.tau) / len(tel.tau) if tel.tau else 0.0
            out["reconcile_mismatches"] = tel.reconcile_mismatches
            out["shocks_detected"] = tel.shocks
    return out


def downsample(xs: list[float], k: int = 400) -> list[float]:
    if len(xs) <= k:
        return list(xs)
    step = len(xs) / k
    return [xs[int(i * step)] for i in range(k)]


__all__ = ["downsample", "max_drawdown", "percentile", "sharpe", "summarize"]
