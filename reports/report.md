# Evaluation report

Seeds `10000..10007` (n=8, out-of-sample), 3000 ticks per episode, 2 workers, Python 3.12.7, wall time 41.6s. PnL in tick·lots (1 tick·lot = 1 currency unit).

## Invariants

- Runs executed: **216**, runtime invariant checks: **648,216**, violations: **0**
- Max |inventory| / limit over every run: **60 / 60**
- Agent/venue position reconciliation mismatches: **0**

## Mean PnL and Sharpe per scenario

| Scenario | Adaptive (ours) PnL | Plain A-S (ablation) PnL | Naive fixed-spread PnL | adaptive Sharpe | as_plain Sharpe | naive Sharpe |
|---|---:|---:|---:|---:|---:|---:|
| calm | 10,238 | 10,269 | 6,791 | 28.45 | 28.27 | 5.63 |
| volatile | 10,074 | 10,412 | 4,549 | 22.45 | 22.96 | 2.16 |
| toxic | 8,018 | 8,110 | 5,740 | 21.92 | 20.60 | 3.38 |
| flash_crash | 8,581 | 8,779 | 3,836 | 15.06 | 13.31 | 1.42 |
| spoofing | 14,146 | 14,124 | 10,010 | 30.20 | 29.32 | 7.20 |
| trending | 10,089 | 10,359 | -4,290 | 24.58 | 22.71 | -1.78 |
| whale | 8,441 | 8,642 | 6,241 | 21.96 | 20.61 | 3.66 |
| mixed_adversarial | 14,821 | 15,489 | 11,809 | 27.94 | 23.97 | 4.88 |
| head_to_head | 13,155 | -8,712 | -40,670 | -1.81 | -1.38 | -1.47 |

## Paired comparisons (adaptive − baseline, 95% bootstrap CI)

| Scenario | vs naive: ΔPnL [CI] | win% | vs plain A-S: ΔPnL [CI] | ΔSharpe [CI] | ΔMaxDD [CI] |
|---|---|---:|---|---|---|
| calm | 3,447 [1,676, 5,590] ✓ | 100 | -31 [-102, 29] | 0.18 [-0.33, 0.67] | 2 [-10, 12] |
| volatile | 5,525 [3,990, 7,304] ✓ | 100 | -338 [-537, -171] | -0.51 [-0.91, -0.14] | -3 [-26, 23] |
| toxic | 2,278 [1,417, 3,259] ✓ | 100 | -92 [-156, -16] | 1.32 [-0.27, 3.71] | -52 [-168, 32] |
| flash_crash | 4,745 [3,393, 6,504] ✓ | 100 | -198 [-439, 6] | 1.75 [-0.43, 4.27] | -98 [-239, 49] |
| spoofing | 4,137 [976, 8,282] ✓ | 75 | 22 [-77, 127] | 0.88 [-1.57, 3.72] | -9 [-37, 28] |
| trending | 14,379 [10,823, 17,253] ✓ | 100 | -269 [-624, 51] | 1.86 [-0.25, 5.28] | -26 [-55, 1] |
| whale | 2,201 [635, 3,513] ✓ | 88 | -201 [-478, 35] | 1.35 [-0.27, 3.06] | -9 [-44, 26] |
| mixed_adversarial | 3,012 [-401, 6,338] | 62 | -668 [-1,015, -308] | 3.97 [2.15, 6.16] | -36 [-84, 9] |
| head_to_head | 53,824 [-1,454, 126,853] | 62 | 21,866 [-3,947, 70,756] | -0.42 [-2.53, 2.50] | -10,212 [-21,727, -1,069] |

✓ = adaptive better than naive, with a CI that excludes 0. A negative ΔMaxDD is better.

## Adverse-selection attribution (adaptive, mean per run)

| Scenario | Volume | Spread capture | Adverse selection | Inventory/residual | Edge/lot |
|---|---:|---:|---:|---:|---:|
| calm | 3,270 | 10,886 | -751 | 103 | 3.02 |
| volatile | 3,159 | 12,215 | -2,066 | -75 | 3.09 |
| toxic | 3,400 | 10,038 | -2,210 | 190 | 2.29 |
| flash_crash | 2,984 | 10,150 | -2,017 | 449 | 2.70 |
| spoofing | 4,633 | 15,471 | -1,476 | 151 | 2.94 |
| trending | 3,591 | 11,726 | -1,597 | -40 | 2.83 |
| whale | 2,713 | 9,432 | -1,094 | 104 | 2.99 |
| mixed_adversarial | 4,743 | 17,213 | -2,700 | 308 | 3.07 |
| head_to_head | 2,165 | 7,009 | -14,945 | 21,090 | -8.54 |

## Performance

- Agent decision latency (all runs): p50 **41.7 µs**, p99 **127.5 µs**, p99.9 **361.6 µs**
- Stress workload (3000 ticks, 5× flow): **86,824 msgs/s** through the full simulator, agent p99 **108.3 µs**
- Raw order-book microbenchmark: **149,997 ops/s** (random submit/cancel/match mix)
