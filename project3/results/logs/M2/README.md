# M2 验收与报告素材（2026-11-15）

> 环境：Python 3.9.25，Ryu 4.34，`/opt/ryu-venv/bin/python`；本目录产物
> 不需要 root/Mininet/iperf。

## 产物

| 文件 | 生成命令 | 用途 |
|---|---|---|
| `unit_tests_20261115.txt` | `./run_tests.sh 2>&1 \| tee results/logs/M2/unit_tests_20261115.txt` | 76 项单测全绿；M2 正确性证据 |
| `demo_20261115.txt` | `/opt/ryu-venv/bin/python scripts/demo_m2.py --json-out results/m2_demo.json \| tee results/logs/M2/demo_20261115.txt` | 三种策略在同一合成流序列下的路径/利用率对比 |
| `../../m2_demo.json` | 同上 `--json-out` | 机器可读的逐流路径、跳数、耗时、利用率 |

校验和：

```text
7094028ea1f09c8f93966ba89066a3550708ff96d77714825b09c8d7a57d4d4f  unit_tests_20261115.txt
a8df03d474e202a265b45038cb839b413f7f0418da600d1d1921757d264dce1f  demo_20261115.txt
42a8fc30c998c26ecbcf8c78acec67fc969d62032952404e06ade77affc42fb5  m2_demo.json
```

## 演示结论（合成负载，不是 iperf 实测）

固定 8 条流、10 Mbps 链路、同一顺序回放：

| 策略 | switch_max | switch_avg | 总跳数 | 超卖流 | 总耗时 |
|---|---:|---:|---:|---:|---:|
| SPF | 90.0% | 22.5% | 36 | 2 | 1.053 ms |
| MST | 110.0% | 25.0% | 42 | 2 | 0.701 ms |
| CUSTOM | **80.0%** | 23.3% | 38 | 2 | 2.391 ms |

要点：

- 策略 C 把交换机链路最高利用率从 SPF 的 90% 压到 80%，代价是总跳数
  36→38、平均利用率略升（22.5%→23.3%）。
- MST 强制绕树，交换机最高利用率到 110%，总跳数 42，作为基线明显更差。
- 两条流仍然 overcommit，但超卖点在**主机接入链路**（`h1->s1`、`s16->h4`），
  不是交换机间链路；这是单出口/接入带宽的硬瓶颈，正好留给 M9 局限性分析。
- 这里的负载是人工写入 `reserved_mbps` 的合成值，**不能**当作 iperf 实测
  或最终性能结论；报告性能结论必须引用 M7（同一 trace 回放）和 M8
  （16/50/100/200 节点压测）的真实 CSV/JSON。

## 报告/PPT 素材建议

1. 保留本目录的终端输出截图 + 原始 txt/json，截图只作展示，论证引用 txt/json。
2. M2 阶段截图定位为“算法行为正确性”，不要标注成“真实流量性能”。
3. 最终对比图（max/avg 利用率时间曲线、峰值/p95、跳数、耗时）在 M7/M8
   生成，届时统一放 `results/compare_*` 与 `results/complexity_*`。
4. 每次截图/导出记录：命令、profile、seed/trace、日期、Python/Ryu 版本。
