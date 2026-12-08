# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_20261114.json`
- trace sha256: `9797e160fd8b753064493ad7555289cef2e432db08bbf09fef301c1d9dd0dec1`
- 生成时间: 2026-11-18T23:29:00

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 100.29% | 100.17% | 79.22% | 26.48% | 3.80 | 0 | 1.086 | +0.0% |
| MST | 100.29% | 100.28% | 78.52% | 28.29% | 4.40 | 0 | 2.189 | +0.0% |
| CUSTOM | 100.87% | 100.54% | 78.38% | 30.02% | 4.67 | 25 | 10.053 | +0.6% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 100.87%，SPF 100.29%，相对变化 +0.6%。
- 平均跳数：CUSTOM 4.67，SPF 3.80，MST 4.40。
- 决策 p95：CUSTOM 10.053ms，SPF 1.086ms，MST 2.189ms。
- overcommit 流数：CUSTOM 25，SPF 0，MST 0。

## 可重复性（同 trace 多轮峰值差异）

- CUSTOM: peaks=[100.86589984659642, 100.74637742898025], max_diff=0.12%
- MST: peaks=[100.29293568036448, 100.99398707203801], max_diff=0.70%
- SPF: peaks=[100.28690851870795, 100.89674992508262], max_diff=0.61%

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。

## 图表

![max utilization](compare_small_20261114.svg)

## 结果解读

完整解读见 `results/logs/M7/ANALYSIS.md`。核心结论：本 trace 下三种策略
峰值都在 100% 附近（端点接入链路饱和），CUSTOM 没有降低峰值；其代价是
平均跳数 +0.87、决策 p95 约 9.3 倍、overcommit 25 条。两轮峰值差异
<1%，结果可重复。
