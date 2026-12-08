# M7 对比实验：small / seed 20261114

- trace: `/home/lab/project3/results/traces/trace_20261114_light.json`
- trace sha256: `26bb675848dbc81cbeeb30e2ce71c30983e5447870dee8e369dd57c7428044db`
- 生成时间: 2026-11-19T20:38:44

| 策略 | 峰值 max util | p95 max util | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 决策 p95 (ms) | iperf 总吞吐(Mbps) | 丢包率 | 峰值相对 SPF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 73.40% | 73.12% | 38.69% | 10.71% | 3.50 | 0 | 0.424 | 32.88 | 0.000% | +0.0% |
| MST | 73.41% | 73.25% | 39.28% | 12.62% | 4.50 | 0 | 1.399 | 32.88 | 0.000% | +0.0% |
| CUSTOM | 73.43% | 73.18% | 39.40% | 12.22% | 3.67 | 0 | 1.496 | 32.89 | 0.000% | +0.0% |

## 自动摘要（仅引用上表数字）

- CUSTOM 峰值 73.43%，SPF 73.40%，相对变化 +0.0%。
- 平均跳数：CUSTOM 3.67，SPF 3.50，MST 4.50。
- 决策 p95：CUSTOM 1.496ms，SPF 0.424ms，MST 1.399ms。
- overcommit 流数：CUSTOM 0，SPF 0，MST 0。

> 本文件由 `benchmarks/experiment_compare.py` 根据真实采样生成；
> 未填写的结论需要在报告中结合 CSV/SVG 再分析。
