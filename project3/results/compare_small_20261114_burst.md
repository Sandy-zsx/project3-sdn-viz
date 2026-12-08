# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_burst_20261114.json`
- trace sha256: `f30dde5d6c92ad1a3be8baaad64d5c4436d51c0af9a67625f49d982225c4b2b4`
- 生成时间: 2026-11-19T20:18:31

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | iperf 总吞吐(Mbps) | 丢包率 | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 100.00% | 99.90% | 51.12% | 22.06% | 3.60 | 10 | 2.179 | 18.69 | 14.931% | +0.0% |
| MST | 100.11% | 99.92% | 54.04% | 23.94% | 5.00 | 11 | 1.122 | 17.50 | 16.670% | +0.1% |
| CUSTOM | 100.01% | 99.97% | 52.96% | 23.43% | 3.67 | 10 | 2.793 | 19.86 | 15.738% | +0.0% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 100.01%，SPF 100.00%，相对变化 +0.0%。
- 平均跳数：CUSTOM 3.67，SPF 3.60，MST 5.00。
- 决策 p95：CUSTOM 2.793ms，SPF 2.179ms，MST 1.122ms。
- overcommit 流数：CUSTOM 10，SPF 10，MST 11。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
