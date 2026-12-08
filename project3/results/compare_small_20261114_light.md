# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_20261114_light.json`
- trace sha256: `26bb675848dbc81cbeeb30e2ce71c30983e5447870dee8e369dd57c7428044db`
- 生成时间: 2026-11-19T19:33:33

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 73.44% | 73.19% | 39.10% | 10.87% | 3.50 | 0 | 1.534 | +0.0% |
| MST | 73.32% | 73.04% | 39.88% | 12.86% | 4.50 | 0 | 0.344 | -0.2% |
| CUSTOM | 73.41% | 73.26% | 39.89% | 12.38% | 3.67 | 0 | 0.434 | -0.0% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 73.41%，SPF 73.44%，相对变化 -0.0%。
- 平均跳数：CUSTOM 3.67，SPF 3.50，MST 4.50。
- 决策 p95：CUSTOM 0.434ms，SPF 1.534ms，MST 0.344ms。
- overcommit 流数：CUSTOM 0，SPF 0，MST 0。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
