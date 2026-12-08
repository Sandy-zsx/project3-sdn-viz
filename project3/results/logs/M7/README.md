> **2026-11-25 更新**：当前前端展示拓扑为 8 交换机哑铃；
> 8 交换机三策略实测 SPF 99.97%、MST 99.97%、CUSTOM 64.61%。
> 本文的 4 交换机结果保留为历史基线；演示数据见
> `results/logs/M10/dumbbell8_20261125.md` 和 `results/scenarios/dumbbell_8.json`。

# M7 对比实验（重载/轻载/哑铃现场已完成，2026-11-19）

## 产物

| 文件 | 生成命令 | 用途 |
|---|---|---|
| `unit_tests_20261118.txt` | `./run_tests.sh` | 157 项全绿；M7 首版 |
| `unit_tests_20261119.txt` | `./run_tests.sh` | 161 项通过 / 1 skip（Dumbbell Topo 需 Mininet） |
| `dry_run_20261118.txt` | `python3 benchmarks/experiment_compare.py --dry-run --seed 20261114` | 三轮计划与 trace hash |
| `dry_run_dumbbell_20261119.txt` | `--dry-run --trace ...dumbbell...` | 哑铃 5 流计划 |
| `../../results/traces/trace_20261114.json` | `python3 benchmarks/trace_gen.py --gen-trace --seed 20261114` | 30 条流、64.08s，sha256 固定 |
| `../../benchmarks/trace_gen.py` | 手工实现 | 确定性 Poisson 到达/负指数时长 trace |
| `../../benchmarks/experiment_compare.py` | 手工实现 | 同一 trace 回放 A/B/C，CSV/JSON/MD/SVG |
| `../../tests/test_experiment.py` | 手工实现 | trace 确定性、统计、图表生成 |

校验和：

```text
e9c16dcea24614bc56a6170a2990c1895118f260369791591a6529c169825c88  unit_tests_20261118.txt
f955d79fde33e2512c3cfd9dfe7d0513406e7e57dbed35cc47ebe5520767821e  unit_tests_20261119.txt
9797e160fd8b753064493ad7555289cef2e432db08bbf09fef301c1d9dd0dec1  results/traces/trace_20261114.json
26bb675848dbc81cbeeb30e2ce71c30983e5447870dee8e369dd57c7428044db  results/traces/trace_20261114_light.json
322c166d698ecc86748a1f6065003b97fd79f79f0201b45da8fa4dc08dbde3f7  results/traces/trace_dumbbell_20261114.json
```

## 离线覆盖

- M7-01：同 seed 两次 `generate_trace` 的 canonical sha256 完全一致；
  `t` 单调、源/目的不同、速率在 profile 范围、原子写无 `.tmp` 残留；
  真实文件 `trace_20261114.json` 两次生成 sha256 相同。
- M7-02：`--dry-run` 输出三轮计划（stop → reset → switch → start →
  sample 79s → stop），不访问网络。
- M7-03：`build_summary` 生成峰值/p95/均值/平均跳数/overcommit/耗时；
  CSV 字段 `strategy,ts,max_util,avg_util,active_flows`；
  SVG/Markdown 由真实采样生成。
- M7-07：`--repeat 2` 会对每个策略跑两轮并在 summary 里输出
  `repeatability.<strategy>.max_diff_pct`。
- 哑铃离线仿真：同一份 trace、同一套 RouteService（无 iperf）下，
  SPF 峰值 100%，CUSTOM 80%；`tests/test_experiment.py` 断言
  `custom_peak < spf_peak` 且 `<=85%`。真实 iperf 数据待现场跑。

## 现场结果（2026-11-18 23:29，两轮）

命令：`experiment_compare.py --seed 20261114 --repeat 2`，全部轮次
`samples>0`、`errors=[]`、`ok=true`。

| 策略 | 峰值 max | p95 max | 均值 max | 均值 avg | 平均跳数 | 决策 p95 |
|---|---:|---:|---:|---:|---:|---:|
| SPF | 100.29% | 100.17% | 79.22% | 26.48% | 3.80 | 1.086ms |
| MST | 100.29% | 100.28% | 78.52% | 28.29% | 4.40 | 2.189ms |
| CUSTOM | 100.87% | 100.54% | 78.38% | 30.02% | 4.67 | 10.053ms |

两轮峰值最大差异：SPF 0.61%、MST 0.70%、CUSTOM 0.12%。

**结论：本 trace 下三种策略峰值均约 100%，CUSTOM 没有降低峰值。**
原因是四台主机 10Mbps 接入链路先饱和；C 只把均值 max 降低约 0.84pp，
代价是 +0.87 跳、决策 p95 约 9.3 倍、25 条流选择超卖路径。
详细解读见 [`ANALYSIS.md`](ANALYSIS.md)。

> overcommit 列当前只有 CUSTOM 主动计算；A/B 的 0 不代表未超卖，
> 报告中不能直接横向比较该列。

## 轻载补充实验（2026-11-19 已跑）

目的：把端点接入链路从瓶颈位置移开，观察 C 是否能在核心链路上降低
Min-Peak。轻载 trace 已生成：

```text
results/traces/trace_20261114_light.json
12 条流，速率 1–4Mbps，平均每主机接入负载约 4.5Mbps
sha256 26bb675848dbc81cbeeb30e2ce71c30983e5447870dee8e369dd57c7428044db
```

运行（`--tag light` 避免覆盖重载结果）：

```bash
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/experiment_compare.py \
    --trace /home/lab/project3/results/traces/trace_20261114_light.json \
    --strategies spf,custom --tail 10 --tag light
```

输出：

```text
results/compare_small_20261114_light_spf.csv
results/compare_small_20261114_light_custom.csv
results/compare_small_20261114_light_summary.json
results/compare_small_20261114_light.md
results/compare_small_20261114_light.svg
```

### 轻载 4×4 结果（2026-11-19 已跑）

12 条流、1–4Mbps，三策略：SPF 73.44%、MST 73.32%、CUSTOM 73.41%
（C 相对 SPF -0.04%）；均值 max 39.10%/39.88%/39.89%；
平均跳数 3.50/4.50/3.67；决策 p95 1.534ms/0.344ms/0.434ms。结论：4×4 下 12 条流仍有主机接入
瓶颈，C 只能小幅降低均值，不能降低峰值。数据在
`results/compare_small_20261114_light_summary.json`。

**MST 状态**：轻载 4×4 已补跑 MST，summary/CSV 同时包含三种策略。

### 哑铃拓扑场景（2026-11-19 已跑）

为了把瓶颈从端点移到核心，新增 4 交换机哑铃拓扑：

- 左：h1/h2 → s1；右：h3/h4 → s3；
- 主核心 s1-s3；备核心 s1-s2-s4-s3（多两跳）；
- trace：`results/traces/trace_dumbbell_20261114.json`，
  5 条跨侧流同时到达，每条 2Mbps / 20s。

```bash
# 终端 2 用哑铃拓扑启动
/home/lab/project3/scripts/start_topology.sh \
    --profile small --topology dumbbell

# 终端 3
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/trace_gen.py \
    --gen-trace --scenario dumbbell --seed 20261114

/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/experiment_compare.py \
    --trace /home/lab/project3/results/traces/trace_dumbbell_20261114.json \
    --strategies spf,custom --tail 10 --tag dumbbell
```

**实测结果（SPF/CUSTOM/MST 同表）**：SPF 峰值 **99.54%**、
MST **99.74%**、CUSTOM **86.10%**，C 相对 SPF 降低 **13.44 个百分点**；
均值 max 70.32%→54.50%，平均跳数 1.0→1.4，决策 p95 1.147ms→1.530ms。
C 把一条 2Mbps 流从主核心 s1-s3 分到备核心 s1-s2-s4-s3，主核心利用率
从 99.54% 降到 86.10%；MST 只用一棵树，峰值与 SPF 几乎相同。

输出：

```text
results/compare_small_20261114_dumbbell_spf.csv
results/compare_small_20261114_dumbbell_custom.csv
results/compare_small_20261114_dumbbell_summary.json
results/compare_small_20261114_dumbbell.md
results/compare_small_20261114_dumbbell.svg
```

**MST 口径**：哑铃已补跑 MST（`--strategies spf,custom,mst --tag dumbbell`），
summary/CSV 同时含三种策略；轻载 4×4 也已补跑 MST，前端动画可以直接
使用重载/轻载/哑铃三套三策略数据。

## 现场运行命令（已执行）

前置：重启 Ryu + `run_project3.py`（加载新增的
`hops/compute_ms/overcommit` 状态字段），拓扑就绪。

```bash
# 生成 trace（同 seed 可重复）
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/trace_gen.py \
    --gen-trace --seed 20261114

# 先 dry-run 确认计划
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/experiment_compare.py \
    --dry-run --seed 20261114

# 正式跑 A/B/C（约 5 分钟）
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/experiment_compare.py \
    --seed 20261114

# 可重复性：同 trace 每策略两轮（约 10 分钟）
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/experiment_compare.py \
    --seed 20261114 --repeat 2
```

正式运行会生成：

```text
results/compare_small_20261114_spf.csv
results/compare_small_20261114_mst.csv
results/compare_small_20261114_custom.csv
results/compare_small_20261114_summary.json
results/compare_small_20261114.md
results/compare_small_20261114.svg
```

注意：

- 每轮开始前会 stop 并等 `max_util < 2%`；若 30s 没回落，summary 会记录
  `reset_util_before`，报告中必须说明。
- 实验进程与 Ryu 分离，不在事件循环里；不要在终端 2 同时发其他流量。
- 真实 iperf 数据，不做 Mock；若 engine `errors` 非空，该轮 `ok=false`。
