# 汇报学习资料：Project 3 知识点与代码阅读地图

> 用途：准备答辩/汇报前快速建立知识框架。目标不是背代码，而是能解释
> “为什么这样做、数据从哪里来、代码在哪里实现、代价是什么”。

## 0. 先建立一张总图

项目是一个 **SDN 流量工程实验平台**：

```text
Mininet 建真实网络
   ↓
iperf 在主机 namespace 里发真实 UDP 流
   ↓
Ryu 控制器选路（SPF / MST / CUSTOM）并下发 OpenFlow 流表
   ↓
端口统计算每条链路利用率
   ↓
REST API / sdn-viz 展示
```

三条主线：

1. **真实流量**：不是随机数模拟流量，而是 iperf 进程 + 端口统计。
2. **算法**：A=SPF，B=MST，C=剩余带宽加权 Dijkstra。
3. **可验证**：固定 seed/trace，CSV/JSON/日志可复现，报告不写“应该可以”。

## 1. 七项任务 → 知识点 → 代码/数据

| 任务 | 需要掌握 | 代码/数据 |
|---|---|---|
| 1 流量生成 | 泊松到达、负指数时长、UDP 端口、iperf2 server/client、进程回收 | `traffic/engine.py`、`traffic/process_manager.py`、`benchmarks/trace_gen.py` |
| 2 算法设计 | Dijkstra、Min-Max、`1/ρ` 惩罚、`HOP_PENALTY`、预留带宽 | `ryu_app/algorithms/residual.py`、`ryu_app/graph.py` |
| 3 算法对比 | SPF/MST/CUSTOM 差异、峰值/均值/跳数/耗时、可重复性 | `benchmarks/experiment_compare.py`、`results/compare_*` |
| 4 复杂度 | `O((V+E)logV)`、MST 缓存、子进程压测、降级方案 | `benchmarks/bench_algorithms.py`、`docs/COMPLEXITY.md` |
| 5 局限性 | min-cut、端点瓶颈、在线贪心、突发并发、丢包 | `docs/LIMITATION.md`、`results/limitation_*` |
| 6 可视化 | OpenFlow 端口统计、累计字节差分、EWMA、历史环、REST | `ryu_app/stats.py`、`ryu_app/project3_controller.py`、`docs/API.md` |
| 7 AI 协作 | prompt、人工采纳/否决、可复现验证 | 本文 §6、项目的 `CLAUDE.md`/TODO 验收记录 |

## 2. 必须掌握的核心概念

### 2.1 SDN / OpenFlow 1.3

- **控制面与数据面分离**：Ryu 算路，OVS 按流表转发。
- **流表匹配域**：`eth_type`、`ip_proto`、`ipv4_src/dst`、`udp_dst`、`in_port`。
- **优先级**：数据流 200，默认目的流 100，table-miss 0，LLDP 0xFFFF。
- **cookie**：本项目数据流 `0x3B000000|seq`，默认流 `0x3B100000|hash`；删除只按本项目 cookie，不能碰 LLDP/table-miss。
- **PacketIn / PacketOut**：ARP 由控制器沿 BFS 树泛洪，不使用 `OFPP_FLOOD`。

代码入口：`ryu_app/project3_controller.py`、`ryu_app/flow_manager.py`。

### 2.2 拓扑发现

- LLDP 发现交换机间链路；主机发现靠 ARP/流量触发的 `EventHostAdd`。
- 启动后必须 `pingall`，否则主机位置未知，`/api/route` 返回 503。
- 拓扑事件去抖、半条链路安全闸、`_prune_bogus_hosts()` 过滤 IPv6 脏数据。
- `/api/topology` 是前端/实验的统一模型。

代码入口：`switch_enter_handler`、`link_add_handler`、`host_add_handler`、
`_recompute`、`_topo_ready`、`snapshot_api`。

### 2.3 图模型与三种算法

- `NetworkGraph`：无向物理链路、双向 measured/reserved；
  `effective = max(measured, reserved)`。
- **SPF**：静态跳数 Dijkstra，`O((V+E)logV)`，不考虑负载。
- **MST**：Kruskal/Prim 建树并缓存；单流走树路径，`O(V)`；只作为基线。
- **CUSTOM**：每流一次负载感知 Dijkstra：

```text
u_e = (L_e + d) / C_e
ρ_e = 1 - u_e
cost(e) = 1 / max(ρ_e, 0.01) + 0.2
```

饱和边 `ρ<=0` 用 `OVERCOMMIT_PENALTY=100`，仍可路由但标记超卖。

为什么 `1/ρ`：凸惩罚，越接近饱和代价增长越快；`0.2` 抑制无意义绕路。
它不是全局最优，是在线贪心，已建流不重路由。

代码入口：`ryu_app/algorithms/residual.py`、`route_service.py`、`graph.py`。

### 2.4 真实流量引擎

- 到达间隔 `Exp(mean_interarrival)`，时长 `Exp(mean_duration)`，速率均匀分布。
- 每条流先 `/api/route` 路由/下发流表，再用控制器返回的 `udp_dst` 启 iperf。
- server：`iperf -s -u -p PORT`；client：`iperf -c DST -u -b RATE -t DUR -p PORT`。
- `hard_timeout=duration+5`；到期 kill 进程并精确 `DELETE` 流。
- 防僵尸：Popen 注册表、0.5s poll、并发上限、atexit/SIGTERM、日志重定向。

代码入口：`traffic/engine.py`、`traffic/process_manager.py`、
`traffic/control_server.py`。

### 2.5 利用率统计

- 端口统计是累计字节，必须差分：
  `rate_bps=max(0,Δbytes*8)/Δt`，再 `EWMA=0.5*new+0.5*old`。
- 首轮只建基线，速率为 0；停流后必须回落。
- 交换机间链路和主机接入链路都要统计；否则看不到 h4 单出口瓶颈。
- 历史环每 2s 一个点，`/api/metrics/history` 给前端画曲线。

代码入口：`ryu_app/stats.py`、`project3_controller.py` 的
`_stats_loop`/`port_stats_reply_handler`。

### 2.6 新指标：活跃链路峰值

前端对比图新增两组柱：

```text
peak_l = max_over_samples(utilization_l)
active_l = peak_l > 0.05%
mean_active_link_peak_util = mean(peak_l for active_l)
active_links = count(active_l)
```

- `peak_max_util` 看最坏点；
- `mean_active_link_peak_util` 看活跃链路的整体峰值；
- `active_links` 是分母，必须一起展示。

P3 已在 `benchmarks/experiment_compare.py` 的
`aggregate_link_peak_metrics()` 实现，并写入场景 summary。

### 2.7 实验方法与可重复性

- profile：`small` 10Mbps、`large` 50Mbps、`wide` 100Mbps。
- 固定 seed/trace；trace 的 `sha256` 必须一致。
- 每轮开始先 stop、等利用率回落、切策略，再回放同一 trace。
- 指标：峰值、p95、均值、平均交换机跳数（完整链路跳数=+2）、overcommit、决策 p95、吞吐/丢包。
- 重载/轻载/哑铃三组结论不能混：
  - 重载：端点瓶颈，C 不削峰；
  - 轻载：差别小；
  - 哑铃（8 交换机）：C 利用备路径，峰值 99.97%→64.61%。

### 2.8 局限性

- **单出口**：所有流→h4，h4 接入链路 10Mbps 是 min-cut，峰值约 99.5%。
- **突发**：32 条流 t=0，cap=30，skipped=2；在线贪心/顺序依赖，
  C 没有优势，丢包约 15.7%。
- **贪心陷阱（离线算法推演）**：F0/F1 先占路径，F2 到达时 s4-s5=110%；
  这是 `p3_algorithm_simulation`，不是 iperf 实测，汇报时必须标注。

### 2.9 前端/可视化

- P3 只提供 API 和真实/采集数据；sdn-viz 负责页面。
- 实时：`/api/topology` 每 2s 更新链路利用率，`/api/metrics/history` 画曲线。
- 对比：一栏实时；两栏只能回放之前真实采集的逐链路数据，必须标注
  “历史回放，非实时”。
- 算法原理动画：纯前端固定示意图，不连后端，明确标注“示意图”。
- 场景数据：`results/scenarios/<id>.json`
  `samples[{t,max_util,avg_util,links{id:util}}]`。

## 3. 代码阅读顺序

### 必读（按顺序）

1. `config.py`：所有参数、profile、cookie/端口。
2. `ryu_app/graph.py`：链路容量、measured/reserved/effective。
3. `ryu_app/algorithms/spf.py`、`mst.py`、`residual.py`：
   三种算法的公式、复杂度、返回结构。
4. `ryu_app/route_service.py`：统一入口、路径评估、overcommit。
5. `ryu_app/flow_manager.py`：匹配域、优先级、cookie、默认流、精确删除。
6. `ryu_app/project3_controller.py`：
   `route_request`、`delete_flow`、`_refresh_default_flows`、stats loop。
7. `traffic/engine.py` + `process_manager.py`：
   到达/生命周期/进程安全。
8. `ryu_app/stats.py`：差分/EWMA/链路映射/历史。
9. `benchmarks/experiment_compare.py`：同一 trace 回放、summary/CSV/场景采集。
10. `benchmarks/bench_algorithms.py`：复杂度和子进程压测。
11. `docs/COMPLEXITY.md`、`docs/LIMITATION.md`、`results/logs/M7/ANALYSIS.md`：
    结论与数据来源。
12. `docs/API.md`、`docs/FRONTEND_SCENARIO_PROMPT.md`：
    API 契约和前端计划。

### 选读（按问题）

- 拓扑发现/安全闸：`project3_controller.py` 事件处理、`_topo_ready`。
- 默认流/ARP：`_flood`、`_refresh_default_flows`、`flow_manager.py`。
- 测试写法：`tests/fakes.py`、`test_flow_manager.py`、`test_engine.py`。
- 实验数据：`results/compare_*`、`results/limitation_*`、`results/scenarios/`。

## 4. 必须能背下来的数字

| 场景 | 结论 |
|---|---|
| 重载 4×4 30 流 | SPF 100.29%、MST 100.29%、C 100.87%；C 不削峰 |
| 轻载 4×4 12 流 | SPF 73.44%、MST 73.32%、C 73.41%；差别很小 |
| 哑铃（8 交换机实测） | SPF 99.97%、MST 99.97%、C **64.61%**；C 降低 35.35pp |
| 单出口 | 三策略峰值 99.54–99.65%；min-cut 10Mbps |
| 突发 | 32 流 cap30 skipped2；峰值~100%；C 无优势 |
| 100 节点复杂度 | 最差 p95 3.262ms；>50ms 用例 0 |
| 200 节点复杂度 | 最差 p95 3.839ms；RSS 17.6–22.4MB |

## 5. 常见提问与回答要点

**Q：为什么 C 在重载时没变好？**
A：瓶颈在主机接入链路。所有流都必须经过端点，C 只能改变中间路径；
端点 min-cut 无法突破。这是物理/拓扑限制，不是算法代码错。

**Q：为什么 C 在哑铃场景变好？**
A：端点不再饱和，8 交换机有主/备两条不相交路径；C 把 5 条流分散到两路，
主路径约 6Mbps、备路径约 4Mbps，峰值 99.97%→64.61%，代价是跳数 3.0→3.8。

**Q：EPS 和 HOP_PENALTY 怎么定？**
A：EPS=0.01 把剩余<1%容量视为实际饱和，使最大有限代价约100；
β=0.2 取基础边权1的20%，抑制无意义绕路。它们是启发式参数，
没有做参数扫描，不能声称最优。

**Q：为什么不是全局最优？**
A：在线逐流贪心、不重路由、不抢占、未来流未知；到达顺序会影响结果。
M9 的 burst 和 custom trap 都证明了这一点。

**Q：怎么保证真实？**
A：iperf 在 Mininet host namespace 跑；端口统计差分；固定 trace/seed；
场景 JSON 有 source/notice；算法推演单独标注，不冒充实测。

**Q：前端做到哪一步？**
A：P3 API/场景数据/提示词已完成；sdn-viz 的实时曲线、场景回放、
算法动画和局限演示按 M10 计划实施；不能把规划说成已上线。

## 6. 学习安排建议

- **第 1 天**：总图 + config/graph/三种算法 + 公式手算。
- **第 2 天**：流表/默认流/流量引擎/进程安全 + 跑一次单流。
- **第 3 天**：统计差分/实验方法 + 重载/轻载/哑铃三张表。
- **第 4 天**：复杂度/局限性 + 准备答辩问答。
- 每读一个模块，回答三个问题：输入是什么、输出是什么、失败时怎么处理。
