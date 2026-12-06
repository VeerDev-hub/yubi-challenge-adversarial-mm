# Evaluation report

Seeds `10000..10031` (n=32, out-of-sample), 3000 ticks per episode, 12 workers, Python 3.12.7, wall time 53.8s. PnL in tick·lots (1 tick·lot = 1 currency unit).

## Invariants

- Runs executed: **864**, runtime invariant checks: **2,592,864**, violations: **0**
- Max |inventory| / limit over every run: **60 / 60**
- Agent/venue position reconciliation mismatches: **0**

## Mean PnL and Sharpe per scenario

| Scenario | Adaptive (ours) PnL | Plain A-S (ablation) PnL | Naive fixed-spread PnL | adaptive Sharpe | as_plain Sharpe | naive Sharpe |
|---|---:|---:|---:|---:|---:|---:|
| calm | 9,855 | 9,851 | 7,339 | 28.74 | 28.26 | 6.52 |
| volatile | 8,838 | 9,002 | 4,950 | 20.77 | 20.35 | 2.43 |
| toxic | 9,126 | 9,209 | 5,963 | 22.18 | 21.27 | 3.53 |
| flash_crash | 8,592 | 8,823 | 5,063 | 13.40 | 12.46 | 1.60 |
| spoofing | 12,922 | 12,885 | 9,273 | 27.98 | 27.63 | 6.31 |
| trending | 10,119 | 10,355 | -5,637 | 23.48 | 21.91 | -1.99 |
| whale | 10,693 | 10,937 | 7,839 | 24.70 | 22.78 | 4.64 |
| mixed_adversarial | 13,068 | 13,883 | 9,400 | 24.11 | 22.20 | 3.95 |
| head_to_head | 4,900 | -2,799 | -18,889 | -2.24 | -1.13 | -0.43 |

## Paired comparisons (adaptive − baseline, 95% bootstrap CI)

| Scenario | vs naive: ΔPnL [CI] | win% | vs plain A-S: ΔPnL [CI] | ΔSharpe [CI] | ΔMaxDD [CI] |
|---|---|---:|---|---|---|
| calm | 2,516 [1,688, 3,431] ✓ | 97 | 3 [-54, 56] | 0.48 [0.26, 0.70] | 1 [-4, 6] |
| volatile | 3,889 [2,747, 5,038] ✓ | 84 | -164 [-254, -79] | 0.42 [-0.02, 0.89] | -9 [-22, 4] |
| toxic | 3,163 [2,296, 4,098] ✓ | 91 | -83 [-185, 14] | 0.91 [0.21, 1.72] | -35 [-74, 0] |
| flash_crash | 3,529 [1,837, 5,268] ✓ | 78 | -231 [-546, 46] | 0.94 [-0.35, 2.14] | -111 [-214, -10] |
| spoofing | 3,649 [2,190, 5,294] ✓ | 78 | 37 [-38, 116] | 0.35 [-0.56, 1.26] | -5 [-20, 11] |
| trending | 15,756 [13,627, 17,680] ✓ | 100 | -236 [-402, -78] | 1.57 [0.61, 2.71] | -10 [-31, 12] |
| whale | 2,854 [1,723, 4,109] ✓ | 88 | -244 [-396, -114] | 1.92 [1.06, 2.83] | -12 [-31, 7] |
| mixed_adversarial | 3,667 [2,304, 4,931] ✓ | 81 | -815 [-1,206, -524] | 1.91 [0.74, 3.19] | -34 [-78, 7] |
| head_to_head | 23,789 [3,810, 48,481] ✓ | 47 | 7,699 [-3,082, 24,000] | -1.12 [-2.05, -0.04] | -6,433 [-11,327, -2,232] |

✓ = adaptive better than naive, with a CI that excludes 0. A negative ΔMaxDD is better.

## Adverse-selection attribution (adaptive, mean per run)

| Scenario | Volume | Spread capture | Adverse selection | Inventory/residual | Edge/lot |
|---|---:|---:|---:|---:|---:|
| calm | 3,351 | 10,517 | -779 | 116 | 2.91 |
| volatile | 3,115 | 10,706 | -1,917 | 50 | 2.75 |
| toxic | 3,274 | 10,870 | -1,875 | 130 | 2.72 |
| flash_crash | 2,861 | 10,427 | -1,944 | 109 | 2.89 |
| spoofing | 4,273 | 14,257 | -1,496 | 161 | 2.92 |
| trending | 3,406 | 11,742 | -1,487 | -136 | 2.96 |
| whale | 3,314 | 11,730 | -1,193 | 157 | 3.07 |
| mixed_adversarial | 4,407 | 15,531 | -2,707 | 244 | 2.84 |
| head_to_head | 2,121 | 6,265 | -9,903 | 8,538 | -3.33 |

## Performance

- Agent decision latency (all runs): p50 **65.7 µs**, p99 **491.1 µs**, p99.9 **1897.2 µs**
- Stress workload (3000 ticks, 5× flow): **46,530 msgs/s** through the full simulator, agent p99 **313.9 µs**
- Raw order-book microbenchmark: **76,447 ops/s** (random submit/cancel/match mix)
