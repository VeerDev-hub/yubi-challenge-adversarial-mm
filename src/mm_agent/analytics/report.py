"""Report generation: ``results.json`` (machine-readable), ``report.md`` (for the
write-up) and ``report.html`` (a self-contained dashboard with inline SVG charts,
hover tooltips, table views and light/dark themes; no external assets).
"""

from __future__ import annotations

import html
import json
import math
from pathlib import Path

STRATS = ("adaptive", "as_plain", "naive")
LABEL = {"adaptive": "Adaptive (ours)", "as_plain": "Plain A-S (ablation)", "naive": "Naive fixed-spread"}


def _fmt(x, nd=0) -> str:
    if x is None or (isinstance(x, float) and not math.isfinite(x)):
        return "–"
    return f"{x:,.{nd}f}"


# ----------------------------------------------------------------------------- markdown


def markdown(summary: dict) -> str:
    L = []
    env = summary["environment"]
    L.append("# Evaluation report\n")
    L.append(f"Seeds `{env['seeds'][0]}..{env['seeds'][-1]}` (n={len(env['seeds'])}, out-of-sample), "
             f"{env['steps']} ticks per episode, {env['workers']} workers, Python {env['python']}, "
             f"wall time {env['wall_seconds']:.1f}s. PnL in tick·lots (1 tick·lot = 1 currency unit).\n")
    L.append("## Invariants\n")
    inv = summary["invariants"]
    L.append(f"- Runs executed: **{inv['runs']}**, runtime invariant checks: **{inv['checks']:,}**, violations: **{inv['violations']}**")
    L.append(f"- Max |inventory| / limit over every run: **{inv['max_abs_position']} / {inv['position_limit']}**")
    L.append(f"- Agent/venue position reconciliation mismatches: **{inv['reconcile_mismatches']}**\n")
    L.append("## Mean PnL and Sharpe per scenario\n")
    L.append("| Scenario | " + " | ".join(f"{LABEL[s]} PnL" for s in STRATS) + " | " + " | ".join(f"{s} Sharpe" for s in STRATS) + " |")
    L.append("|---|" + "---:|" * (2 * len(STRATS)))
    for sc, d in summary["scenarios"].items():
        L.append(f"| {sc} | " + " | ".join(_fmt(d[s]["pnl_mean"]) for s in STRATS) + " | "
                 + " | ".join(_fmt(d[s]["sharpe_mean"], 2) for s in STRATS) + " |")
    L.append("\n## Paired comparisons (adaptive − baseline, 95% bootstrap CI)\n")
    L.append("| Scenario | vs naive: ΔPnL [CI] | win% | vs plain A-S: ΔPnL [CI] | ΔSharpe [CI] | ΔMaxDD [CI] |")
    L.append("|---|---|---:|---|---|---|")
    for sc, c in summary["comparisons"].items():
        n, a = c["vs_naive"]["pnl"], c["vs_as_plain"]
        L.append(
            f"| {sc} | {_fmt(n['mean_diff'])} [{_fmt(n['ci95'][0])}, {_fmt(n['ci95'][1])}]{' ✓' if n['significant'] and n['mean_diff'] > 0 else ''} "
            f"| {n['win_rate']*100:.0f} "
            f"| {_fmt(a['pnl']['mean_diff'])} [{_fmt(a['pnl']['ci95'][0])}, {_fmt(a['pnl']['ci95'][1])}] "
            f"| {_fmt(a['sharpe']['mean_diff'], 2)} [{_fmt(a['sharpe']['ci95'][0], 2)}, {_fmt(a['sharpe']['ci95'][1], 2)}] "
            f"| {_fmt(a['max_drawdown']['mean_diff'])} [{_fmt(a['max_drawdown']['ci95'][0])}, {_fmt(a['max_drawdown']['ci95'][1])}] |"
        )
    L.append("\n✓ = adaptive better than naive, with a CI that excludes 0. A negative ΔMaxDD is better.\n")
    L.append("## Adverse-selection attribution (adaptive, mean per run)\n")
    L.append("| Scenario | Volume | Spread capture | Adverse selection | Inventory/residual | Edge/lot |")
    L.append("|---|---:|---:|---:|---:|---:|")
    for sc, d in summary["scenarios"].items():
        a = d["adaptive"]
        L.append(f"| {sc} | {_fmt(a['volume_mean'])} | {_fmt(a['spread_capture_mean'])} | {_fmt(a['adverse_selection_mean'])} "
                 f"| {_fmt(a['inventory_pnl_mean'])} | {_fmt(a['edge_per_lot_mean'], 2)} |")
    p = summary["performance"]
    L.append("\n## Performance\n")
    L.append(f"- Agent decision latency (all runs): p50 **{p['latency_us_p50']:.1f} µs**, p99 **{p['latency_us_p99']:.1f} µs**, p99.9 **{p['latency_us_p999']:.1f} µs**")
    L.append(f"- Stress workload ({p['stress']['steps']} ticks, 5× flow): **{p['stress']['messages_per_sec']:,.0f} msgs/s** through the full simulator, "
             f"agent p99 **{p['stress']['latency_us_p99']:.1f} µs**")
    L.append(f"- Raw order-book microbenchmark: **{p['book_ops_per_sec']:,.0f} ops/s** (random submit/cancel/match mix)\n")
    return "\n".join(L)


# ----------------------------------------------------------------------------- html


_CSS = """
.viz-root{color-scheme:light;--surface-0:#f7f7f5;--surface-1:#ffffff;--text-primary:#191919;--text-secondary:#666666;
--grid:#e6e6e6;--axis:#bdbdbd;--series-1:#257de0;--series-2:#f47230;--series-3:#00b894;--good:#008a17;--critical:#d93030;
font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--surface-0);color:var(--text-primary);margin:0}
@media (prefers-color-scheme:dark){:root:where(:not([data-theme="light"])) .viz-root{color-scheme:dark;--surface-0:#111111;
--surface-1:#191919;--text-primary:#efefef;--text-secondary:#9c9c9c;--grid:#2c2c2c;--axis:#555555;--series-1:#338ced;
--series-2:#e76624;--series-3:#00a888;--good:#0aac23;--critical:#eb6263}}
:root[data-theme="dark"] .viz-root{color-scheme:dark;--surface-0:#111111;--surface-1:#191919;--text-primary:#efefef;
--text-secondary:#9c9c9c;--grid:#2c2c2c;--axis:#555555;--series-1:#338ced;--series-2:#e76624;--series-3:#00a888;--good:#0aac23;--critical:#eb6263}
main{max-width:1180px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:0 0 2px}
.sub{color:var(--text-secondary);margin:0 0 20px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin-bottom:16px}
.tile,.card{background:var(--surface-1);border-radius:10px;padding:14px 16px;box-shadow:0 0 0 1px var(--grid)}
.tile .k{color:var(--text-secondary);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.tile .v{font-size:26px;font-weight:600;margin-top:4px;font-variant-numeric:tabular-nums}
.tile .n{color:var(--text-secondary);font-size:12px}
.status{display:inline-flex;align-items:center;gap:6px;font-size:13px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:16px}
@media (max-width:900px){.grid2{grid-template-columns:1fr}}
.card{margin-bottom:16px}.card p.d{color:var(--text-secondary);margin:0 0 8px;font-size:13px}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:12px;color:var(--text-secondary);margin:4px 0 6px}
.legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px;vertical-align:-1px}
svg{display:block;width:100%;height:auto;overflow:visible}
svg text{fill:var(--text-secondary);font-size:11px;font-variant-numeric:tabular-nums}
svg .lbl{fill:var(--text-primary);font-weight:600}
.gridline{stroke:var(--grid);stroke-width:1}.zero{stroke:var(--axis);stroke-width:1}
.hit{fill:transparent;cursor:crosshair}
.tip{position:fixed;pointer-events:none;background:var(--surface-1);color:var(--text-primary);border-radius:6px;padding:6px 9px;
font-size:12px;box-shadow:0 2px 10px rgba(0,0,0,.18),0 0 0 1px var(--grid);display:none;z-index:10;white-space:nowrap}
details{margin-top:8px}summary{cursor:pointer;color:var(--text-secondary);font-size:12px}
table{border-collapse:collapse;width:100%;font-size:12px;font-variant-numeric:tabular-nums;margin-top:6px}
th,td{padding:4px 8px;border-bottom:1px solid var(--grid);text-align:right}th:first-child,td:first-child{text-align:left}
.toggle{float:right;background:var(--surface-1);color:var(--text-primary);border:1px solid var(--grid);border-radius:6px;padding:4px 10px;cursor:pointer}
"""

_JS = """
const tip=document.querySelector('.tip');
document.addEventListener('mousemove',e=>{const t=e.target.closest('[data-tip]');
 if(!t){tip.style.display='none';return}
 tip.innerHTML=t.getAttribute('data-tip');tip.style.display='block';
 const x=Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8);tip.style.left=x+'px';tip.style.top=(e.clientY+14)+'px';});
document.querySelector('.toggle').onclick=()=>{const r=document.documentElement;
 const dark=r.dataset.theme?r.dataset.theme==='dark':matchMedia('(prefers-color-scheme: dark)').matches;
 r.dataset.theme=dark?'light':'dark';};
"""


def _legend(keys) -> str:
    return '<div class="legend">' + "".join(
        f'<span><i style="background:var(--series-{STRATS.index(k)+1})"></i>{html.escape(LABEL[k])}</span>' for k in keys
    ) + "</div>"


def _nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=raw)
    start = math.floor(lo / step) * step
    out, v = [], start
    while v <= hi + step * 0.5:
        out.append(round(v, 10))
        v += step
    return out


def grouped_bars(rows: list[tuple[str, dict[str, float]]], unit: str, nd: int = 0, ci: dict | None = None,
                 width: int = 1100) -> str:
    """rows: [(category, {strategy: value})]. ``width`` should match the rendered card width
    so that text renders at its true size."""
    W, H, ml, mr, mt, mb = width, 300, 64, 10, 12, 54
    vals = [v for _, d in rows for v in d.values() if math.isfinite(v)]
    lo, hi = min(0.0, min(vals)), max(0.0, max(vals))
    ticks = _nice_ticks(lo, hi)
    lo, hi = ticks[0], ticks[-1]
    pw, ph = W - ml - mr, H - mt - mb
    y = lambda v: mt + ph * (hi - v) / (hi - lo)  # noqa: E731
    out = [f'<svg viewBox="0 0 {W} {H}" role="img">']
    for t in ticks:
        out.append(f'<line class="{"zero" if t == 0 else "gridline"}" x1="{ml}" x2="{W-mr}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
                   f'<text x="{ml-8}" y="{y(t)+4:.1f}" text-anchor="end">{_fmt(t, 0 if abs(hi-lo) > 20 else 1)}</text>')
    gw = pw / len(rows)
    bw = min(26.0, (gw - 18) / len(STRATS) - 2)
    for i, (cat, d) in enumerate(rows):
        gx = ml + i * gw + (gw - (bw + 2) * len(STRATS)) / 2
        for j, s in enumerate(STRATS):
            v = d.get(s, float("nan"))
            if not math.isfinite(v):
                continue
            x = gx + j * (bw + 2)
            y0, y1 = sorted((y(0), y(v)))
            h = max(1.0, y1 - y0)
            r = min(4.0, bw / 2, h)
            # rounded data-end, square baseline end
            if v >= 0:
                path = (f"M{x:.1f},{y0+h:.1f}V{y0+r:.1f}Q{x:.1f},{y0:.1f} {x+r:.1f},{y0:.1f}H{x+bw-r:.1f}"
                        f"Q{x+bw:.1f},{y0:.1f} {x+bw:.1f},{y0+r:.1f}V{y0+h:.1f}Z")
            else:
                path = (f"M{x:.1f},{y0:.1f}V{y1-r:.1f}Q{x:.1f},{y1:.1f} {x+r:.1f},{y1:.1f}H{x+bw-r:.1f}"
                        f"Q{x+bw:.1f},{y1:.1f} {x+bw:.1f},{y1-r:.1f}V{y0:.1f}Z")
            extra = ""
            if ci and (cat, s) in ci:
                c = ci[(cat, s)]
                extra = f"<br>95% CI [{_fmt(c[0], nd)}, {_fmt(c[1], nd)}]"
            tipt = html.escape(f"<b>{cat}</b><br>{LABEL[s]}: {_fmt(v, nd)} {unit}", quote=True) + html.escape(extra, quote=True)
            out.append(f'<path d="{path}" fill="var(--series-{j+1})"/>')
            out.append(f'<rect class="hit" x="{x-1:.1f}" y="{mt}" width="{bw+2:.1f}" height="{ph}" data-tip="{tipt}"/>')
        label = cat if gw >= 70 else cat.replace("_adversarial", "").replace("head_to_head", "h2h").replace("flash_crash", "crash")
        out.append(f'<text x="{ml + i*gw + gw/2:.1f}" y="{H-mb+18}" text-anchor="middle">{html.escape(label)}</text>')
    out.append("</svg>")
    return "".join(out)


def lines(series: dict[str, list[float]], xlabel: str, unit: str, nd: int = 0, keys=None, extra_colors=None,
          width: int = 540) -> str:
    W, H, ml, mr, mt, mb = width, 240, 60, 74, 10, 30
    keys = keys or list(series)
    allv = [v for k in keys for v in series[k] if math.isfinite(v)]
    ticks = _nice_ticks(min(allv), max(allv), 4)
    lo, hi = ticks[0], ticks[-1]
    n = max(len(series[k]) for k in keys)
    pw, ph = W - ml - mr, H - mt - mb
    X = lambda i: ml + pw * i / max(1, n - 1)  # noqa: E731
    Y = lambda v: mt + ph * (hi - v) / (hi - lo)  # noqa: E731
    out = [f'<svg viewBox="0 0 {W} {H}" role="img">']
    for t in ticks:
        out.append(f'<line class="{"zero" if t == 0 else "gridline"}" x1="{ml}" x2="{W-mr}" y1="{Y(t):.1f}" y2="{Y(t):.1f}"/>'
                   f'<text x="{ml-6}" y="{Y(t)+4:.1f}" text-anchor="end">{_fmt(t, nd)}</text>')
    out.append(f'<text x="{ml}" y="{H-8}">0</text><text x="{W-mr}" y="{H-8}" text-anchor="end">{xlabel}</text>')
    label_y = []
    for k in keys:
        col = (extra_colors or {}).get(k) or f"var(--series-{STRATS.index(k)+1})"
        pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(series[k]) if math.isfinite(v))
        out.append(f'<polyline points="{pts}" fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round"/>')
        last = series[k][-1]
        ly = Y(last)
        for prev in label_y:  # nudge direct labels apart
            if abs(prev - ly) < 12:
                ly = prev + 12
        label_y.append(ly)
        name = LABEL.get(k, k).split(" (")[0]
        out.append(f'<text class="lbl" x="{W-mr+6}" y="{ly+4:.1f}">{html.escape(name)}</text>')
    # hover columns (crosshair-style per-index tooltip)
    step = max(1, n // 80)
    for i in range(0, n, step):
        rows = "".join(
            f"<br>{html.escape(LABEL.get(k, k))}: {_fmt(series[k][min(i, len(series[k])-1)], nd)}" for k in keys
        )
        tipt = html.escape(f"<b>{xlabel} ≈ {i}/{n}</b>", quote=True) + html.escape(rows, quote=True)
        out.append(f'<rect class="hit" x="{X(i) - pw/n*step/2:.1f}" y="{mt}" width="{pw/n*step:.1f}" height="{ph}" data-tip="{tipt}"/>')
    out.append("</svg>")
    return "".join(out)


def _table(head: list[str], rows: list[list[str]]) -> str:
    return ("<details><summary>Table view</summary><table><tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in head)
            + "</tr>" + "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows) + "</table></details>")


def html_report(summary: dict) -> str:
    sc = summary["scenarios"]
    inv = summary["invariants"]
    perf = summary["performance"]
    env = summary["environment"]
    cats = list(sc)
    pnl_rows = [(c, {s: sc[c][s]["pnl_mean"] for s in STRATS}) for c in cats]
    sh_rows = [(c, {s: sc[c][s]["sharpe_mean"] for s in STRATS}) for c in cats]
    dd_rows = [(c, {s: sc[c][s]["max_drawdown_mean"] for s in STRATS}) for c in cats]
    ci = {(c, s): sc[c][s]["pnl_ci95"] for c in cats for s in STRATS}
    ok = inv["violations"] == 0
    show = summary.get("showcase", {})
    parts = [
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        "<title>Adversarial market-making agent: evaluation</title>",
        f"<style>{_CSS}</style></head><body class=\"viz-root\"><main>",
        '<button class="toggle" type="button">Theme</button>',
        "<h1>Adversarial market-making agent: evaluation</h1>",
        f'<p class="sub">Out-of-sample seeds {env["seeds"][0]}–{env["seeds"][-1]} (n={len(env["seeds"])}) · '
        f'{env["steps"]} ticks/episode · {len(cats)} scenarios · PnL in tick·lots</p>',
        '<div class="tiles">',
        f'<div class="tile"><div class="k">Invariant violations</div><div class="v">{inv["violations"]}</div>'
        f'<div class="status" style="color:var(--{"good" if ok else "critical"})">{"✔ all held" if ok else "✖ violated"}</div>'
        f'<div class="n">{inv["checks"]:,} runtime checks over {inv["runs"]} runs</div></div>',
        f'<div class="tile"><div class="k">Peak |inventory| / limit</div><div class="v">{inv["max_abs_position"]} / {inv["position_limit"]}</div>'
        f'<div class="n">across every strategy and run</div></div>',
        f'<div class="tile"><div class="k">Agent decision latency p99</div><div class="v">{perf["latency_us_p99"]:.0f} µs</div>'
        f'<div class="n">p50 {perf["latency_us_p50"]:.0f} µs · p99.9 {perf["latency_us_p999"]:.0f} µs</div></div>',
        f'<div class="tile"><div class="k">Order-book throughput</div><div class="v">{perf["book_ops_per_sec"]/1e3:,.0f}k ops/s</div>'
        f'<div class="n">pure-Python microbenchmark</div></div>',
        "</div>",
        '<div class="card"><h2>Mean PnL per scenario</h2><p class="d">Hover a bar for the value and its 95% bootstrap CI.</p>',
        _legend(STRATS), grouped_bars(pnl_rows, "tick·lots", 0, ci),
        _table(["Scenario"] + [LABEL[s] for s in STRATS], [[c] + [_fmt(d[s]) for s in STRATS] for c, d in pnl_rows]),
        "</div>",
        '<div class="grid2"><div class="card"><h2>Mean Sharpe (per-episode)</h2><p class="d">Higher is better.</p>',
        _legend(STRATS), grouped_bars(sh_rows, "", 2, width=540),
        _table(["Scenario"] + [LABEL[s] for s in STRATS], [[c] + [_fmt(d[s], 2) for s in STRATS] for c, d in sh_rows]),
        '</div><div class="card"><h2>Mean max drawdown</h2><p class="d">Lower is better.</p>',
        _legend(STRATS), grouped_bars(dd_rows, "tick·lots", 0, width=540),
        _table(["Scenario"] + [LABEL[s] for s in STRATS], [[c] + [_fmt(d[s]) for s in STRATS] for c, d in dd_rows]),
        "</div></div>",
    ]
    if show:
        title = f'{show["scenario"]}, seed {show["seed"]}'
        eq = {s: show[s]["equity"] for s in STRATS if s in show}
        pos = {s: show[s]["position"] for s in STRATS if s in show}
        parts += [
            f'<div class="grid2"><div class="card"><h2>Equity curve: {html.escape(title)}</h2>'
            '<p class="d">Mark-to-mid equity through a scheduled crash with latency snipers.</p>',
            _legend(eq), lines(eq, "tick", "tick·lots"),
            '</div><div class="card"><h2>Inventory: same run</h2><p class="d">Signed position in lots; the risk limit is enforced at every tick.</p>',
            _legend(pos), lines(pos, "tick", "lots"),
            "</div></div>",
        ]
        if "adaptive" in show:
            parts += [
                '<div class="card"><h2>Adaptive agent: toxicity score τ</h2>'
                '<p class="d">τ rises with abnormal one-sided flow and adverse markouts on our own fills; it widens the side being hit.</p>',
                lines({"adaptive": show["adaptive"]["tau"]}, "tick", "", 2, width=1100),
                "</div>",
            ]
    parts += ['<div class="tip"></div>', f"<script>{_JS}</script>", "</main></body></html>"]
    return "".join(parts)


def write_all(summary: dict, out_dir: str | Path) -> dict[str, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {"json": out / "results.json", "md": out / "report.md", "html": out / "report.html"}
    paths["json"].write_text(json.dumps(summary, indent=2, default=float), encoding="utf-8")
    paths["md"].write_text(markdown(summary), encoding="utf-8")
    paths["html"].write_text(html_report(summary), encoding="utf-8")
    return paths
