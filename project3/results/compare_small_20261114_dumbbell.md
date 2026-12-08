# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_dumbbell_20261114.json`
- trace sha256: `322c166d698ecc86748a1f6065003b97fd79f79f0201b45da8fa4dc08dbde3f7`
- 生成时间: 2026-11-19T19:23:59

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 99.54% | 99.54% | 70.32% | 26.57% | 1.00 | 0 | 1.147 | +0.0% |
| MST | 99.74% | 99.74% | 70.55% | 26.68% | 1.00 | 0 | 0.160 | +0.2% |
| CUSTOM | 86.10% | 86.06% | 54.50% | 28.90% | 1.40 | 0 | 1.530 | -13.5% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 86.10%，SPF 99.54%，相对变化 -13.5%。
- 平均跳数：CUSTOM 1.40，SPF 1.00，MST 1.00。
- 决策 p95：CUSTOM 1.530ms，SPF 1.147ms，MST 0.160ms。
- overcommit 流数：CUSTOM 0，SPF 0，MST 0。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
