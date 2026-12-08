# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_dumbbell_20261114.json`
- trace sha256: `322c166d698ecc86748a1f6065003b97fd79f79f0201b45da8fa4dc08dbde3f7`
- 生成时间: 2026-11-25T01:23:15

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | iperf 总吞吐(Mbps) | 丢包率 | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 99.97% | 99.97% | 70.31% | 29.42% | 3.00 | 0 | 0.206 | 9.71 | 1.509% | +0.0% |
| MST | 99.97% | 99.97% | 70.91% | 29.65% | 3.00 | 0 | 2.003 | 9.72 | 1.486% | +0.0% |
| CUSTOM | 64.61% | 64.61% | 41.38% | 33.21% | 3.80 | 0 | 3.648 | 10.50 | 0.000% | -35.4% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 64.61%，SPF 99.97%，相对变化 -35.4%。
- 平均跳数：CUSTOM 3.80，SPF 3.00，MST 3.00。
- 决策 p95：CUSTOM 3.648ms，SPF 0.206ms，MST 2.003ms。
- overcommit 流数：CUSTOM 0，SPF 0，MST 0。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
