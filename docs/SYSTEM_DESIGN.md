# System Design: Adversarial Market-Making Agent

> Problem 3, Yubi Engineering Campus Challenge.
> This document was written before the code. Section 12 records where measurements changed the plan.

---

## 1. Goals and non-goals

**Goals**

| # | Goal | How it is measured |
|---|------|--------------------|
| G1 | Quote two-sided markets profitably | Terminal PnL, Sharpe, spread capture |
| G2 | Stay robust to adverse selection and toxic flow | Markouts per counterparty class, PnL gap vs. naive baseline under toxic scenarios |
| G3 | Never breach a risk boundary, under any input | Property-based and stateful invariant tests; runtime assertions in the simulator |
| G4 | Generalise rather than overfit | Scenario parameters are drawn at random for every seed. Evaluation seeds are kept apart from the development seeds. No lookup tables. |
| G5 | Be reproducible and fast | One command, pinned dependencies, deterministic seeds, under 3 minutes end to end |
| G6 | Plug into a tournament | A narrow `Strategy` interface plus a JSON-lines adapter for an external engine |

**Non-goals**

- Real exchange connectivity (FIX or ITCH).
- Multi-asset hedging.
- Fee and rebate tiers. Fees are zero by default; section 10 explains why.

---

## 2. Context

```mermaid
flowchart LR
    subgraph World["Simulated market (hidden state)"]
        V["Fundamental value V(t)<br/>jump-diffusion + vol regimes"]
    end
    subgraph Flow["Order-flow participants"]
        LP["Background liquidity providers"]
        NT["Noise traders (uninformed)"]
        IT["Informed traders (toxic)"]
        SN["Latency snipers (jump pick-off)"]
        SP["Spoofers (book manipulation)"]
        MO["Momentum traders"]
        WH["Whales (book sweeps)"]
        CM["Competing market makers"]
    end
    EX[("Exchange<br/>price-time CLOB<br/>post-only · STP · IOC")]
    MM["Adaptive market maker<br/>(this project)"]
    AN["Analytics & reports"]

    V -.observed with noise/lag.-> LP
    V -.observed exactly.-> IT
    V -.observed exactly on jumps.-> SN
    LP & NT & IT & SN & SP & MO & WH & CM --> EX
    EX -- "public book + trade tape + own fills" --> MM
    MM -- "new / cancel (after risk gate)" --> EX
    EX --> AN
    MM --> AN
```

The market maker never sees `V(t)`. It sees only what a real participant sees: the order book, the public trade tape, and its own fills.

---

## 3. Component breakdown

```
src/mm_agent/
├── core/        types.py      Side, Order, Fill, Trade, actions, MarketView (immutable, slotted)
├── exchange/    order_book.py price-time limit order book (integer ticks)
│                exchange.py   multi-owner venue: post-only, IOC, self-trade prevention, ledger
├── market/      fundamental.py jump-diffusion with Markov volatility regimes
│                participants.py the 8 order-flow archetypes above
├── agent/       base.py       Strategy protocol (the tournament plug point)
│                signals.py    EWMA vol, robust microprice, OFI, VPIN, markouts, arrival intensity k, shock detector
│                toxicity.py   combines the signals into a score τ ∈ [0,1], plus per-side adverse-selection costs
│                quoting.py    Avellaneda–Stoikov reservation price and spread, with a toxicity overlay
│                risk.py       independent pre-trade gate and kill switch (last line of defence)
│                order_manager.py turns target quotes into cancel/new messages, with hysteresis to keep queue priority
│                market_maker.py the adaptive agent that wires the above together
│                baselines.py  naive fixed-spread MM and plain A-S (ablation)
├── sim/         engine.py     deterministic discrete-event loop
│                scenarios.py  randomised scenario generators
│                runner.py     multi-process seed × strategy × scenario sweeps
├── analytics/   metrics.py    PnL decomposition, Sharpe, drawdown, markouts, latency percentiles
│                stats.py      paired bootstrap CIs, paired t-statistics
│                report.py     JSON, Markdown and a self-contained HTML/SVG dashboard
└── live/        adapter.py    JSON-lines stdin/stdout bridge for an external tournament engine
```

**Dependency rule.** `core` depends on nothing. `exchange` depends on `core` only. `agent` depends on `core` only; it never imports `exchange`, `market` or `sim`. That keeps the agent portable: the same object runs in the simulator, in the live adapter, or in a tournament harness.

---

## 4. Per-tick data flow

```mermaid
sequenceDiagram
    participant S as Simulator
    participant F as Fundamental
    participant P as Participants (shuffled)
    participant X as Exchange
    participant M as Market maker
    participant R as Risk gate

    S->>F: step() → V(t), jump flag
    alt jump this tick
        S->>P: snipers act first (latency edge)
    end
    loop every participant, seeded shuffle
        P->>X: submit / cancel
        X-->>X: match, STP, update ledger
    end
    S->>M: on_step(MarketView: book L1..L5, tape, own fills, position)
    M->>M: update signals → toxicity τ → target quotes
    M->>R: proposed actions
    R-->>M: approved subset (sizes clipped, rejects logged)
    M->>X: cancels first, then new orders (post-only)
    S->>S: record equity, inventory, check invariants
```

The market maker gets one decision per tick, so it reacts no faster than the tick. Snipers trade ahead of it on jump ticks. This is the realistic setting where stale quotes get picked off. The agent has to survive by reading toxicity, not by out-running anyone.

---

## 5. Market model (adversary design)

All prices are **integer ticks** and all quantities are **integer lots**. Cash is held as an integer number of tick-lots, so the ledger is exact and the zero-sum identity can be checked bit for bit.

**Fundamental value.** `V(t+1) = V(t) + σ_r · ε + J`, where `ε ~ N(0,1)`. The regime `r ∈ {calm, volatile}` follows a 2-state Markov chain. `J` is a compound-Poisson jump.

**Participants.** Each scenario draws every parameter of every participant from a range, per seed.

| Archetype | Information | Behaviour | What it attacks |
|-----------|-------------|-----------|-----------------|
| Liquidity provider | `V` with lag and noise | Ladders 3–6 levels per side, refreshes stochastically | Competes for queue position |
| Noise trader | none | Poisson market orders, random side | Source of profit |
| Informed trader | exact `V(t)` | Trades when `|V − quote| > θ` | Classic adverse selection |
| Sniper | exact `V` on jumps | IOC-sweeps every stale level | Latency / stale quotes |
| Spoofer | none | Large fake order to skew the book, trades on the other side, then cancels | Microprice-based fair value |
| Momentum | public tape | Chases recent returns | Trending inventory build-up |
| Whale | none | Occasional multi-level sweeps | Size limits / inventory caps |
| Competing MM | public book | Fixed-spread quoting | Queue competition (head-to-head) |

---

## 6. Agent decision pipeline

### 6.1 Signals (all O(1) per tick and online)

| Signal | Formula | Purpose |
|--------|---------|---------|
| Volatility σ² | EWMA of (Δmid)², floor σ_min | Spread and inventory-risk scale |
| Robust microprice | `mid + (spread/2)·I`, where `I = (B−A)/(B+A)` uses depth summed over L1..L3 with each level capped at `c` lots | Fair value that resists spoofing (one big fake order cannot move it much) |
| Order-flow imbalance | EWMA of signed aggressor volume / EWMA of total volume ∈ [−1,1] | Short-horizon alpha; leaning with informed flow |
| VPIN | Volume-bucketed `|buy − sell| / bucket` averaged over n buckets ∈ [0,1] | Flow toxicity (Easley, López de Prado, O'Hara 2012) |
| Markouts | For each own fill, `side · (mid(t+h) − price)` at h ticks, EWMA per side | Direct adverse-selection measurement on *our* fills |
| Arrival decay k | MLE of an exponential fitted to the distances (ticks from mid) that trades reach | The `k` in A-S. Implemented, but **off by default** (see §12). |
| Shock detector | `|Δmid| > z·σ`, or same-side aggressor trades spanning ≥ 4 ticks in one tick | Pull quotes, cool down |

### 6.2 Toxicity score

`τ = sigmoid(w₀ + w₁·VPIN_z + w₂·max(0, −markout)/σ + w₃·|OFI|) ∈ [0,1]`

Per-side adverse-selection cost: `AS_bid = max(0, −markout_bid)`, `AS_ask = max(0, −markout_ask)`.

### 6.3 Quotes (Avellaneda–Stoikov with a rolling horizon)

```
s        = microprice + β · OFI · σ                      (alpha-adjusted fair value)
r        = s − q · γ · σ² · H                            (reservation price, inventory skew)
δ_base   = γ · σ² · H / 2 + (1/γ) · ln(1 + γ/k)          (half-spread)
h_ask    = 0.5·(1 + OFI),  h_bid = 1 − h_ask               (which side the flow is hitting)
δ_bid    = clamp(δ_base · (1 + α·τ·(¼ + ¾·h_bid)) + w·AS_bid, δ_min, δ_max)
δ_ask    = clamp(δ_base · (1 + α·τ·(¼ + ¾·h_ask)) + w·AS_ask, δ_min, δ_max)
bid      = min(floor(r − δ_bid), touch_bid + 1)        (edge-constrained touch pricing)
ask      = max(ceil(r + δ_ask),  touch_ask − 1)
size_bid = ⌊B · clamp(1 − q/Q, 0, 1)⌋,  size_ask symmetric
```

The rolling horizon `H` replaces A-S's `(T − t)`. That removes the end-of-session effect, where an agent stops caring about inventory as `t → T`. `σ`, VPIN's bucket size, the markouts and τ are all measured online, so one frozen configuration adapts across regimes without per-scenario tuning.

**Touch pricing (Glosten–Milgrom reading).** The model price is the *worst* price we accept, where the required edge covers expected adverse selection plus inventory risk. In a competitive book, fill probability is roughly a step function of queue position. So we step in front of the others' touch by at most one tick when the edge allows. Otherwise we sit behind it, and get filled only by sweeps, which our widened price already accounts for.

**Shock mode.** When the shock detector fires, the agent cancels all quotes, sits out `C` ticks, and re-enters with the spread multiplied by `m_shock`, decaying back to normal.

### 6.4 Order management

The agent keeps a live order when `|Δprice| = 0` and the size is within ±50% of target. Re-quoting only on real changes saves message rate and, more importantly, **keeps queue priority**. Cancels always go out before new orders, so the agent never self-crosses even for a moment.

---

## 7. Risk layer and system invariants

The risk gate is a **separate object with its own state**. It is the last thing an order passes through, and it fails closed.

| ID | Invariant | Enforcement | Test |
|----|-----------|-------------|------|
| I1 | `|position| ≤ Q_max` at every instant | Worst-case gate: `q + Σopen_bid ≤ Q` and `q − Σopen_ask ≥ −Q` | Hypothesis property + every sim tick |
| I2 | Never cross own quotes, never self-trade | Bid < ask check plus exchange STP | Property + sim |
| I3 | Post-only, so the agent never pays the spread | `post_only=True` and the exchange rejects crossing orders | Unit + sim |
| I4 | Every order price lies within a collar of the reference price and is > 0 | Gate | Property |
| I5 | Order size ≤ `max_order_size`; messages/tick ≤ limit | Gate | Property |
| I6 | Kill switch: drawdown > `D_max` → reduce-only; after that `|q|` never increases | Gate state machine | Unit + sim |
| I7 | Non-finite input (NaN/inf) → no new orders (fail closed) | Gate | Unit |
| E1 | Book never crossed at rest | Matching engine | Stateful hypothesis |
| E2 | Filled qty ≤ order qty; cancelled orders never fill; no double fill | Matching engine | Stateful hypothesis |
| E3 | Zero-sum ledger: `Σcash = 0` and `Σposition = 0`, exactly (integers) | Ledger | Stateful hypothesis + sim |
| E4 | Price-time priority | Matching engine | Unit |
| S1 | Determinism: same seed and config give a bit-identical result | Seeded RNG streams per component | Test |
| S2 | Agent's internal position equals the exchange ledger | Reconciliation | Sim |

---

## 8. Evaluation methodology

- **Strategies:** `adaptive` (this design), `as_plain` (A-S with no toxicity overlay, the ablation), and `naive` (fixed symmetric spread, no skew).
- **Scenarios:** calm, volatile, toxic, flash_crash, spoofing, trending, whale, mixed_adversarial, and head_to_head, where all three strategies trade in one book.
- **Common random numbers:** for each seed, every strategy faces the same exogenous randomness. The comparison is therefore a *paired* difference, which removes most of the variance.
- **Out-of-sample:** defaults were chosen on development seeds `0–99`. The report runs on seeds from `10_000`, with scenario parameters drawn at random.
- **Statistics:** paired bootstrap 95% CIs (seeded) and paired t-statistics for `adaptive − baseline`.
- **Performance:** per-decision latency percentiles (p50/p99/p99.9) and matching-engine throughput in messages/sec under the stress workload.

---

## 9. Interfaces

```python
class Strategy(Protocol):
    name: str
    def on_step(self, view: MarketView) -> list[Action]: ...
```

`MarketView` is a frozen snapshot: tick, best levels L1..L5, trades since the last view, own fills, own open orders, position and cash. An external tournament engine can drive the agent through `python -m mm_agent serve`, which reads one JSON `MarketView` per line on stdin and writes one JSON list of actions per line on stdout.

---

## 10. Trade-offs

| Decision | Alternative | Why |
|----------|-------------|-----|
| Pure-stdlib Python runtime | numpy / Rust | Zero runtime dependencies make reproducibility trivial. At 1 decision/tick the agent is far from CPU-bound (measured p99 is in the tens of µs). The hot path is the matching engine, which section 11 addresses. |
| Integer ticks and lots | floats / Decimal | Exact zero-sum ledger, no rounding drift, faster than Decimal |
| Dict-per-level FIFO (insertion order) + sorted price list | Red-black tree, heap | O(1) cancel by id, O(1) FIFO pop, O(log L) level insert. The number of levels L is small. |
| Closed-form A-S + overlay | RL policy | Interpretable, defensible live, and no overfitting surface. RL would need far more data than one weekend and is hard to bound. |
| Single quote level per side | Ladder | Simpler worst-case risk math; a ladder is a config extension |
| Zero fees | Maker/taker schedule | Keeps the ledger integer. A rebate only helps a passive MM, so zero fees is a conservative assumption. |

---

## 11. Scalability: what breaks at 10×

| Bottleneck at 10× | Why | Remediation |
|-------------------|-----|-------------|
| Matching engine (Python object churn) | ~1–2 µs per dict op; 10× message rate saturates a core | Port `order_book.py` to Rust (PyO3) behind the same interface. Use an array-indexed price ladder (`price − base` offset) instead of a sorted list. |
| Sweep runner | Embarrassingly parallel, CPU-bound | Already multi-process. Next step is sharding across machines (Ray/K8s jobs) keyed by `(scenario, seed)`. |
| Per-fill markout queue | Grows with fill rate | Already a bounded ring buffer; horizon h caps memory at O(h · fills/tick) |
| Report generation | Equity curves stored per tick | Down-sample to a fixed number of points (already done for SVG) |
| Live adapter (JSON parsing) | JSON is slow at high message rates | Switch to binary framing (SBE/FlatBuffers); keep the `MarketView` schema |

---

## 12. Design revisions after measurement

Each change below was driven by a measured failure on the **development seeds (0–99)**. None was tuned on the evaluation seeds (≥ 10,000).

| # | Original plan | What the measurements showed | Revision |
|---|---------------|------------------------------|----------|
| R1 | Learn A-S `k` online from trade distances | Circular in a competitive book: trades happen where the market already quotes, so `k → 1/(prevailing half-spread)`, and the agent always quoted at or behind the market (fill counts collapsed) | `learn_k=False` (kept for ablation); `k` prior plus edge-constrained touch pricing |
| R2 | Shock = trades at ≥ 3 distinct prices | Fired 200–600 times per 3,000 ticks, because ordinary two-sided flow trips it | Same-side aggressor price range ≥ 4 ticks, z = 6 |
| R3 | Markout EWMA updated per fill | Lock-out: toxic burst → wide quotes → no fills → the estimate never decays → τ stuck at 0.6 after crashes | Time decay (half-life 150 ticks) in addition to per-fill updates |
| R4 | Symmetric toxicity widening + size cut | Adverse selection per lot was unchanged (0.55 vs 0.57); only volume fell | Asymmetric widening by flow direction. The grid search (`scripts/tune.py`, dev seeds, risk-adjusted objective) found that any size cut lost more spread than it saved, so `tox_size_cut = 0`. |

**Net result (out-of-sample).** The adaptive agent beats the naive MM with significance in almost every scenario. Against plain A-S it gives up 0–4% PnL in exchange for higher Sharpe and lower drawdown. That premium is the cost of the defences, and it is reported, not hidden. See `reports/report.md`.

---

## 13. Second iteration: experiments and outcomes

The goals were to (a) improve head-to-head competitiveness and (b) explain the volatile-scenario Sharpe gap seen at n = 8. Every candidate was A/B tested on development seeds with paired CIs and shipped only if it helped. The harness is the same one `scripts/tune.py` uses.

| Candidate | Hypothesis | Result | Decision |
|---|---|---|---|
| Cap the OFI lean (`alpha_max_ticks`) | A σ-scaled lean overshoots in the high-vol regime | Ablation showed `use_alpha=False` lifts volatile Sharpe, but every cap value was within noise across scenarios | Not shipped |
| No quote-pull on sweeps (`shock_pull_on_sweep=False`) | Whale sweeps are uninformed; the post-sweep thin book is the most profitable moment to quote | PnL up, Sharpe significantly down in whale and mixed_adversarial | Off by default (tournament switch) |
| Two-level ladder (`ladder_levels=2`) | A deeper level captures sweep flow at better prices, and helps in head-to-head where the competitor holds the touch | Isolated PnL up, but head-to-head PnL significantly down (−8.5k): deeper resting size absorbs the naive agent's inventory dumps | Off by default (tournament switch) |
| 32-seed out-of-sample run | The n = 8 volatile gap (−0.51 Sharpe) is noise | Confirmed: +0.42 at n = 32. Sharpe beats plain A-S in 8/8 isolated scenarios (5 significant) | `reports/extended/` |

**Takeaway for the defence.** The undercut war in head-to-head is structural. An agent that prices adverse selection into its required edge always yields the touch to one that does not. Each tool tested to "win" the touch converted protection into variance, so the agent instead competes on drawdown: −6.4k vs plain A-S head-to-head, significant.

The shock detector now records whether it fired on a *jump* or a *sweep* (`last_kind`), and the multi-level order diff (`reconcile_levels`) preserves queue priority per level. Both are covered by tests.
