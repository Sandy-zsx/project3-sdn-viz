# M9 局限性场景：单出口与突发

> 环境：Ryu 4.34 / Mininet 2.3.0 / OVS 2.17.12 / iperf 2.1.5。
> 数据全部来自真实 iperf + 端口统计，不是 Mock。
> 现场时间：2026-11-19；最终结果文件：
> `results/limitation_single_sink_*`、`results/limitation_burst_*`。

## 1. 单出口（single_sink）

- trace：`results/traces/trace_single_sink_20261114_light.json`；
- 12 条流、速率 1–3Mbps、平均时长 10s，目的固定 h4；

| 策略 | 峰值 max | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | iperf 总吞吐 | 丢包率（有报告流） |
|---|---:|---:|---:|---:|---:|---:|---:|
| SPF | 99.63% | 51.46% | 10.13% | 3.75 | 6 | 25.05Mbps | 1.53% |
| MST | 99.65% | 51.63% | 14.15% | 5.73 | 5 | 23.12Mbps | 3.56% |
| CUSTOM | 99.54% | 49.66% | 10.42% | 3.73 | 5 | 23.30Mbps | 3.10% |

- 三种策略峰值都约 99.5%，C 无法降低 h4 接入链路利用率；
- 流结束后利用率约 **7.1s** 回落到 <10%；
- iperf 报告覆盖 10–11/12 条流，吞吐是这些流的客户端报告之和，
  不是全网容量证明。

### 为什么无法突破（min-cut）

所有流目的都是 h4，h4 接入链路容量 `C=10Mbps`。任何路径都必须经过
这条边，因此最大流 ≤ 10Mbps：

```text
util_h4 = 到达 h4 的聚合速率 / 10Mbps
```

聚合需求超过 10Mbps 后：

- 利用率 >100%（允许超卖，不截断）；
- 路由只能改变“到 h4 之前”的路径，不能增加最后一公里容量；
- C 的 `1/ρ` 在 h4 接入边饱和后只会把流量推到更长的绕路，无法改变
  h4 的聚合速率，甚至增加跳数和丢包（实测 C 丢包 3.10% vs SPF 1.53%）。

## 2. 突发（burst）

- trace：`results/traces/trace_burst_20261114.json`；
- 32 条流 `t=0`，每条 1–2Mbps、20s；引擎并发上限 30，`skipped=2`；
- 引擎对同一 `t` 的流并行启动（8 worker），但控制器逐条选路/装流表，
  实际活跃流有一个爬升过程；这是**受控 burst**，不是严格零偏斜。

| 策略 | 峰值 max | 均值 max | 均值 avg | 平均跳数 | overcommit 流 | 跳过 | iperf 吞吐 | 丢包率 | 恢复时间* |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| SPF | 100.00% | 51.12% | 22.06% | 3.60 | 10 | 2 | 18.69Mbps | 14.93% | 10.1s |
| MST | 100.11% | 54.04% | 23.94% | 5.00 | 11 | 2 | 17.50Mbps | 16.67% | 10.1s |
| CUSTOM | 100.01% | 52.96% | 23.43% | 3.67 | 10 | 2 | 19.86Mbps | 15.74% | 8.1s |

\* 恢复时间：从峰值到 `max_util <10%` 的采样间隔；采样周期 1s。
iperf 报告覆盖 14–16/30 条流（其余在引擎到期 kill 前没有 server report），
吞吐/丢包只能作为“有报告流”的统计，不能当作全网总量。

### 为什么 C 会变差

1. 在线贪心没有全局重排：先到流占好路径，后到流只能接受剩余带宽或
   超卖；决策顺序影响结果。
2. 多流同时争用主机接入链路，端点再次成为瓶颈。
3. C 为避开高利用率边会增加跳数，路径变长占用更多链路，放大拥塞和
   丢包；实测 C 的丢包 15.74%，不低于 SPF 的 14.93%。
4. 没有准入控制/QoS 时，控制器只能靠 `MAX_CONCURRENT_FLOWS` 跳过
   后续到达（本次 skipped=2），不能保证已接纳流的体验。

## 3. A/B/C 对比结论

- 单出口：三种策略峰值几乎相同（99.54%–99.65%），C 的均值 max 略低
  （49.66% vs 51.46%），但丢包更高；末端瓶颈下 Min-Peak 无法突破。
- 突发：三种策略峰值都约 100%，C 没有削峰；C 的丢包 15.74%、
  MST 16.67%、SPF 14.93%，C 没有优势，且平均跳数比 SPF 多 0.07。
- 对比哑铃双核心（C 99.54%→86.10%）：当瓶颈在核心且存在备路径时
  C 才有效；当瓶颈在最后一公里或突发排队时，纯控制器路由不够。
- 改进方向：准入控制、QoS 队列/优先级、预留带宽、已建流重路由、
  端点扩容；不能只靠控制器层选路。

## 4. 复现命令

```bash
# 单出口
/opt/ryu-venv/bin/python benchmarks/trace_gen.py --gen-trace \
    --scenario single_sink --seed 20261114 --flows 12 \
    --rate-min 1 --rate-max 3 \
    --out results/traces/trace_single_sink_20261114_light.json
/opt/ryu-venv/bin/python benchmarks/experiment_compare.py \
    --trace results/traces/trace_single_sink_20261114_light.json \
    --strategies spf,mst,custom --tail 10 --tag single_sink_light

# 突发（32 条 t=0，cap=30，skipped=2）
/opt/ryu-venv/bin/python benchmarks/trace_gen.py --gen-trace \
    --scenario burst --seed 20261114 --flows 32 --duration 20 \
    --rate-min 1 --rate-max 2
/opt/ryu-venv/bin/python benchmarks/experiment_compare.py \
    --trace results/traces/trace_burst_20261114.json \
    --strategies spf,mst,custom --tail 25 --startup-grace 0.02 --tag burst
```
