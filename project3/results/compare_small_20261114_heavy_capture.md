# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_20261114.json`
- trace sha256: `9797e160fd8b753064493ad7555289cef2e432db08bbf09fef301c1d9dd0dec1`
- 生成时间: 2026-11-19T20:35:47

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | iperf 总吞吐(Mbps) | 丢包率 | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 100.30% | 100.10% | 85.08% | 28.49% | 3.83 | 24 | 1.089 | 120.36 | 31.777% | +0.0% |
| MST | 100.10% | 100.10% | 85.02% | 31.03% | 4.45 | 24 | 0.225 | 118.25 | 32.310% | -0.2% |
| CUSTOM | 100.14% | 100.08% | 84.89% | 32.60% | 4.79 | 23 | 1.647 | 117.08 | 32.205% | -0.2% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 100.14%，SPF 100.30%，相对变化 -0.2%。
- 平均跳数：CUSTOM 4.79，SPF 3.83，MST 4.45。
- 决策 p95：CUSTOM 1.647ms，SPF 1.089ms，MST 0.225ms。
- overcommit 流数：CUSTOM 23，SPF 24，MST 24。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
