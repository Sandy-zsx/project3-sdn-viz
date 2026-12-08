# M9 局限性场景（2026-11-19 完成）

## 产物

| 文件 | 用途 |
|---|---|
| `../../docs/LIMITATION.md` | 场景、参数、min-cut、burst 数据、原因、改进 |
| `../../results/limitation_single_sink_{spf,mst,custom}.csv` | 单出口三策略采样 |
| `../../results/limitation_single_sink_summary.json` | 单出口汇总 |
| `../../results/limitation_burst_{spf,mst,custom}.csv` | 突发三策略采样 |
| `../../results/limitation_burst_summary.json` | 突发汇总 |
| `preliminary_limitation_burst_*` | 旧串行启动数据（仅留作问题定位） |
| `../../results/traces/trace_single_sink_20261114_light.json` | 12 流、1–3Mbps、全→h4 |
| `../../results/traces/trace_burst_20261114.json` | 32 流、t=0、1–2Mbps/20s |
| `../../benchmarks/trace_gen.py` | single_sink / burst 场景生成 |
| `../../traffic/engine.py` | trace 同 t 并行启动 + 路由 503 重试 |
| `unit_tests_20261119.txt` | 166 项通过 / 1 skip |

## 单出口

| 策略 | 峰值 | 均值 max | 平均跳数 | overcommit | 吞吐 | 丢包 |
|---|---:|---:|---:|---:|---:|---:|
| SPF | 99.63% | 51.46% | 3.75 | 6 | 25.05Mbps | 1.53% |
| MST | 99.65% | 51.63% | 5.73 | 5 | 23.12Mbps | 3.56% |
| CUSTOM | 99.54% | 49.66% | 3.73 | 5 | 23.30Mbps | 3.10% |

min-cut：所有流必须经过 h4 的 10Mbps 接入链路，峰值无法低于需求/10；
三种策略都约 99.5%，C 无法削峰。停止后约 7.1s 回落。

## 突发

32 条 `t=0` 流，cap=30，`skipped=2`；引擎并行启动同 t 流，
但控制器逐条选路，存在活跃流爬升。

| 策略 | 峰值 | 均值 max | 平均跳数 | overcommit | 吞吐 | 丢包 | 恢复 |
|---|---:|---:|---:|---:|---:|---:|---:|
| SPF | 100.00% | 51.12% | 3.60 | 10 | 18.69Mbps | 14.93% | 10.1s |
| MST | 100.11% | 54.04% | 5.00 | 11 | 17.50Mbps | 16.67% | 10.1s |
| CUSTOM | 100.01% | 52.96% | 3.67 | 10 | 19.86Mbps | 15.74% | 8.1s |

C 在突发下没有削峰，丢包不低于 SPF；这验证在线贪心顺序依赖和端点瓶颈。
iperf 报告覆盖 14–16/30 条流，吞吐/丢包只统计有报告流。

## 测试

```text
Ran 166 tests
OK (skipped=1)

158eec35dc1b6b4820c8ef1b8d3cc4e8d548248b0a3715789d23a5970c38c987  unit_tests_20261119.txt
```
