# Project 3 完整报告

## 真实流量下的 SDN Min-Max 负载均衡：SPF / MST / 剩余带宽加权 Dijkstra 的设计、实现与边界

> 环境：Ryu 4.34，Mininet 2.3.0，Open vSwitch 2.17.12，iperf 2.1.5，
> Python 3.9.25。实验数据来自真实 iperf 进程与 OpenFlow 端口统计；
> 离线算法推演单独标注，不冒充实测。
>
> 配套材料：
> `docs/API.md`、`docs/COMPLEXITY.md`、`docs/LIMITATION.md`、
> `docs/VERIFY_LIVE.md`、`docs/PRESENTATION_SCRIPT.md`、
> `docs/PRESENTATION_PPT_PLAN.md`。

---

## 摘要

本项目实现了一个可复现的 SDN 流量工程实验平台，并在真实 UDP 流量下比较
三种路由策略：

- A：SPF，静态跳数最短路径；
- B：MST，基于最小生成树的树路径；
- C：CUSTOM，剩余带宽加权 Dijkstra。

核心结论是：

1. 在 4×4 网格重载场景，瓶颈先出现在主机接入链路，三种策略峰值都接近
   100%，CUSTOM 无法降低峰值，反而增加跳数和决策耗时；
2. 轻载 4×4 仍受端点限制，三者差异很小；
3. 在 8 交换机哑铃双核心场景，端点不再饱和、核心存在两条不相交路径，
   CUSTOM 把峰值从 99.97% 降到 **64.61%**（降低 35.35 个百分点），
   代价是平均交换机跳数 3.0→3.8、决策 p95 0.21ms→3.65ms；
4. 在单出口和突发场景，CUSTOM 无法突破 min-cut 或在线贪心/并发限制；
5. 离线压测中，100 节点最差 p95 3.262ms、200 节点最差 3.839ms，
   满足“几十毫秒内完成路由决策”的要求（仅指算路，不含流表安装 RTT）。

因此，CUSTOM 不是一个“永远更好”的算法，而是一个**有条件有效**的
Min-Peak 启发式：它需要剩余带宽信息、核心备路径和可接受的路径/计算代价；
端点瓶颈和突发排队需要准入控制、QoS 和容量规划共同解决。

---

## 1. 需求与任务映射

| 需求 | 本项目的实现 | 主要产物 |
|---|---|---|
| 1. 真实流量生成 | Mininet 主机内 iperf；泊松到达、负指数时长、自动清理 | `traffic/engine.py`、`results/traces/*` |
| 2. Min-Max 算法设计 | 剩余带宽加权 Dijkstra，`1/ρ + β` | `ryu_app/algorithms/residual.py` |
| 3. 算法对比 | A/B/C 同一 trace 回放；峰值/均值/跳数/耗时/丢包 | `results/compare_*`、`results/logs/M7/` |
| 4. 复杂度与实时性 | 理论推导 + 16/50/100/200 节点子进程压测 | `docs/COMPLEXITY.md`、`results/complexity.md` |
| 5. 局限性 | 单出口、突发、贪心陷阱（推演） | `docs/LIMITATION.md`、`results/limitation_*` |
| 6. 可视化联动 | 2s 端口统计、REST、逐链路场景数据、前端计划 | `ryu_app/stats.py`、`results/scenarios/` |
| 7. AI 协作日志 | 由作者单独撰写，记录 prompt/方案/采纳/否决 | `docs/AI_COLLAB_LOG.md`（作者自行补写） |

---

## 2. 系统架构

### 2.1 进程划分

```text
Mininet + iperf（root，数据面）
        │ OpenFlow
        ▼
Ryu 控制器（非 root，REST 8080）
        │ HTTP/JSON
        ▼
sdn-viz（Flask 8000，展示面）
```

- **数据面**：Mininet 建立主机与交换机，iperf 在主机 network namespace 中
  发 UDP 流；OVS 按 Ryu 下发的流表转发。
- **控制面**：Ryu 负责拓扑发现、路由决策、流表下发、端口统计。
- **展示面**：REST API 提供拓扑、利用率、流量控制、场景数据；
  sdn-viz 负责页面。
- **流量引擎**：独立于 Ryu 事件循环，避免 iperf 生命周期和 HTTP 调用
  阻塞 LLDP/packet-in。

### 2.2 关键工程约束

- Ryu 事件循环中禁止 `get_all_*` 阻塞 RPC；
- 端口统计使用异步 `OFPPortStatsRequest` + `EventOFPPortStatsReply`；
- Ryu 到引擎的 HTTP 代理使用 `eventlet.tpool` + 2s 超时；
- 数据流 priority 200，默认流 priority 100，table-miss 0，LLDP 0xFFFF；
- 删除只按本项目 cookie/mask，绝不误删 LLDP/table-miss；
- 拓扑未就绪、half-link、端口未知时 fail-closed 503。

---

## 3. 真实流量生成

### 3.1 为什么用 iperf

iperf 在真实 socket 上运行 server/client：

```text
目的主机：iperf -s -u -p PORT
源主机：  iperf -c DST_IP -u -b RATE -t DURATION -p PORT
```

- 数据面用 **UDP**：无连接、不重传，能打出指定速率；超过链路容量时
  真实丢包，适合观察拥塞和超卖；
- 控制面用 **TCP**：iperf2 客户端先通过 TCP 与目的端口握手，再发 UDP。
  因此 UDP 数据流表覆盖不到 TCP 控制连接，必须预装 priority-100 的
  按目的 IP 默认流；
- 若全部使用 TCP，拥塞控制会自动降速，无法观察“算法把链路打满”的效果。

### 3.2 流量模型

- 到达间隔：`Exp(MEAN_INTERARRIVAL_S)`，形成泊松到达；
- 持续时间：`Exp(MEAN_DURATION_S)`；
- 每条流速率：`U(FLOW_RATE_MIN, FLOW_RATE_MAX)`；
- 源/目的：从真实主机中随机取两台不同主机；
- 每流唯一 UDP 端口 `5001–5999`，先 `/api/route` 再启 iperf；
- 到期：kill server/client，按精确 cookie 删除流。

### 3.3 进程安全

- Popen 注册表按 `(flow_id, role)` 索引；
- 每 0.5s `poll()` 回收已退出子进程；
- `terminate → wait(3s) → kill → wait`；
- `MAX_CONCURRENT_FLOWS` 硬上限；
- `atexit` / SIGTERM 全量清理；
- 不使用 `shell=True`，日志重定向到文件避免管道阻塞。

现场稳定性结果：300 秒 soak 峰值 9 条活跃流，stop 后无 iperf、无僵尸；
20 条并发 burst 后 16 台交换机无 priority-200 残留。

---

## 4. 三种路由策略

### 4.1 SPF（A）

- 静态边权 `w=1`；
- Dijkstra + 二叉堆；
- 复杂度 `O((V+E) log V)`；
- 不感知负载，适配静态拓扑，但会把流量集中到最短路径。

### 4.2 MST（B）

- Kruskal（排序 + 并查集）或 Prim（二叉堆）建最小生成树；
- 树只在拓扑/权重变化时重算并缓存；
- 单流走树上唯一路径，复杂度 `O(V)`；
- 避免非树边，路径可能绕远；树不利用环路上的备路径。

### 4.3 CUSTOM（C）

对每条有向链路：

```text
C_e：容量
L_e = max(measured_e, reserved_e)
d：新流需求

u_e = (L_e + d) / C_e
ρ_e = 1 - u_e
cost(e) = 1 / max(ρ_e, EPS) + HOP_PENALTY
ρ_e <= 0 时：cost(e) = OVERCOMMIT_PENALTY
```

默认参数：

```text
EPS = 0.01
HOP_PENALTY = 0.2
OVERCOMMIT_PENALTY = 100
```

设计依据：

- `L_e=max(measured,reserved)` 解决“刚下发、统计还没到”的空窗；
- `1/ρ` 是凸惩罚，越接近饱和代价增长越快；
- `HOP_PENALTY` 抑制无意义绕路；
- `OVERCOMMIT_PENALTY` 有限值，保证全饱和时仍有路可走，同时暴露超卖。

单流流程：

```text
读内存负载 → 算边权 → 一次 Dijkstra → 评估 max_util/overcommit
→ reserved += d → 下发 priority 200 流表
流结束：按精确 cookie 删除 → reserved -= d
```

复杂度：

- 算所有边权：`O(E)`；
- Dijkstra：`O((V+E)logV)`；
- 路径评估：`O(V)`；
- 总计 `O((V+E)logV)`；
- 端口统计每 2s 异步采集，算路只做 `O(1)` 内存读取，不把采集开销
  乘进每流。

CUSTOM 是在线贪心启发式，不是全局最优：已建流不重路由、不抢占、
未来流量未知、决策顺序会影响结果。

### 4.4 参数说明

`EPS=0.01` 把“剩余不足 1% 容量”视为实际饱和，并使最大有限代价与
`OVERCOMMIT_PENALTY=100` 同量级；`HOP_PENALTY=0.2` 取基础边权 1 的 20%，
用于抑制过度绕路。二者是**启发式默认值**，本项目未做完整参数扫描，
报告不声称其为最优参数。

---

## 5. 控制器与流表实现

### 5.1 拓扑发现

- LLDP 发现交换机间链路；
- 主机发现依赖 ARP/流量触发的 `EventHostAdd`；
- 启动后 `pingall` 触达 ARP，否则主机位置未知，`/api/route` 503；
- `_prune_bogus_hosts()` 过滤交换机端口上的 IPv6 脏数据；
- 半条链路存在时拒绝转发/路由（fail-closed）。

### 5.2 流表分层

| 层 | priority | cookie | match | 用途 |
|---|---:|---|---|---|
| 数据流 | 200 | `0x3B000000\|seq` | IPv4 + UDP + src/dst + 唯一 udp_dst + in_port | 策略路径 |
| 默认目的流 | 100 | `0x3B100000\|hash` | IPv4 + ipv4_dst | iperf TCP 控制/ping |
| table-miss | 0 | 0 | 空 | ARP/未知包送控制器 |
| LLDP | 65535 | 0 | LLDP | 拓扑发现，不碰 |

- 默认流按目的主机 IP 预装，承载 iperf TCP 控制连接；
- 数据流每跳带 `in_port`，同源同目的不同 `udp_dst` 可共存；
- 删除数据流使用精确 cookie + `cookie_mask=0xFFFFFFFF`；
- 重装默认流只删 default cookie，不碰数据流/LLDP/table-miss。

### 5.3 REST API

详见 `docs/API.md`。核心接口：

```text
GET  /api/health
GET  /api/topology
GET  /topology
GET  /api/algo/status
POST /api/algo/switch
POST /api/route
DELETE /api/route/<flow_id>
POST /api/traffic/start|stop
GET  /api/traffic/status
GET  /api/metrics/current
GET  /api/metrics/history?limit=N
GET  /api/experiments/scenarios
GET  /api/experiments/scenarios/<id>
```

统一错误体 `{ok:false,error,message}`；离线/未就绪 503，不做 Mock。

---

## 6. 利用率采集

- 每 `STATS_INTERVAL_S=2s` 向每台交换机发异步端口统计请求；
- 首轮只建基线（速率 0）；
- 后续差分：

```text
rate_bps = max(0, Δbytes * 8) / Δt
EWMA = 0.5 * new + 0.5 * old
```

- 交换机间链路和主机接入链路都统计；否则单出口瓶颈不可见；
- 链路利用率 = 双向速率较大值 / 容量 ×100，允许 >100（超卖）；
- 历史环每 2s 记录 `max_util/avg_util/strategy/active_flows`；
- 场景采集额外记录每条链路的逐秒 utilization。

新增对比指标：

```text
peak_l = max_over_samples(utilization_l)
active_l = peak_l > 0.05%
mean_active_link_peak_util = mean(peak_l for active_l)
active_links = count(active_l)
```

注意：`0.05%` 是很低的阈值，接近零的链路也会进入分母。例如重载 MST
的 19 条活跃链路中有 6 条峰值仅 0.06%，会把 mean_active 从约 82.45%
拉低到 69.44%。因此报告同时给出 `active_links` 和中位数，不把该均值
单独当作“优劣”结论。

---

## 7. 实验方法与数据

### 7.1 可复现性

- 固定 profile/seed/trace；trace hash 见各结果文件；
- 每轮：stop → 等利用率回落 → 切策略 → 回放同一 trace；
- 两轮重复，峰值差异 <1%；
- 结果文件：CSV/JSON/MD/SVG/日志均在 `results/`；
- 单元测试：`./run_tests.sh` 当前 **176 项通过 / 1 项环境跳过**。

### 7.2 重载 4×4

30 条流、64.08s：

| 策略 | peak max | mean_active | active_links | 平均交换机跳数 |
|---|---:|---:|---:|---:|
| SPF | 100.29% | 93.63% | 16 | 3.80 |
| MST | 100.29% | 69.44% | 19 | 4.40 |
| CUSTOM | 100.87% | 71.53% | 28 | 4.67 |

结论：

- 峰值都在 100% 左右，C 没有降低峰值；
- 每台主机接入链路平均承载约 13Mbps > 10Mbps，端点先饱和；
- MST 的 mean_active 受 6 条 0.06% 近零链路影响；以 0.1% 为阈值时
  MST mean_active=82.45%，CUSTOM=71.53%，CUSTOM 在活跃链路的整体
  分布上更好，但峰值仍受端点限制。

跳数口径：h1→h4 是 6 个交换机跳、8 个完整链路跳；30 条 trace 中
22 条相邻角对是 3 交换机跳，8 条对角是 6 交换机跳，
`(22×3+8×6)/30=3.80`。完整链路跳数 = 交换机跳数 + 2。

### 7.3 轻载 4×4

12 条流、1–4Mbps：

| 策略 | peak max | mean_active | active_links | 平均交换机跳数 |
|---|---:|---:|---:|---:|
| SPF | 73.44% | 42.70% | 16 | 3.50 |
| MST | 73.32% | 56.67% | 13 | 4.50 |
| CUSTOM | 73.41% | 30.88% | 24 | 3.67 |

峰值仍约 73%，端点接入链路仍是限制因素，差异很小。

### 7.4 8 交换机哑铃（当前展示拓扑）

拓扑（`sdn-viz/topology_specs/p3_dumbbell.json`）：

- 8 交换机 s1..s8；
- h1/h2→s1，h3/h4→s6；
- 主路径 s1-s2-s4-s6；
- 备路径 s1-s3-s7-s8-s5-s6；
- 全部链路 10Mbps。

trace：5 条跨侧流，每条 2Mbps/20s。

| 策略 | peak max | mean_active | active_links | 平均交换机跳数 | 决策 p95 | iperf 吞吐 | 丢包 |
|---|---:|---:|---:|---:|---:|---:|---:|
| SPF | 99.97% | 72.54% | 7 | 3.00 | 0.206ms | 9.71Mbps | 1.51% |
| MST | 99.97% | 72.68% | 7 | 3.00 | 2.003ms | 9.72Mbps | 1.49% |
| CUSTOM | **64.61%** | 52.02% | 12 | 3.80 | 3.648ms | 10.50Mbps | 0.00% |

结论：

- 5 条流总需求约 10Mbps，端点接入没有饱和，瓶颈在核心；
- SPF/MST 把所有跨侧流压在主路径，峰值接近 100%；
- CUSTOM 把 5 条流分散到两条不相交路径，主路径约 6Mbps、备路径约
  4Mbps，峰值降低 **35.35 个百分点**；
- 代价：平均交换机跳数 3.0→3.8，决策 p95 0.21ms→3.65ms；
- 4 交换机哑铃的旧结果（C 86.10%）保留为历史基线，不与当前 8 交换机
  数据混用。

结果文件：`results/scenarios/dumbbell_8.json`、
`results/compare_small_20261114_dumbbell8_summary.json`、
`results/logs/M10/dumbbell8_20261125.md`。

---

## 8. 复杂度与实时性

### 8.1 理论

| 策略 | 复杂度 | 说明 |
|---|---|---|
| SPF | `O((V+E)logV)` | 每流一次 Dijkstra |
| MST | 建树 `O(ElogE)`（或 `O(ElogV)`）+ 单流 `O(V)` | 树缓存；单流树路径 |
| CUSTOM | `O((V+E)logV)` | 每流一次负载感知 Dijkstra |

### 8.2 实测

`benchmarks/bench_algorithms.py`：16/50/100/200 节点，grid/random，
稀疏/稠密，每用例重复 100 次，子进程隔离、30s 超时。

| 规模 | 最差 p95 |
|---|---:|
| 100 节点 | 3.262ms（grid/dense/custom） |
| 200 节点 | 3.839ms（grid/dense/custom） |
| 超过 50ms 的 100 节点用例 | 0 |

RSS 约 17.6–22.4MB；MST 冷重算 0.2–2.2ms。

### 8.3 实时性判定

把“几十毫秒”保守取为 **≤50ms**：100/200 节点所有用例 p95 ≤3.839ms，
**满足流到达后的实时路由决策要求**。

边界：上述数据是控制器内 `RouteService.route` 的算路时延，不含
Ryu→交换机的 OpenFlow 流表安装 RTT；端到端建流时延需另行测量，不能
把 3.84ms 直接当作端到端建流时间。

降级方案：负载快照、最大跳数限制、路径缓存、必要时回退 SPF。

完整数据：`docs/COMPLEXITY.md`、`results/bench_algorithms.csv`、
`results/complexity.md`、`results/bench_summary.svg`。

---

## 9. 局限性分析

### 9.1 单出口（真实 iperf）

12 条流全部→h4，h4 接入链路 10Mbps：

| 策略 | peak max | 均值 max | 平均交换机跳数 | overcommit | 吞吐 | 丢包 |
|---|---:|---:|---:|---:|---:|---:|
| SPF | 99.63% | 51.46% | 3.75 | 6 | 25.05Mbps | 1.53% |
| MST | 99.65% | 51.63% | 5.73 | 5 | 23.12Mbps | 3.56% |
| CUSTOM | 99.54% | 49.66% | 3.73 | 5 | 23.30Mbps | 3.10% |

min-cut：所有流都必须经过 h4 的 10Mbps 接入链路，最大流 ≤10Mbps。
三种策略峰值都约 99.5%，C 无法削峰；停止后约 7.1s 回落。

### 9.2 突发（真实 iperf）

32 条流 `t=0`，并发上限 30，`skipped=2`：

| 策略 | peak max | 均值 max | 平均交换机跳数 | overcommit | 吞吐 | 丢包 |
|---|---:|---:|---:|---:|---:|---:|
| SPF | 100.00% | 51.12% | 3.60 | 10 | 18.69Mbps | 14.93% |
| MST | 100.11% | 54.04% | 5.00 | 11 | 17.50Mbps | 16.67% |
| CUSTOM | 100.01% | 52.96% | 3.67 | 10 | 19.86Mbps | 15.74% |

CUSTOM 没有优势，丢包不低于 SPF；恢复约 8–10s。原因是逐流贪心、
到达顺序依赖、端点拥塞，以及没有准入控制/QoS。

### 9.3 贪心陷阱（算法推演，非实测）

6 交换机、10 条链路、10Mbps；F0=4Mbps、F1=5Mbps、F2=6Mbps。
P3 算法推演结果：

- SPF/MST：F1 留在 X，峰值 90%，F2 的 s4-s5 为 60%；
- CUSTOM：F1 改到 Y，F2 到达时 s4-s5=110%，1 条流超卖；
- CUSTOM 的 mean_active 可能更低、active_links 更多，
  但峰值和最坏点更差。

该场景来自 `source: p3_algorithm_simulation`，
`notice: P3 算法推演 · 非实测`，不能与真实 iperf 数据混为一谈。
它说明的是逐流贪心、无未来信息、无重路由/抢占，不是物理 min-cut。

---

## 10. 可视化与前端

### 10.1 P3 已提供的接口

- `/api/topology`：每条链路 utilization、容量、收发速率；
- `/api/metrics/history`：每 2s 一个点；
- `/api/traffic/start|stop|status`：真实流量控制；
- `/api/experiments/scenarios[/<id>]`：逐链路场景回放数据；
- 场景 summary 含 `peak_max_util`、`mean_active_link_peak_util`、
  `active_links`。

### 10.2 展示规划

- 实时拓扑和曲线：当前策略的真实利用率；
- 场景回放：重载/轻载/8 交换机哑铃的逐链路动画；
  两栏回放必须标“历史回放，非实时”；
- 算法原理动画：固定示意小拓扑，纯前端，不连后端；
- CUSTOM 局限演示：专用漏斗/单出口拓扑 + all→h4 实时 trace。

当前状态：P3 的 API、场景数据、提示词已完成；sdn-viz 的页面改造
按 M10 计划推进，报告中不把计划中的页面写成已上线。

---

## 11. 结论与后续工作

### 11.1 结论

1. **真实流量与可复现实验已经建立**：iperf 进程、端口统计、固定 trace、
   CSV/JSON/SVG/日志均可追溯。
2. **CUSTOM 有条件有效**：
   - 8 交换机哑铃：99.97%→64.61%，降低 35.35pp；
   - 重载/轻载 4×4：端点接入瓶颈，C 不能削峰；
   - 单出口/突发：C 无优势，需要准入控制/QoS。
3. **实时性**：100 节点最差 p95 3.262ms、200 节点 3.839ms，
   满足毫秒级算路；端到端建流需另算流表安装 RTT。
4. **工程取舍**：局部最优不等于全局最优；C 的收益来自“核心有备路径”，
   代价是更长路径和更高计算开销。

### 11.2 后续工作

- 完成 sdn-viz 实时/回放/算法动画联调；
- 统一 Mininet 数据面（P3 引擎整合到 sdn-viz agent）并保持单数据面；
- 增加准入控制/QoS/已建流重路由；
- 扩展 8 交换机哑铃、单出口、突发等场景的重复实验；
- 补充参数敏感性（`HOP_PENALTY`、`RESIDUAL_EPS`）和更大规模的实时性测试；
- 完成最终全量回归与交付材料整理。

---

## 附录 A：关键复现命令

```bash
# 单元测试
./run_tests.sh

# 生成固定 trace
/opt/ryu-venv/bin/python benchmarks/trace_gen.py \
    --gen-trace --seed 20261114

# A/B/C 对比
/opt/ryu-venv/bin/python benchmarks/experiment_compare.py \
    --trace results/traces/trace_20261114.json \
    --strategies spf,mst,custom --tail 10 --tag heavy_capture \
    --capture-links --scenario-id heavy_4x4 \
    --scenario-name "重载 4×4" --topology-name grid

# 复杂度压测
/opt/ryu-venv/bin/python benchmarks/bench_algorithms.py

# 场景 API
curl -s http://127.0.0.1:8080/api/experiments/scenarios
curl -s http://127.0.0.1:8080/api/experiments/scenarios/dumbbell_8
```

## 附录 B：关键代码 1——CUSTOM 边权与路由

`ryu_app/algorithms/residual.py`：

```python
def edge_cost(link, src, dst, demand_mbps=0.0,
              beta=None, eps=None, overcommit_penalty=None):
    """策略 C 的单向边代价；返回值有限，饱和边也允许继续走。"""
    beta = config.HOP_PENALTY if beta is None else float(beta)
    eps = config.RESIDUAL_EPS if eps is None else float(eps)
    overcommit_penalty = (config.OVERCOMMIT_PENALTY
                          if overcommit_penalty is None
                          else float(overcommit_penalty))
    demand = max(0.0, float(demand_mbps))
    load = link.effective_mbps(src, dst) + demand
    utilization = load / link.capacity_mbps
    residual = 1.0 - utilization
    if residual <= 0:
        return overcommit_penalty
    return 1.0 / max(residual, eps) + beta


def residual_route(graph, src, dst, demand_mbps=0.0,
                   beta=None, eps=None, overcommit_penalty=None):
    """策略 C 的单流路径：把负载权重交给 Dijkstra。"""
    src, dst = normalize_node(src), normalize_node(dst)
    started = now_ms()

    def weight_fn(_graph, u, v, link):
        return edge_cost(link, u, v, demand_mbps,
                         beta=beta, eps=eps,
                         overcommit_penalty=overcommit_penalty)

    dist, prev = dijkstra(graph, src, dst, weight_fn=weight_fn)
    elapsed = now_ms() - started
    path = reconstruct_path(prev, src, dst)
    if path is None:
        return PathResult(strategy="custom", src=src, dst=dst,
                          compute_ms=elapsed, reason="no_path")

    max_util, overcommit, _ = evaluate_path(graph, path, demand_mbps)
    return PathResult(
        strategy="custom", src=src, dst=dst, path=path,
        cost=dist.get(dst, 0.0), compute_ms=elapsed,
        overcommit=overcommit, max_utilization=max_util)
```

关键点：

- `link.effective_mbps` 已经是 `max(measured, reserved)`；
- `edge_cost` 的计算是 `1/max(ρ,EPS)+β`，饱和边返回有限惩罚；
- `residual_route` 只是把 `weight_fn` 传给通用 Dijkstra，算法结构仍是
  `O((V+E)logV)`。

## 附录 C：关键代码 2——流表分层与端口统计

### C.1 cookie 与 match

`ryu_app/flow_manager.py`：

```python
def data_cookie(flow_seq):
    return config.COOKIE_DATA_BASE | (int(flow_seq) & 0xFFFF)


def default_cookie(dst_ip):
    digest = zlib.crc32(str(dst_ip).encode("utf-8")) & 0xFFFF
    return config.COOKIE_DEFAULT_BASE | digest


def data_match(src_ip, dst_ip, udp_dst, in_port=None):
    match = {
        "eth_type": 0x0800,
        "ip_proto": 17,
        "ipv4_src": str(src_ip),
        "ipv4_dst": str(dst_ip),
        "udp_dst": int(udp_dst),
    }
    if in_port is not None:
        match["in_port"] = int(in_port)
    return match


def default_match(dst_ip):
    # 默认流只匹配目的 IP，承载 iperf2 的 TCP 控制连接和 ping
    return {"eth_type": 0x0800, "ipv4_dst": str(dst_ip)}
```

### C.2 累计字节差分与 EWMA

`ryu_app/stats.py`：

```python
def handle_reply(self, msg):
    dpid = msg.datapath.id
    now = self.clock()
    for stat in msg.body:
        key = (dpid, int(stat.port_no))
        rx_bytes = int(getattr(stat, "rx_bytes", 0))
        tx_bytes = int(getattr(stat, "tx_bytes", 0))
        prev = self.prev.get(key)
        self.prev[key] = (rx_bytes, tx_bytes, now)
        if prev is None:
            continue                      # 首轮只建基线，速率为 0
        delta_s = now - prev[2]
        if delta_s <= 0:
            continue
        raw_rx = max(0, (rx_bytes - prev[0]) * 8.0) / delta_s
        raw_tx = max(0, (tx_bytes - prev[1]) * 8.0) / delta_s
        old = self.rates.get(key, {"rx_bps": 0.0, "tx_bps": 0.0})
        alpha = config.EWMA_ALPHA
        self.rates[key] = {
            "rx_bps": alpha * raw_rx + (1.0 - alpha) * old["rx_bps"],
            "tx_bps": alpha * raw_tx + (1.0 - alpha) * old["tx_bps"],
        }
```

关键点：

- 端口统计是累计字节，必须先差分，不能直接画累计值；
- 首轮 `prev is None` 时速率保持 0；
- EWMA 让曲线平滑，但停流后仍会回落。
