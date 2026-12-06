**Submission Header:** Problem 3 – Adversarial Market-Making Agent
**Candidate Name:** Veer Pratap Singh
**Institution & Roll Identifier:** VIT-AP | 23BCE7453
**GitHub Repository Link:** https://github.com/VeerDev-hub/yubi-challenge-adversarial-mm
**Target Commit Hash:** 62bf1b371abf67e113ea021aa4763a409f910620

### 1. Problem Definition
Quote two-sided markets and earn the spread from uninformed flow, without being bled by counterparties who know more (informed traders), act faster (snipers), or fake the book (spoofers). The agent sees only the book, the tape and its own fills. Risk limits must hold under any input.

### 2. Solution Approach with Use Case
1. `make run` builds a pinned container, runs 106 tests, then evaluates on unseen seeds.
2. Each tick the agent updates σ, a spoof-resistant microprice, OFI, VPIN, own-fill markouts and a shock detector.
3. Toxicity τ and per-side adverse-selection costs turn Avellaneda–Stoikov quotes into required edges. The agent improves the touch by at most one tick, and only while that edge holds.
4. An independent risk gate approves, clips or rejects every order.
5. Reports (`results.json`, `report.md`, `report.html`) show paired statistics against two baselines.

**Trade-offs.** A closed-form model plus an overlay instead of RL: interpretable, bounded, and with no overfitting surface. Defences cost about 0–4.5% of PnL in exchange for lower tail risk, and the report states this.

### 3. User Interface
A CLI (`evaluate | run | bench | serve`), an HTML dashboard (CI tooltips, table views, dark mode), a JSON-lines adapter for tournament engines, and GitHub Actions CI.

### 4. System Architecture & Technical Approach
`r = s − qγσ²H`, `δ = γσ²H/2 + γ⁻¹ln(1+γ/k)`. The hit side (from OFI) is widened by `1+ατ` and by measured adverse markout. Here `s` is a depth-capped microprice plus `β·OFI·σ`. The rolling horizon `H` removes end-of-day effects.

- **Order book:** each level is a dict (FIFO plus O(1) cancel), indexed by a sorted price list. Integer prices and lots give an exact ledger.
- **Simulator:** deterministic per-component RNG streams; 7 adversary types with parameters drawn per seed.
- **Runtime:** standard library only, multiprocessing for sweeps. Decisions take about 50 µs.

### 5. Invariants, Concurrency & Edge Conditions
- **I1:** |q| ≤ Q at every instant. The gate enforces `q+Σbids ≤ Q` and `q−Σasks ≥ −Q`.
- **I2/I3:** no self-cross, post-only.
- **I4/I5:** price collar, size cap, message throttle.
- **I6:** the kill switch latches reduce-only, after which |q| never grows.
- **I7:** fail closed on NaN.
- **E1–E4:** an uncrossed book, no over- or double-fills, an exactly zero-sum ledger, and price-time priority.
- **S1/S2:** determinism, and agent/venue reconciliation.

Proofs: a Hypothesis state machine checks the exchange against a shadow model; a property test lets an *adversary choose which orders fill*; every simulation asserts I1 and E1–E3 at runtime. Edge cases: empty, one-sided and 1-tick books, near-zero prices, malformed input, spoofed depth, crashes.

### 6. Empirical Benchmarks
Environment: Docker (`python:3.12.7-slim`, 2 CPUs); 8 scenarios plus head-to-head × 8 out-of-sample seeds (10000+) × 3 strategies; 3,000 ticks each. Paired 95% bootstrap CIs.

- **Vs. naive MM:** positive in 9/9 scenarios, with the CI excluding 0 in 7/9 (trending +14.4k, flash_crash +4.7k, toxic +2.3k). At n = 32 (`reports/extended/`) it is 9/9.
- **Head-to-head in one book:** adaptive +13.2k, plain A-S −8.7k, naive −40.7k.
- **Vs. plain A-S at n = 32:** Sharpe higher in 8/8 isolated scenarios (5 significant) for 0–6% of PnL. Head-to-head drawdown is −6.4k (significant).
- **Invariants:** 0 violations over 648,216 checks. Results are bit-identical between Windows and Linux.
- **Latency and throughput:** decision p50 42 µs, worst-run p99 145 µs; book 148k ops/s; stress simulator 84k msgs/s.
- **End to end:** 78–98 s on 2 CPUs with the base image cached (133 s fully cold).

### 7. Trade-Off Analysis & Scalability Limits
- Python over Rust: zero-dependency reproducibility at the cost of about 10–50× matching throughput.
- One quote level per side: keeps the worst-case risk check exact.
- Zero fees: keeps the integer ledger exact.

At 10× load the matching engine saturates a core first. Fix: a Rust/PyO3 book behind the same interface, sweeps sharded by `(scenario, seed)`, and binary framing in place of JSON. Known weakness: in head-to-head the A-S variants undercut each other tick by tick, leaving the wider-edge agent behind the touch.

### 8. AI Assistance Audit Log
Tool: Claude Code (Claude Opus 5.5) for design, code and tests; measurements drove every fix.

- **Flawed assumption:** learning the A-S `k` from trade distances is circular in a competitive book (`k` converges to one over the prevailing half-spread), so fills collapsed. Fix: edge-constrained touch pricing, `learn_k` off.
- **Subtle bug:** the markout EWMA updated only on fills; after a crash, quotes widened, fills stopped and τ froze at 0.62. Fix: time decay.
- **Bug:** the shock detector fired about 500 times per run on ordinary flow. Fix: same-side sweep range only.
