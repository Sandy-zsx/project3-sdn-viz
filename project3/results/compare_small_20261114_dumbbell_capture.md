# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_dumbbell_20261114.json`
- trace sha256: `322c166d698ecc86748a1f6065003b97fd79f79f0201b45da8fa4dc08dbde3f7`
- 生成时间: 2026-11-19T21:22:53

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | iperf 总吞吐(Mbps) | 丢包率 | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 99.87% | 99.87% | 70.81% | 26.74% | 1.00 | 0 | 0.205 | 9.73 | 1.478% | +0.0% |
| MST | 99.93% | 99.93% | 70.83% | 26.75% | 1.00 | 0 | 0.444 | 9.72 | 1.539% | +0.1% |
| CUSTOM | 86.16% | 86.16% | 54.53% | 28.92% | 1.40 | 0 | 0.118 | 10.50 | 0.000% | -13.7% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 86.16%，SPF 99.87%，相对变化 -13.7%。
- 平均跳数：CUSTOM 1.40，SPF 1.00，MST 1.00。
- 决策 p95：CUSTOM 0.118ms，SPF 0.205ms，MST 0.444ms。
- overcommit 流数：CUSTOM 0，SPF 0，MST 0。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
