# Adversarial Market-Making Agent

[![ci](https://github.com/VeerDev-hub/yubi-challenge-adversarial-mm/actions/workflows/ci.yml/badge.svg)](https://github.com/VeerDev-hub/yubi-challenge-adversarial-mm/actions/workflows/ci.yml)

**Yubi Engineering Campus Challenge, Problem 3.**

An automated market maker that quotes two-sided markets profitably and holds up against informed traders, latency snipers, spoofers, momentum chasers and whale sweeps. It ships with a deterministic limit-order-book simulator, a hard risk gate, an out-of-sample evaluation harness, and a JSON-lines adapter for driving the agent from an external tournament engine.

The runtime uses only the Python standard library. The only pinned packages are the test tools, and they are hash-locked.

---

## One command

```bash
make run
```

This builds the image (pinned base digest, hash-locked dependencies), runs all 106 tests, then runs the out-of-sample evaluation and benchmarks. Reports are written to `./reports`. Measured on 2 CPUs: **78–98 s** with the base image cached (latest: 26 s build, 72 s for 106 tests + evaluation), and 133 s on a fully cold first build including the base-image pull.

Without `make`, the same thing in plain Docker (bash or PowerShell):

```bash
docker build -t yubi-mm-agent:1.0.0 . && docker run --rm -v "${PWD}/reports:/app/reports" yubi-mm-agent:1.0.0
```

The run exits non-zero if any test fails or any invariant is violated. Without Docker, with Python 3.12: `make local-setup local-run`.

Other entry points (each also works as `python -m mm_agent ...` with `PYTHONPATH=src`):

| Command | What it does |
|---|---|
| `make test` | Test suite only (unit, edge-case, property-based, stateful) |
| `make eval SEEDS=20` | Evaluation with more seeds (tighter confidence intervals) |
| `make bench` | Order-book microbenchmark plus the 5× flow stress workload |
| `make serve` | Live adapter: JSON `MarketView` per line in, JSON actions per line out |
| `python -m mm_agent run --scenario flash_crash --strategy adaptive --seed 10001` | One simulation, JSON summary |
| `python scripts/tune.py` | The development-seed grid search that set the defaults |

---

## Execution flow

```mermaid
flowchart LR
    A[make run] --> B[docker build<br/>digest-pinned base<br/>pip --require-hashes]
    B --> C[pytest<br/>106 tests incl. Hypothesis<br/>stateful + property]
    C --> D[evaluate<br/>8 scenarios + head-to-head<br/>× 8 seeds × 3 strategies]
    D --> E[benchmarks<br/>book ops/s, stress msgs/s,<br/>decision latency]
    E --> F[reports/<br/>results.json · report.md · report.html]
```

Inside one simulated tick:

```
fundamental V(t) evolves (hidden)  →  actors act in seeded random order (snipers first on jumps)
  →  each order hits the price-time CLOB immediately (post-only, IOC, self-trade prevention, exact integer ledger)
  →  the market maker sees MarketView (book L1–L5, tape, own fills) — never V(t)
       signals (σ, robust microprice, OFI, VPIN, markouts, shocks) → toxicity τ
       → Avellaneda–Stoikov reservation price and spread + asymmetric toxicity overlay
       → edge-constrained touch pricing → order diff (keeps queue priority) → RISK GATE → exchange
  →  engine records equity and inventory, and asserts the invariants
```

The full design, with diagrams, maths, the invariant table and the revisions made after measurement, is in **[docs/SYSTEM_DESIGN.md](docs/SYSTEM_DESIGN.md)**.

---

## Repository layout

```
├── README.md            this file
├── SUBMISSION.md        technical write-up (challenge template)
├── Dockerfile           digest-pinned, hash-locked, one-command container
├── Makefile             make run / test / eval / bench / serve
├── pyproject.toml       package metadata, pinned test extras, pytest config
├── requirements.lock    exact versions + sha256 hashes
├── docs/SYSTEM_DESIGN.md
├── scripts/             run_all.sh (container entry), tune.py (dev-seed grid search)
├── src/mm_agent/
│   ├── core/            immutable domain types (integer ticks and lots)
│   ├── exchange/        price-time order book and multi-owner exchange with an exact ledger
│   ├── market/          hidden fundamental process and 7 adversarial participant types
│   ├── agent/           signals, toxicity, quoting, risk gate, order manager, agent, baselines
│   ├── sim/             deterministic engine, randomised scenarios, parallel runner
│   ├── analytics/       PnL attribution, Sharpe/drawdown, bootstrap stats, reports
│   ├── live/            JSON-lines adapter for external engines
│   └── evaluate.py, cli.py
├── tests/               106 tests (see the invariant map below)
├── .github/workflows/   CI: container build + tests + reduced evaluation; native tests on Python 3.11–3.13
└── reports/             output of the last `make run`; reports/extended/ is the 32-seed run
```

`agent/` imports nothing from `exchange/`, `market/` or `sim/`, so the same agent object runs in the simulator, the live adapter, or a tournament harness through the `Strategy.on_step(MarketView) -> list[Action]` interface.

---

## Results (out-of-sample seeds 10000–10007, 3,000 ticks, from `make run`)

Mean PnL in tick·lots. The paired difference uses common random numbers, with a 95% bootstrap CI.

| Scenario | Adaptive | Plain A-S | Naive | Adaptive − naive [95% CI] |
|---|---:|---:|---:|---|
| calm | 10,238 | 10,269 | 6,791 | +3,447 [1,676, 5,590] |
| volatile | 10,074 | 10,412 | 4,549 | +5,525 [3,990, 7,304] |
| toxic | 8,018 | 8,110 | 5,740 | +2,278 [1,417, 3,259] |
| flash_crash | 8,581 | 8,779 | 3,836 | +4,745 [3,393, 6,504] |
| spoofing | 14,146 | 14,124 | 10,010 | +4,137 [976, 8,282] |
| trending | 10,089 | 10,359 | −4,290 | +14,379 [10,823, 17,253] |
| whale | 8,441 | 8,642 | 6,241 | +2,201 [635, 3,513] |
| mixed_adversarial | 14,821 | 15,489 | 11,809 | +3,012 [−401, 6,338] |
| head_to_head (one book) | **13,155** | −8,712 | −40,670 | +53,824 [−1,454, 126,853] |

- The adaptive agent beats the naive market maker with a CI excluding zero in 7 of 9 scenarios. The other two are positive but not significant at n = 8.
- Against plain Avellaneda–Stoikov (the ablation with the defences switched off), the defences cost 0–4.5% of PnL. In return, Sharpe is higher in 7 of 9 scenarios (significant in mixed_adversarial, +3.97 [2.15, 6.16]; significantly *lower* in volatile, −0.51, a small-sample effect that disappears at n = 32, below) and max drawdown is lower in 7 of 9 (significant in head-to-head, −10.2k). Full table: `reports/report.md`.
- In head-to-head, where all three agents trade in one book, the adaptive agent finishes first.
- **Invariants:** 0 violations over 648,216 runtime checks in 216 runs. Peak inventory equals the limit (60/60, reached by the naive baseline and capped by the shared risk gate). Agent/venue reconciliation mismatches: 0.
- **Performance** (container, 2 CPUs): agent decision p50 42 µs and p99 ≤ 145 µs (worst run); order book 148k ops/s; full simulator under the 5× stress workload 84k messages/s.
- **Reproducibility:** all 216 runs are bit-identical between Windows (Python 3.12.7) and the Linux container.

### Extended run (32 out-of-sample seeds, `reports/extended/`)

The 8-seed run above is sized for the 3-minute budget. The extended run used 12 parallel workers on the development machine, so take its latency tiles as contention-inflated and use the container figures above. With 32 seeds (`python -m mm_agent evaluate --seeds 32 --out reports/extended`):

| Scenario | Adaptive − naive ΔPnL [95% CI] | Adaptive − plain A-S ΔSharpe [95% CI] | ΔMaxDD vs plain A-S [95% CI] |
|---|---|---|---|
| calm | +2,516 [1,688, 3,431] | **+0.48 [0.26, 0.70]** | +1 [−4, 6] |
| volatile | +3,889 [2,747, 5,038] | +0.42 [−0.02, 0.89] | −9 [−22, 4] |
| toxic | +3,163 [2,296, 4,098] | **+0.91 [0.21, 1.72]** | −35 [−74, 0] |
| flash_crash | +3,529 [1,837, 5,268] | +0.94 [−0.35, 2.14] | **−111 [−214, −10]** |
| spoofing | +3,649 [2,190, 5,294] | +0.35 [−0.56, 1.26] | −5 [−20, 11] |
| trending | +15,756 [13,627, 17,680] | **+1.57 [0.61, 2.71]** | −10 [−31, 12] |
| whale | +2,854 [1,723, 4,109] | **+1.92 [1.06, 2.83]** | −12 [−31, 7] |
| mixed_adversarial | +3,667 [2,304, 4,931] | **+1.91 [0.74, 3.19]** | −34 [−78, 7] |
| head_to_head | +23,789 [3,810, 48,481] | −1.12 [−2.05, −0.04] | **−6,433 [−11,327, −2,232]** |

- **Vs naive:** adaptive wins in all 9 scenarios, with every CI excluding 0.
- **Vs plain A-S, isolated markets:** Sharpe is higher in 8 of 8 scenarios (significant in 5). The price is 0–6% of PnL (for example −815 in mixed_adversarial).
- **Head-to-head:** the defences buy a significantly lower drawdown, but Sharpe is significantly lower too. Mean PnL is higher than plain A-S but not significantly.
- The 8-seed "volatile is worse" reading from the first run (−0.51) was small-sample noise. At n = 32 the difference is +0.42.

Open `reports/report.html` for the interactive dashboard. It has hover tooltips, table views, and light and dark themes.

---

## Invariants and where they are proven

| Invariant | Enforced by | Tested in |
|---|---|---|
| I1 \|inventory\| ≤ limit at every instant (worst-case gate) | `agent/risk.py` + runtime assert in `sim/engine.py` | `test_risk.py::test_inventory_cap_under_adversarial_fills` (an adversary picks the fills), `test_simulation_invariants.py` |
| I2 no self-cross or self-trade | risk gate + exchange STP | `test_risk.py`, `test_order_book.py` |
| I3 passive only (post-only) | risk gate | `test_risk.py`; every simulated own fill is checked to be non-aggressor |
| I4/I5 price collar, size cap, message throttle | risk gate | `test_risk.py::test_every_approved_order_is_safe` |
| I6 kill switch → reduce-only; \|q\| never grows again | risk gate state machine | `test_risk.py`, `test_adversarial.py::test_kill_switch_then_inventory_only_shrinks` |
| I7 fail closed on NaN/inf | risk gate | `test_risk.py` |
| E1–E4 uncrossed book, no over- or double-fill, zero-sum ledger, price-time priority | `exchange/` | `test_exchange_stateful.py` (Hypothesis state machine against a shadow model) |
| S1 determinism; S2 reconciliation | seeded RNG streams; agent reconciliation | `test_simulation_invariants.py` |

The Hypothesis tests run derandomised (`HYPOTHESIS_PROFILE=ci`), so a failure reproduces anywhere. Use `HYPOTHESIS_PROFILE=deep` for 2,000 examples per property.

---

## Tournament-mode switches (measured, off by default)

Two levers that trade robustness for raw PnL are implemented, tested against every invariant, and **disabled by default** because the measurements on development seeds argued against them:

| Switch | Effect on dev seeds 0–11 vs default | Verdict |
|---|---|---|
| `shock_pull_on_sweep=False` (a sweep widens quotes instead of pulling them) | PnL ↑ (mixed_adversarial +2.8k, significant) but Sharpe ↓ (mixed_adversarial −4.1, whale −2.0, both significant) | Off: converts resilience into variance |
| `ladder_levels=2` (second, deeper quote per side) | Isolated-market PnL ↑ 1–3k, but Sharpe ↓ in 6/8 scenarios and head-to-head PnL ↓ 8.5k (significant) | Off: deeper size gets swept by other agents' inventory dumps |
| `alpha_max_ticks` (cap the flow-imbalance lean) | No consistent effect at 0.5 / 1 / 2 ticks | Not shipped |

## Anti-overfitting

Every scenario is a *distribution*: every parameter of every participant is drawn per seed. The defaults were set by `scripts/tune.py` on seeds 0–7, and the report uses seeds 10000+. There are no lookup tables and nothing is scenario-specific: one frozen configuration runs everywhere. The agent never sees the fundamental value.

## Live / tournament integration

```bash
echo '{"tick":1,"bids":[[9999,5]],"asks":[[10001,5]],"position":0,"cash":0}' | python -m mm_agent serve
# [{"type": "new", "side": "BUY", "price": 9998, "qty": 5, "tif": "GTC", "post_only": true},
#  {"type": "new", "side": "SELL", "price": 10002, "qty": 5, "tif": "GTC", "post_only": true}]
```

Malformed lines return `{"error": ...}`, and the agent keeps running. The protocol is documented in `src/mm_agent/live/adapter.py`.
