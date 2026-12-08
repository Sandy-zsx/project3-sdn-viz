# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_single_sink_20261114_light.json`
- trace sha256: `057f96b27a68640dad27078117c006fc77f4eb746faa60f66c7cccb2f6b66ea5`
- 生成时间: 2026-11-19T19:55:34

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | iperf 总吞吐(Mbps) | 丢包率 | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 99.63% | 99.32% | 51.46% | 10.13% | 3.75 | 6 | 0.619 | 25.05 | 1.534% | +0.0% |
| MST | 99.65% | 99.38% | 51.63% | 14.15% | 5.73 | 5 | 1.209 | 23.12 | 3.563% | +0.0% |
| CUSTOM | 99.54% | 99.44% | 49.66% | 10.42% | 3.73 | 5 | 1.386 | 23.30 | 3.105% | -0.1% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 99.54%，SPF 99.63%，相对变化 -0.1%。
- 平均跳数：CUSTOM 3.73，SPF 3.75，MST 5.73。
- 决策 p95：CUSTOM 1.386ms，SPF 0.619ms，MST 1.209ms。
- overcommit 流数：CUSTOM 5，SPF 6，MST 5。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
