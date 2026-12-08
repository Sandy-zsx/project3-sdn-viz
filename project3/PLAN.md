# Project 3 —— 真实流量生成与 Min-Max 负载均衡（Ryu + Mininet）

> 依据：`PROJECT3_LOGIC_PROMPT.md`（2026-11-14 最新需求）
> 状态：规划已确认（2026-11-14），尚未开始业务编码
> 配套：`TODO_LIST.md`（逐项验收任务表）、`CLAUDE.md`（工作约束与状态）
>
> **重要**：旧的“复合权重 MST / 广播 / 动态收敛”方案已整体作废。本文只描述
> 新方向：真实 iperf 流量生成、Min-Max 负载均衡、三策略对比、复杂度/局限性分析、
> 利用率时间序列、AI 协作日志。

---

## 1. 背景与目标

Project 3 不再做“生成树广播”，而是做一个**可复现的流量工程实验平台**：

1. 用 Mininet 主机命名空间里的真实 `iperf` 进程产生 UDP 流量；
2. 流的到达服从泊松过程，持续时间服从负指数分布；
3. 控制器在流到达时实时选路并下发流表；
4. 至少实现三种策略：SPF、MST、自定义负载均衡；
5. 采集每条链路的实时利用率，暴露 REST API 给前端画曲线；
6. 用同一份流量 trace 横向对比三种策略，分析复杂度、实时性和局限性；
7. 记录 AI 协作过程。

### 1.1 需求到模块的映射

| 需求 | 交付模块 | 可验收产物 |
|---|---|---|
| 任务 1 流量生成（负指数时长、自动离去） | `traffic/engine.py`、`traffic/process_manager.py` | 真实 iperf 进程、流量日志、活跃流数 |
| 任务 2 Min-Max 负载均衡 | `ryu_app/algorithms/residual.py` | 路径决策、最大/平均利用率对比数据 |
| 任务 3 算法对比 | `benchmarks/experiment_compare.py` | 同一 trace 下 A/B/C 的 CSV/JSON/图表 |
| 任务 4 复杂度与实时性 | `benchmarks/bench_algorithms.py` | 16/50/100/200 节点耗时表、降级方案 |
| 任务 5 局限性 | `benchmarks/experiment_compare.py --scenario` | 单出口/突发场景数据与原因分析 |
| 任务 6 可视化联动 | `ryu_app/stats.py` + `/api/metrics/history` | 每 2s 的 max/avg 利用率时间序列 |
| 任务 7 AI 协作日志 | `docs/AI_COLLAB_LOG.md` | 设计迭代、prompt、采纳/否决记录 |

### 1.2 非目标（本轮不做）

- 不做复合权重（bw/delay/loss 加权）；A/B 用静态跳数权重，接口预留 `weight` 字段。
- 不做 MST 广播、断边增量修复、`/api/mst/*`（旧方案）。
- 不修改 `/home/lab/project2` 归档；复制后裁剪，不跨项目 import。
- 不修改 `/home/lab/sdn-viz`；P3 只提供与 sdn-viz 已约定一致的 REST API，联调阶段再做前端改动。
- 不在 Ryu 事件循环里跑大规模基准；压测全部离线子进程执行。

---

## 2. 运行架构

### 2.1 三个进程

```text
┌─────────────────────────────────────────────────────────────┐
│ 终端 1（普通用户，非 root）                                  │
│ /opt/ryu-venv/bin/ryu-manager --observe-links \              │
│     ryu.app.ofctl_rest ryu_app/project3_controller.py        │
│ → REST :8080                                                 │
│   /api/topology  /api/algo/switch  /api/metrics/history ...  │
│   算法、流表、端口统计、历史环都在这个进程里                  │
└─────────────────────────────────────────────────────────────┘
              ▲ HTTP（/api/route、/api/route/delete）
              │
┌─────────────────────────────────────────────────────────────┐
│ 终端 2（root，同一个 venv）                                  │
│ sudo env PYTHONPATH=/usr/lib/python3/dist-packages \         │
│     /opt/ryu-venv/bin/python topo/run_project3.py \          │
│     --profile small                                          │
│ → Mininet 4×4 + TCLink                                       │
│ → TrafficEngine（泊松到达、iperf 生命周期）                  │
│ → 控制端 127.0.0.1:8090（start/stop/status）                 │
└─────────────────────────────────────────────────────────────┘
              ▲ HTTP 代理 /api/traffic/*
              │
┌─────────────────────────────────────────────────────────────┐
│ 终端 3（可选，后期）                                         │
│ /home/lab/sdn-viz/.venv/bin/python app.py   # :8000         │
│ 浏览器 → Flask → P3 Ryu :8080                                │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 为什么是“独立引擎 + 同一个 venv”

- 需求要求“iperf 管理与 Ryu 控制器在同一个 Python 环境”。
- Mininet 2.3.0 安装在系统 `/usr/lib/python3/dist-packages`；`/opt/ryu-venv` 默认看不到。
- 已实测：`PYTHONPATH=/usr/lib/python3/dist-packages /opt/ryu-venv/bin/python -c "import mininet"` 成功；
  系统 Python 与 venv Python 都是 3.9.25，ABI 一致。
- 因此：Ryu 与“Mininet + 流量引擎”两个进程都使用 `/opt/ryu-venv/bin/python`，
  引擎进程通过 `PYTHONPATH` 加载系统 Mininet。**不同进程、同一解释器/依赖环境**。
- 不在 Ryu 进程内直接 `Popen(mnexec ...)`：Ryu 非 root 无法进入 Mininet namespace，
  且会把进程生命周期耦合进事件循环。独立引擎更稳、可单独重启。

### 2.3 端口

| 端口 | 进程 | 用途 |
|---|---|---|
| `8080` | Ryu | 全部 `/api/*`；`ofctl_rest` 的 `/stats/*` |
| `8090` | 流量引擎 | 仅监听 `127.0.0.1`，供 Ryu 代理 |
| `8000` | sdn-viz Flask（可选） | 浏览器入口 |
| `6633/6653` | Ryu | OpenFlow（Mininet `RemoteController`） |

Ryu 的 `/api/traffic/start|stop|status` 用 `eventlet.tpool.execute` 调引擎 HTTP，
避免阻塞 LLDP/ packet-in；引擎不在线时返回 `503 traffic_engine_unavailable`。

### 2.4 权限说明

- `sudo mn -c`、启动 Mininet、`TCLink` 的 `tc` 配置都需要 root，且本机 `sudo`
  需要交互密码。
- Ryu 不需要 root；`8080` 是非特权端口。
- 每次真实联调前必须清理旧 Mininet/OVS；现场验证必须由用户输入 sudo 密码。

---

## 3. 目录结构

```text
/home/lab/project3/
├── CLAUDE.md                      # 工作约束、状态、坑点
├── PLAN.md                        # 本文件
├── TODO_LIST.md                   # 逐项验收任务表
├── PROJECT3_LOGIC_PROMPT.md       # 需求原文
├── config.py                      # 唯一参数源
├── ryu_app/
│   ├── project3_controller.py     # Ryu 主应用（由 P2 复制裁剪）
│   ├── graph.py                   # 加权有向图、链路容量/负载
│   ├── algorithms/
│   │   ├── __init__.py
│   │   ├── spf.py                 # 策略 A：Dijkstra
│   │   ├── mst.py                 # 策略 B：Kruskal/Prim + 树路径
│   │   ├── residual.py            # 策略 C：剩余带宽加权 Dijkstra
│   │   └── metrics.py             # 决策耗时统计（p50/p95）
│   ├── flow_manager.py            # cookie/匹配/下发/删除/默认流
│   ├── stats.py                   # 端口统计、差分、EWMA、历史环
│   └── rest_api.py                # /api/* WSGI 路由
├── topo/
│   ├── link_metrics.py            # bw/delay/loss 单一真源
│   ├── topo_project3.py           # 4×4 网格 + TCLink + h1..h4
│   └── run_project3.py            # root 启动器：Mininet + 引擎 + pingall
├── traffic/
│   ├── __init__.py
│   ├── engine.py                  # 到达/时长/速率/并发上限/生命周期
│   ├── process_manager.py         # iperf Popen 注册表与清理
│   └── control_server.py          # 127.0.0.1:8090
├── benchmarks/
│   ├── graph_gen.py               # 复制 P2，补确定性容量/负载
│   ├── bench_algorithms.py        # 16/50/100/200 节点复杂度
│   └── experiment_compare.py      # 同一 trace 回放 A/B/C
├── tests/
│   ├── test_graph.py
│   ├── test_spf_mst.py
│   ├── test_residual.py
│   ├── test_flow_manager.py
│   ├── test_stats.py
│   ├── test_api.py
│   └── test_engine.py
├── results/
│   ├── logs/                      # iperf/现场日志
│   ├── traces/                    # 可复现流量 trace
│   ├── compare_*.csv/json
│   ├── bench_*.csv/json/svg
│   └── topology_discovered.json   # 现场快照
└── docs/
    ├── API.md
    ├── VERIFY_LIVE.md
    └── AI_COLLAB_LOG.md
```

---

## 4. 全局配置 `config.py`

### 4.1 Profile

用户可以在“小拓扑强展示”和“大拓扑多并发”之间一键切换：

```python
DEFAULT_PROFILE = "small"

PROFILES = {
    "small": {
        "link_capacity_mbps": 10,
        "flow_rate_mbps": (1, 10),
        "mean_duration_s": 10.0,
        "mean_interarrival_s": 2.0,
        "max_concurrent_flows": 30,
    },
    "large": {
        "link_capacity_mbps": 50,
        "flow_rate_mbps": (1, 10),
        "mean_duration_s": 15.0,
        "mean_interarrival_s": 0.5,
        "max_concurrent_flows": 120,
    },
    "wide": {
        "link_capacity_mbps": 100,
        "flow_rate_mbps": (1, 10),
        "mean_duration_s": 15.0,
        "mean_interarrival_s": 0.3,
        "max_concurrent_flows": 200,
    },
}
```

- `small`：16 节点、10 Mbps 链路、平均 5 条并发流，少量流量即可压出拥塞，适合快速验证。
- `large`：50 Mbps 链路 + 更短到达间隔 + 更多并发，适合大拓扑。
- `wide`：100 Mbps，用于对比“高容量下需要多少并发才拥塞”。
- 所有容量、流速率、持续时间、到达间隔、并发上限都从 profile 读取，
  **不允许在算法/引擎里写死**。

### 4.2 其他键

```python
BW_CAPACITY_MBPS    = PROFILES[DEFAULT_PROFILE]["link_capacity_mbps"]
FLOW_RATE_MBPS      = PROFILES[DEFAULT_PROFILE]["flow_rate_mbps"]
MAX_CONCURRENT_FLOWS = PROFILES[DEFAULT_PROFILE]["max_concurrent_flows"]
MEAN_DURATION_S     = PROFILES[DEFAULT_PROFILE]["mean_duration_s"]
MEAN_INTERARRIVAL_S = PROFILES[DEFAULT_PROFILE]["mean_interarrival_s"]
SEED                = 20261114

STATS_INTERVAL_S    = 2.0
HISTORY_MAXLEN      = 900          # 2s × 900 = 30min
EWMA_ALPHA          = 0.5

HOP_PENALTY         = 0.2          # 策略 C 的每跳惩罚 β
RESIDUAL_EPS        = 0.01         # 剩余带宽比例下限，防止除零
OVERCOMMIT_PENALTY  = 100.0        # 完全饱和边的有限代价
DEFAULT_STRATEGY    = "spf"

API_PORT            = 8080
ENGINE_PORT         = 8090
ENGINE_BASE         = "http://127.0.0.1:8090"

RULE_PRIORITY_DATA    = 200
RULE_PRIORITY_DEFAULT = 100
COOKIE_DATA_BASE      = 0x3B000000
COOKIE_DEFAULT_BASE   = 0x3B100000
COOKIE_MASK           = 0xFFFF0000

DUMP_PATH = "/home/lab/project3/results/topology_discovered.json"
```

### 4.3 `MAX_CONCURRENT_FLOWS` 的语义

- 引擎的硬上限：活跃流数达到上限时，新到达的流**跳过并记录**
  `[Traffic] skip arrival: max_concurrent reached`。
- 作用：
  1. 防止短时间 fork 出上百个 iperf 导致系统卡死；
  2. 支持“大拓扑 + 低带宽 + 多并发”的拥塞实验；
  3. 让“提供的负载”和“实际承载的流”可区分，报告里可以说明被跳过多少。
- 该值不是“目标并发”，只是安全阀；实际并发由到达率 × 平均时长决定。

---

## 5. 拓扑与链路指标

### 5.1 4×4 基线

沿用 Project 2 的 `topo_20nodes.py`：

| 项 | 值 |
|---|---|
| 交换机 | 16（s1..s16，row-major） |
| 交换机间链路 | 24（4 行 × 3 + 4 列 × 3） |
| 主机 | h1..h4，接在四个角 |
| 主机 IP | `10.0.0.1/24` .. `10.0.0.4/24` |
| 主机 MAC | `00:00:00:00:00:01` .. `:04` |
| 交换机链路 | TCLink，`bw=profile.link_capacity_mbps`，`delay=2ms`，`loss=0` |
| 主机接入链路 | 同样容量，用于制造/观测“目的主机接入瓶颈” |

### 5.2 `topo/link_metrics.py` 单一真源

```python
CAPACITY_MBPS = 10          # 由 config profile 注入
DELAY_MS = 2.0
LOSS = 0.0                  # 逻辑值 0..1

def link_metric(a, b):
    """返回 {'bw_mbps': ..., 'delay_ms': ..., 'loss': ...}；同一条边正反一致。"""
```

- 拓扑文件、控制器、实验脚本都从这里取值，不允许各写一份。
- `TCLink` 的 `loss` 单位是百分比：逻辑 `LOSS=0.001` 要传 `loss=0.1`。
- 若环境没有 `tc` 权限，降级为普通 `Link`，但**算法/统计仍按逻辑容量计算**；
  报告中注明“数据平面未实际注入 delay/loss”。

### 5.3 主机发现

- 交换机事件、端口事件、链路事件沿用 P2 的 `EventSwitchEnter/Leave`、
  `EventPortAdd/Delete`、`EventLinkAdd/Delete`、`EventHostAdd`。
- 主机发现是**流量驱动**的：启动 Mininet 后跑一次 `net.pingAll()`，
  ARP 包经 table-miss 送控制器，控制器学习 `(MAC, IP, dpid, port)`。
- `_prune_bogus_hosts()` 必须保留：交换机间端口上的 IPv6 ND 帧会被 Ryu 记成主机，
  按 `sw_ports` 的权威端口角色剔除。
- 拓扑未稳定（`_topo_ready()` 为假）时，`/api/route` 返回 `503`，宁可不发流。

---

## 6. 图模型

### 6.1 表示

```python
# 无向链路键：规范化端点对，避免 (u,v) / (v,u) 两份
LinkKey = tuple[str, str]          # (min(u,v), max(u,v))

class Graph:
    adj: dict[str, dict[str, Edge]]  # u -> {v: Edge}，双向各一条有向边
    edges: dict[LinkKey, Link]
    hosts: dict[str, HostLoc]        # name -> {ip, mac, switch, port}
```

- 节点名统一用 `s1..s16`、`h1..h4`，不用 dpid 做对外标识；dpid 只用于 OpenFlow。
- 每条有向边带：
  - `capacity_mbps`：来自 `link_metrics`；
  - `measured_bps`：端口统计差分 + EWMA；
  - `reserved_bps`：已准入流的带宽之和；
  - `effective_bps = max(measured_bps, reserved_bps)`：策略 C 的 `L_e`。
- 主机接入链路也进图（`h1 <-> s1`），但主机是叶子节点，路由时只作为源/目的端点。

### 6.2 拓扑到图的构建

- 只接受**双向都发现**的交换机链路（`(u,v)` 和 `(v,u)` 都在 `link_dir` 里）；
  单向链路进 `half_links`，不参与路由。
- 端口角色由 `sw_ports` 判定；`link_port[(u,v)] = (u_port, v_port)`。
- 主机位置来自 `host_loc`；未发现主机的路由请求返回 `404 host_not_found`。
- 图在每次拓扑事件后重建并缓存；算法只读快照，避免边遍历边改状态。

---

## 7. 路由算法

### 7.1 策略 A：SPF（Dijkstra，基线 1）

- 静态权重：每条边 `w=1`（跳数）。
- 算法：

```text
dist[src]=0; heap=[(0, 0, src)]        # (dist, hops, node)
while heap:
    d, h, u = heappop(heap)
    if u == dst: break
    for v in adj[u]:
        nd = d + 1
        if (nd, h+1) < (dist[v], hops[v]):
            dist[v]=nd; hops[v]=h+1; prev[v]=u; heappush((nd, h+1, v))
```

- 破平局：`(dist, hops, node_id)` 字典序，保证同一图每次结果一致。
- 复杂度 `O(E log V)`。
- 特点：不看负载，多条流会挤在同一条最短路，是“局部拥塞”的来源。

### 7.2 策略 B：MST（基线 2）

- 在静态跳数权重上计算全网最小生成树：
  - **Kruskal**：边按 `(w, u, v)` 排序，并查集合并，跳过成环边；
  - **Prim**：优先队列从 `min(node)` 开始扩展；
  - 单测要求两者总权重相等、边集可以不同但都是合法 MST。
- 拓扑/容量变化时重算一次并缓存；单流只在树上找唯一路径（BFS/父指针）。
- 复杂度：MST `O(E log E)`（缓存）+ 单流 `O(V)`。
- 特点：强制避开非树边，路径可能明显绕远；这是“代价”分析的一部分。
- 正确性注释必须写清：Kruskal 用并查集跳过成环边、Prim 用优先队列扩展，
  两者都得到最小总权重；不涉及旧的广播/断边/增量修复逻辑。

### 7.3 策略 C：剩余带宽加权 Dijkstra（用户已选）

#### 数学模型

对每条有向边 `e=(u,v)`：

```text
C_e  容量（Mbps）
L_e  已承载负载（Mbps） = max(measured_bps, reserved_bps)
d    新流需求（Mbps）

加入后利用率   u_e = (L_e + d) / C_e
剩余带宽比例   ρ_e = 1 - u_e
边代价         cost(e) = 1 / max(ρ_e, EPS) + HOP_PENALTY
               ρ_e <= 0 时 cost(e) = OVERCOMMIT_PENALTY
```

- `1/ρ` 是凸惩罚：链路越接近饱和，代价增长越快，新流会被推向更空闲的路径。
- `HOP_PENALTY=0.2` 抑制“为了 1% 空闲绕 10 跳”。
- `OVERCOMMIT_PENALTY=100` 是有限值，保证拓扑连通时一定有路可走；
  同时在响应里标记 `overcommit=true`，用于局限性分析。

#### 伪代码

```text
function route_residual(graph, src, dst, demand):
    dist = {v: +inf}; hops = {v: +inf}; prev = {}
    dist[src] = 0; hops[src] = 0
    heap = [(0.0, 0, src)]                    # (cost, hops, node)
    while heap:
        c, h, u = heappop(heap)
        if u == dst: break
        if (c, h) > (dist[u], hops[u]): continue
        for (v, e) in graph.adj[u]:
            rho = 1 - (e.load + demand) / e.capacity
            if rho <= 0:
                w = OVERCOMMIT_PENALTY
            else:
                w = 1 / max(rho, EPS) + HOP_PENALTY
            nc, nh = c + w, h + 1
            if (nc, nh) < (dist[v], hops[v]):
                dist[v], hops[v], prev[v] = nc, nh, u
                heappush(heap, (nc, nh, v))
    return reconstruct(prev, src, dst), dist[dst], hops[dst]
```

#### 复杂度

- 一次 Dijkstra，`O((V+E) log V)`；16 节点微秒级，100 节点通常 < 数毫秒。
- 单流决策不重算 MST，不枚举 K 条路径，适合在线实时路由。

#### 设计依据与代价（报告必须如实写）

- 依据：Min-Max 目标的核心是压住最高的那条链路；`1/ρ` 让“接近饱和”的边代价
  急剧上升，比“最短跳数”更可能把负载摊开。
- 代价：
  1. 它是**在线贪心**，不是全局最优；已建流不重路由，结果与到达顺序有关；
  2. 可能为了避开拥塞而增加平均路径长度（stretch）和端到端延迟；
  3. 在“所有流必须经过同一瓶颈”的场景下，`1/ρ` 无法突破 min-cut 下界，
     只能把流量堆到瓶颈上，甚至因为绕路让平均利用率更差。
- 这些正是任务 3（对比代价）和任务 5（局限性）的素材，不能隐瞒。

### 7.4 策略路由与切换语义

- `route(src, dst, demand, strategy)` 统一入口，返回：
  `{strategy, path:[host, switch..., host], switch_path, hops, cost, compute_ms, overcommit}`。
- `/api/algo/switch` 只改变**后续新流**的策略；已建流保持原路径（避免流表冲突），
  响应里明确 `existing_flows_unchanged: true`。
- 兼容别名：`baseline` → `spf`；非法值返回 `400 invalid_strategy`。
- 每次决策记录一条结构化日志 + 一条人类可读日志：
  `[Traffic] Flow h1->h4 (5Mbps) routed via [CUSTOM] path: s1->s2->s5, Time: 1.2ms`。

---

## 8. 流量生成引擎

### 8.1 随机模型

```python
interarrival = random.expovariate(1.0 / MEAN_INTERARRIVAL_S)   # 泊松到达
duration     = random.expovariate(1.0 / MEAN_DURATION_S)       # 负指数时长
rate_mbps    = random.uniform(*FLOW_RATE_MBPS)                 # 均匀速率
src, dst     = random.sample(hosts, 2)                         # 不同主机
```

- `duration` 向上取整为 iperf `-t` 的整数秒；引擎仍以浮点 deadline 为准，
  到期主动 kill，避免 iperf 实际多跑。
- 每条流分配唯一 UDP 端口（5001–5999），端口池由引擎维护；
  端口冲突时顺延，保证同源同目的的多条流有独立 5 元组。
- `MAX_CONCURRENT_FLOWS`：达到上限时跳过本次到达，记录 skipped 计数。

### 8.2 iperf 生命周期

```text
1. 生成 flow_id = f00001、端口、源/目的、速率、时长
2. POST /api/route  → 控制器选路 + 下发流表，返回 path/compute_ms
3. 目的主机：iperf -s -u -p PORT          （Host.popen，stdout→日志文件）
4. 等 0.2s 让 server 绑定端口
5. 源主机：iperf -c DST_IP -u -b RATE -t DUR -p PORT
6. 监控：poll() 每 0.5s；到期或客户端退出 → terminate/wait/kill server
7. DELETE /api/route/<flow_id> → 控制器精确删流、释放 reserved
8. 从活跃表移除，记录实际持续时间/退出码
```

- 用 iperf2（`/usr/bin/iperf` 2.1.5），命令与需求示例一致。
- iperf2 的数据面是 UDP，但控制连接是 TCP；TCP 控制流由控制器的
  priority-100 默认目的流承载（见 §9.2），不参与 UDP 策略。
- 不使用 `shell=True`；所有参数是列表，避免注入与转义问题。

### 8.3 防僵尸进程

- `flow_id -> FlowRecord` 注册表，`FlowRecord` 持有 client/server 两个 `Popen`。
- 监控线程每 0.5s `poll()`；已退出立即 `wait()` 回收并清理。
- 到期清理顺序：`terminate()` → `wait(timeout=3)` → `kill()` → `wait()`。
- `atexit` + `SIGINT`/`SIGTERM`：停止引擎时遍历注册表全量清理。
- `MAX_CONCURRENT_FLOWS` 是第二道闸。
- `psutil` 只作为“子进程树兜底”：若 `Popen` 还活着但子进程残留，
  用 `psutil.Process(pid).children(recursive=True)` 逐个 kill；未安装时跳过。
- 输出重定向到 `results/logs/flow_<id>.log`，避免 `PIPE` 写满导致子进程阻塞。
- 专项验收：启动 20 条流 → 停止 → `ps -eo stat,cmd | grep '[i]perf' | wc -l` 为 0；
  `ps` 中不出现 `Z` 状态的 iperf。

### 8.4 引擎控制端

- `traffic/control_server.py`：标准库 `ThreadingHTTPServer`，只监听 `127.0.0.1:8090`。
- `POST /start`：接受 profile/seed/参数覆盖/trace/scenario；返回实际生效配置。
- `POST /stop`：停止到达线程、kill 全部流、清理注册表。
- `GET /status`：`{running, active_flows, skipped, started_at, config, errors}`。
- Ryu 侧 `/api/traffic/*` 代理到这些端点；引擎离线返回 503。

### 8.5 trace 回放模式

- 实验用 `results/traces/trace_<seed>.json`：

```json
{"seed": 20261114, "profile": "small",
 "flows": [{"id": "f00001", "t": 0.0, "src": "h1", "dst": "h4",
            "rate_mbps": 5.2, "duration_s": 8.4}, ...]}
```

- 引擎按 `t` 依次启动流；三种策略使用**同一份 trace**，保证对比公平。
- 在线随机模式与 trace 模式共用同一套 `FlowLifecycle`，避免两套逻辑漂移。

---

## 9. 流表与转发

### 9.1 分层与标识

| 层 | 优先级 | Cookie | 匹配 | 用途 |
|---|---|---|---|---|
| 数据流 | 200 | `0x3B000000 \| seq` | `eth_type=0x0800, ip_proto=17, ipv4_src, ipv4_dst, udp_dst, in_port` | 策略选出的 UDP 路径 |
| 默认目的流 | 100 | `0x3B100000 \| hash(dst_ip)` | `eth_type=0x0800, ipv4_dst` | TCP 控制、ping、兜底 |
| table-miss | 0 | 0 | 空 | 送控制器（ARP 等） |
| LLDP | 0xFFFF | 0 | `eth_type=0x88cc` | Ryu topology 自身 |

- 删除数据流：`cookie=0x3B000000, cookie_mask=0xFFFF0000` 或按 `flow_id` 精确 cookie。
- 删除默认流：`cookie=0x3B100000, cookie_mask=0xFFFF0000`。
- 绝不按“所有流”删除，避免误删 LLDP 和 table-miss。

### 9.2 默认目的流（解决 iperf2 TCP 控制）

- iperf2 客户端先与服务器建立 TCP 控制连接（目的端口 5001），再发 UDP。
  如果只装 UDP 流，iperf 会卡在控制连接。
- 拓扑就绪后，为每个主机目的 IP 用 SPF 路径在每台交换机预装 priority-100 的
  `ipv4_dst=host_ip` 流；主机反向流量由目的主机的默认流覆盖。
- 拓扑变化时先删旧默认流（cookie mask），再重装；数据流不受影响。
- 这层默认流也让 `ping`、`iperf` 的握手在策略流之外可用。

### 9.3 ARP 与主机发现

- table-miss 把 ARP 送控制器；控制器学习源主机位置，
  沿 BFS 生成树（非 `OFPP_FLOOD`）PacketOut 广播，排除入端口。
- 启动脚本跑 `net.pingAll()`，触发主机发现；`/api/route` 解析 `h1`/`h4` 时
  优先用 `host_loc`，未发现返回 404。
- 复用 P2 的 `_flood_safe` 条件：拓扑未 settled、存在 half-link、端口角色未知时
  不发广播，宁可不转发。

### 9.4 冲突预防

- 同源同目的的不同流靠**唯一 `udp_dst`** 区分；匹配域包含 `ipv4_src/ipv4_dst/udp_dst`。
- 每跳带 `in_port`，防止同一交换机上的多路径流互相串。
- 每条流独立 cookie + `hard_timeout=duration+5`；即使控制器漏删，规则也会过期。
- 单测必须覆盖：先下发流 A，再下发同 src/dst 但不同端口的流 B，
  A 的规则仍在、B 的规则正确、两条流各自计数。

---

## 10. 利用率采集与指标

### 10.1 端口统计

- Ryu 应用启动一个 `hub.spawn(stats_loop)`，每 `STATS_INTERVAL_S=2s`：
  ```python
  req = parser.OFPPortStatsRequest(dp, 0, ofproto.OFPP_ANY, ofproto.OFPMP_PORT_STATS)
  dp.send_msg(req)
  ```
- `@set_ev_cls(ofp_event.EventOFPPortStatsReply, MAIN_DISPATCHER)` 异步处理，
  **不调用** `get_all_*` / `ofctl_rest` 的阻塞接口。
- 状态：`prev[(dpid, port_no)] = (rx_bytes, tx_bytes, monotonic_ts)`。
- 首轮只建基线，速率为 0；后续：
  ```text
  tx_bps = max(0, Δtx_bytes * 8) / Δt
  rx_bps = max(0, Δrx_bytes * 8) / Δt
  ewma = α * new + (1 - α) * old      # α = EWMA_ALPHA
  ```

### 10.2 端口到链路

- 交换机间链路：`link_port[(u,v)] = (u_port, v_port)`；
  `rate(u→v) = tx_bps[(u, u_port)]`；反向同理。
- 主机接入链路：`h1` 所在交换机端口 `p`；
  `rate(s→h) = tx_bps[(s,p)]`，`rate(h→s) = rx_bps[(s,p)]`；
  容量取 `link_metrics` 的主机链路容量。
- 这样 `h4` 的接入链路也能进入 `max_utilization`，单出口瓶颈才能被观测到。

### 10.3 链路利用率

```text
util_uv = rate(u→v) / (capacity_mbps * 1e6) * 100
util_vu = rate(v→u) / (capacity_mbps * 1e6) * 100
link.utilization = max(util_uv, util_vu)     # 全双工，取较大的方向
meta.max_utilization = max(所有链路的 utilization)
meta.avg_utilization = mean(所有链路的 utilization)
```

- 同时暴露 `rx_bps`、`tx_bps`、`capacity_mbps`，前端可自行换算。
- 利用率允许超过 100（超卖场景）；报告里明确标注，不偷偷截断。

### 10.4 路由用的负载

- 控制器维护 `reserved[(u,v)]`：准入一条流时，在路径的每条有向边上加 `rate_mbps`；
  流结束或删除时减掉。
- 路由时：`L_e = max(measured_bps[e], reserved_bps[e])`。
  - 用 `measured` 反映真实数据面；
  - 用 `reserved` 补偿“刚下发、端口统计还没到”的空窗。
- `measured` 用 EWMA 平滑，避免单次抖动导致路由震荡。

### 10.5 历史环

- `deque(maxlen=HISTORY_MAXLEN)`，每 2s 追加：

```json
{"ts": 1763000000.0, "time": "2026-11-14T10:00:00",
 "max_util": 62.5, "avg_util": 18.3,
 "max_utilization": 62.5, "avg_utilization": 18.3,
 "strategy": "custom", "active_flows": 7}
```

- 另带 `max_utilization/avg_utilization` 别名，兼容 sdn-viz 约定。
- `/api/metrics/history?limit=60` 返回最近 N 个点；`limit` 上限为 `HISTORY_MAXLEN`。

### 10.6 必须避免的错误

1. 不能把累计 `byte_count` 直接当速率画图——必须差分；首轮为 0。
2. 不能只统计交换机间链路——主机接入链路也要算。
3. 停流后利用率必须回落到接近 0；单测/现场验证都要断言“曲线下降”。
4. 端口统计回复中的端口可能已删除；查不到映射时跳过并 debug 日志，不能崩溃。
5. JSON 序列化前把 `Port.name` 等 bytes 转 `str`。

---

## 11. REST API

### 11.1 通用约定

- 统一前缀 `/api/`；错误体：

```json
{"ok": false, "error": "topology_not_ready", "message": "拓扑尚未稳定"}
```

- 状态码：`400` 参数非法；`404` 主机/流不存在；`409` 冲突；
  `503` 拓扑未就绪或流量引擎离线。
- 所有响应 `Content-Type: application/json`；`Port.name` 统一 `str`。
- `/api/topology` 与 `/topology` 两个入口共享同一份状态：
  - `/api/topology` 给新前端/实验脚本；
  - `/topology` 保持 P2/sdn-viz 的 switches/links/hosts 形状，附加利用率字段。

### 11.2 接口表

| 方法/路径 | 请求 | 返回 |
|---|---|---|
| `GET /api/health` | — | `{ok, controller, topology_ready, traffic_engine, strategy, active_flows}` |
| `GET /api/topology` | — | `nodes/links/hosts/mst_edges/meta`；链路含 `capacity_mbps/utilization/rx_bps/tx_bps`；`meta` 含 `strategy/active_flows/max_utilization/avg_utilization` |
| `GET /topology` | — | P2 兼容：`switches/links/hosts/spanning_tree/summary`，附加 `weight/utilization` |
| `POST /api/algo/switch` | `{"strategy":"spf"\|"mst"\|"custom"}` | `{ok, previous, strategy, existing_flows_unchanged:true}` |
| `GET /api/algo/status` | — | 当前策略、各策略流数、平均跳数、耗时 p50/p95 |
| `POST /api/route` | `{src,dst,rate_mbps,duration_s,flow_id}` | `{ok, flow_id, strategy, path, switch_path, hops, compute_ms, overcommit, flows_installed}` |
| `DELETE /api/route/<flow_id>` | — | `{ok, flow_id, removed}` |
| `POST /api/traffic/start` | `{profile?, seed?, mean_interarrival_s?, mean_duration_s?, flow_rate_mbps?, max_concurrent_flows?, trace?, scenario?}` | `{ok, started, config, engine}` |
| `POST /api/traffic/stop` | — | `{ok, stopped_flows, killed}` |
| `GET /api/traffic/status` | — | `{ok, running, active_flows, skipped, started_at, config, errors}` |
| `GET /api/metrics/history?limit=60` | — | `{ok, interval_s, samples:[...]}` |
| `GET /api/metrics/current` | — | 当前 max/avg 利用率、活跃流、策略、时间戳 |

- `ofctl_rest` 继续提供 `/stats/flow/<dpid>`、`/stats/port/<dpid>`，供 sdn-viz 检查器使用。
- `POST /api/topology/metrics`（手动改 bw/delay/loss）列为**可选后置**，
  不在本轮硬验收；若实现，必须明确“仅影响算法权重，不改数据面”。

### 11.3 示例

```bash
# 切换策略
curl -s -X POST http://127.0.0.1:8080/api/algo/switch \
  -H 'Content-Type: application/json' -d '{"strategy":"custom"}'

# 启动 60 秒随机流量（small profile）
curl -s -X POST http://127.0.0.1:8080/api/traffic/start \
  -H 'Content-Type: application/json' -d '{"profile":"small","seed":20261114}'

# 查看历史
curl -s 'http://127.0.0.1:8080/api/metrics/history?limit=10'

# 停止
curl -s -X POST http://127.0.0.1:8080/api/traffic/stop
```

---

## 12. 对比实验方法（任务 3）

### 12.1 公平性

- 先生成一份 trace：`results/traces/trace_<seed>.json`。
- 三种策略**回放同一份 trace**；每轮开始前：
  1. `POST /api/traffic/stop`；
  2. 等待 10–15s 让利用率回落到接近 0；
  3. 清空旧数据流（cookie mask），保留默认流；
  4. `POST /api/algo/switch`；
  5. `POST /api/traffic/start {"trace": "..."}`。
- 记录每轮的 `strategy`、trace hash、profile、开始/结束时间，写入结果 JSON。

### 12.2 指标

| 指标 | 来源 |
|---|---|
| `max_utilization` 时间序列 | `/api/metrics/history` |
| `avg_utilization` 时间序列 | 同上 |
| 峰值 / p95 / 均值 | 对时间序列聚合 |
| 平均路径跳数（stretch） | `/api/algo/status` 或每流响应缓存 |
| overcommit 流数/边数 | `/api/route` 响应 |
| 单流决策耗时 p50/p95 | 控制器 `algorithms/metrics.py` |
| 被跳过到达数 | 引擎 status |

### 12.3 产物

```text
results/
├── traces/trace_20261114.json
├── compare_small_20261114_spf.csv
├── compare_small_20261114_mst.csv
├── compare_small_20261114_custom.csv
├── compare_small_20261114_summary.json
└── compare_small_20261114.svg
```

- CSV 每行一个采样点：`strategy,ts,max_util,avg_util,active_flows`。
- summary JSON：三种策略的峰值、p95、平均跳数、overcommit、耗时、
  相对 SPF 的改善/恶化百分比。
- 报告结论必须引用这些文件中的真实数字，不能写“应该可以”。

### 12.4 可重复性

- 固定 `SEED`；同 trace 跑两遍，峰值差异应很小；
  若差异大，说明有未受控因素（如 iperf 启动抖动、端口统计相位），
  必须在报告中说明并增加预热/采样窗口。

---

## 13. 复杂度与实时性（任务 4）

### 13.1 理论

| 策略 | 复杂度 | 说明 |
|---|---|---|
| A SPF | `O((V+E) log V)` | 每流一次 Dijkstra |
| B MST | `O(E log E)` 建树（缓存）+ `O(V)` 单流 | 树只随拓扑/容量变化重算 |
| C 剩余带宽 Dijkstra | `O((V+E) log V)` | 每流一次 Dijkstra，边权依赖当前负载 |

### 13.2 实测

- `benchmarks/bench_algorithms.py` 离线运行，复用 `graph_gen.py` 生成：
  - `grid` 与 `random` 两类；
  - 16 / 50 / 100 / 200 节点；
  - 稀疏（生成树 + 少量额外边）与稠密（额外边更多）两档；
  - 每档重复 N 次，记录 p50/p95/最大值、内存峰值。
- 子进程隔离 + 超时硬杀 + CSV/JSON/SVG，复用 P2 `benchmark_dfs.py` 的骨架。
- 结果：`results/bench_<kind>_<size>.csv/json`、`results/bench_summary.svg`。

### 13.3 实时性结论与降级方案

- 16 节点：三种策略都应在亚毫秒~毫秒级；给出现场 `Time: x.xxms` 日志。
- 100 节点：以实测 p95 为准，判断是否满足“几十毫秒内”。
- 若不满足，降级方案（按优先级）：
  1. `L_e` 改为每 2s 的快照，避免每流读全局统计；
  2. 限制候选跳数（`MAX_HOPS`），超过则回退 SPF；
  3. 对 `(src,dst)` 缓存候选路径，按需重排；
  4. 高到达率时批量/周期决策，或直接回退 SPF/ECMP。
- 降级阈值必须由 benchmark 数据给出，不能拍脑袋。

---

## 14. 局限性场景（任务 5）

### 14.1 场景 1：单出口（所有流 → h4）

- 配置：`scenario=single_sink`，目的固定 `h4`；源在 `h1..h3` 中随机；
  速率和时长仍服从 profile。
- 预期：
  - h4 的接入链路容量是硬瓶颈；无论怎么绕路，所有流最终都要经过它；
  - `max_utilization` 会顶到 100%（甚至超卖）；
  - C 可能为了避开中间拥塞而选择更长路径，`avg_utilization` 和平均跳数反而变差；
  - 如果启用准入控制，C 会拒绝部分流；如果允许超卖，则丢包/时延上升。
- 分析要点：用 min-cut 解释“为什么无法突破”；用实测数据说明 C 的改善上限。

### 14.2 场景 2：突发同时到达

- 配置：`scenario=burst`，t=0 同时启动 N 条流（N 接近 `MAX_CONCURRENT_FLOWS`）。
- 观察：
  - C 的贪心顺序依赖：先到的流占好路径，后到的流被迫绕行/超卖；
  - SPF/MST 的路径固定，拥塞更集中；
  - 短时间内的 `max_utilization` 峰值和恢复时间。
- 分析要点：在线贪心没有全局重排，突发下无法达到离线最优。

### 14.3 产物

- `results/limitation_single_sink_*.csv/json`
- `results/limitation_burst_*.csv/json`
- `docs/LIMITATION.md`：场景、参数、数据、原因、改进方向。

---

## 15. 前端联调方案（任务 6，后期）

### 15.1 分工

- P3 只负责 Ryu REST API 与真实数据；前端在 `/home/lab/sdn-viz`。
- sdn-viz 已有 `TEMP_PLAN.md` T10–T14：
  - T10 P3 适配层：`/api/traffic/start|stop`、`/api/algo/switch`、`/api/metrics/history`；
  - T11 流量压测控制台；
  - T12 算法切换面板；
  - T13 利用率三段配色与告警；
  - T14 Chart.js 双折线（max/avg）。
- P3 侧先完成契约测试，再与 sdn-viz 现场联调；不在 P3 里写前端。

### 15.2 契约要点

- `GET /api/topology` 必须包含：
  - `links[].utilization`（0–100，允许 >100 时前端标注）；
  - `meta.strategy`、`meta.active_flows`；
  - 主机、端口、容量字段。
- `GET /api/metrics/history` 返回 `samples[]`，每点含
  `time/ts/max_util/avg_util/max_utilization/avg_utilization/strategy/active_flows`。
- 失败时返回统一错误体；**不做 Mock 兜底**，前端显示“P3 未就绪/引擎离线”。

### 15.3 联调步骤

1. 启动 Ryu + Mininet/引擎，curl 验证 4 个核心接口。
2. 修改 sdn-viz Flask 的 `/api/traffic/*` 代理目标（从 agent 9000 改到 Ryu 8080）。
3. `topology_service` 透传 `utilization/strategy/active_flows`；
   链路按 0–40/40–80/80–100 三段配色。
4. 加 Chart.js 本地 vendor，轮询 `/api/metrics/history`。
5. 现场验证：启动流量 → 曲线上升 → 切换策略 → 曲线变化 → 停止 → 曲线下降。
6. 记录截图、curl 输出、页面控制台错误。

### 15.4 场景对比回放（M10 追加）

除了实时曲线，前端还必须分别播放两种相反结论：

- 重载 4×4：SPF 100.29% / CUSTOM 100.87%，端点接入先饱和；
- 哑铃双核心：SPF 99.68% / CUSTOM 86.29%，C 把一条 2Mbps 流分到备核心。

需要 P3 增加每秒逐链路采样（`--capture-links`）和
`/api/experiments/scenarios[/<id>]` 只读接口，前端做时间轴回放与
逐链路三段配色。哑铃目前只测 SPF/CUSTOM，MST 未测，不能伪造曲线；
详细提示词见 `docs/FRONTEND_SCENARIO_REMINDER.md`。

---

## 16. 测试策略

### 16.1 单元测试（无需 root）

- `test_graph.py`：链路键规范化、双向边、主机接入、容量/负载。
- `test_spf_mst.py`：
  - SPF 与暴力枚举最短路对比；
  - Kruskal 与 Prim 总权重一致；
  - MST 边数 = V-1、无环、连通；
  - 树路径与独立 BFS 对比。
- `test_residual.py`：
  - 手工小图验证“空闲路径优先”；
  - 高负载边被绕开；
  - 超卖边使用 `OVERCOMMIT_PENALTY`；
  - 路径合法、无环、成本与手算一致。
- `test_flow_manager.py`：FakeDatapath 捕获 FlowMod；cookie/优先级/匹配域；
  同 src/dst 不同端口不覆盖；删除只按 mask。
- `test_stats.py`：累计字节差分、首轮 0、EWMA、链路利用率、max/avg；
  停流后回落。
- `test_api.py`：FakeReq + 绑定的 REST 方法；状态码/错误体/bytes 转 str。
- `test_engine.py`：假 Host/假 route client；到达/时长分布（统计检验）、
  并发上限、端口唯一、生命周期与清理调用。

### 16.2 集成测试（需要 root/Mininet）

- 启动 Ryu + Mininet；`pingAll`；`/api/topology` 16/24/4。
- 单流 h1→h4：路由日志、流表、利用率上升。
- 20 条并发流：`MAX_CONCURRENT_FLOWS` 生效；停止后 `ps` 无 iperf；
  流表只剩默认流/LLDP。
- 策略切换：新流走新策略，已建流不变。
- 每次测试前 `sudo mn -c`；测试后 `net.stop()`。

### 16.3 回归

- `python3 -m unittest discover -s tests`（或统一 `run_tests.sh`）。
- benchmark smoke：小规模用例能在超时内产出 CSV/JSON。
- 现场 smoke：启动 → ping → 单流 → 停止 → 快照。
- 报告/文档中的命令必须与实际脚本一致。

---

## 17. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| iperf2 的 TCP 控制连接被漏掉 | 流量起不来 | priority-100 默认目的流；先跑通单流再上并发 |
| ARP/主机发现失败 | `/api/route` 404 | table-miss + BFS 树 PacketOut + 启动 pingAll；`_prune_bogus_hosts` |
| 僵尸进程堆积 | 系统卡死/结果失真 | Popen 注册表 + 轮询回收 + 上限 + atexit/SIGTERM + 专项测试 |
| 流表互相覆盖 | 路径错乱/统计不准 | 唯一 udp_dst + 5 元组匹配 + per-flow cookie + 优先级分层 |
| 利用率画成直线 | 任务 6 直接失败 | 累计值差分 + 首轮基线 + 停流回落断言 |
| 端口统计阻塞事件循环 | LLDP/packet-in 卡顿 | 异步 `OFPPortStatsRequest` + `EventOFPPortStatsReply`；禁用 `get_all_*` |
| 策略 C 绕路过长 | 平均延迟/开销变差 | 跳数惩罚；报告中量化 stretch |
| 大拓扑 CPU 打满 | 控制器不可用 | `MAX_CONCURRENT_FLOWS`；profile 切换；离线压测；降级方案 |
| TCLink/OVS 权限 | 拓扑起不来 | 统一 root 启动；`mn -c`；文档写明交互密码 |
| Ryu→引擎代理阻塞 | 事件循环卡顿 | `eventlet.tpool.execute` + 2s timeout；引擎离线 503 |
| sdn-viz 契约漂移 | 联调反复 | 先冻结 API 契约 + 契约测试；字段/单位写进 `docs/API.md` |
| 现场数据不可复现 | 报告不可信 | 固定 seed/trace；记录命令、时间、配置；重复跑两次 |

---

## 18. 里程碑与交付物

| 里程碑 | 内容 | 主要交付物 |
|---|---|---|
| P0 文档 | PLAN/TODO/CLAUDE | 三份 Markdown |
| M0 工程基线 | config、目录、link_metrics、拓扑、graph_gen | 可离线自检的骨架 |
| M1 控制器骨架 | 复制裁剪 P2、事件/发现/安全闸、`/api/topology` | 能返回 16/24/4 的控制器 |
| M2 图模型与算法 | 加权图、SPF、Kruskal、Prim、策略 C、单测 | 算法模块 + 测试 |
| M3 流表与路由服务 | cookie/匹配、下发/删除、默认流、`/api/route` | 可按流下发路径 |
| M4 流量引擎 | 到达/时长、Popen 管理、控制端、代理 | 真实 iperf 生命周期 |
| M5 利用率与指标 | 端口统计、差分、EWMA、历史环、API | 真实利用率时间序列 |
| M6 端到端联调 | 启动脚本、单流、切换、停止、现场记录 | `docs/VERIFY_LIVE.md` |
| M7 对比实验 | trace 回放、三策略、汇总、图表 | `results/compare_*` |
| M8 复杂度 | 理论表、benchmark、100 节点、降级方案 | `results/bench_*` |
| M9 局限性 | 单出口、突发、数据、原因 | `docs/LIMITATION.md` |
| M10 前端 | 契约测试、sdn-viz 联调、曲线/控制验证 | 联调记录/截图 |
| M11 收尾 | API 文档、AI 日志、报告、回归 | `docs/API.md`、`docs/AI_COLLAB_LOG.md` |

---

## 19. 验收原则

1. **真实数据**：所有利用率、路径、耗时来自真实 Ryu/Mininet/iperf 运行；
   没有数据就写“未验证”，不写“应该可以”。
2. **逐项验收**：按 `TODO_LIST.md` 一次做一项；用户确认后才把状态改为 ✅。
3. **可复现**：固定 seed/trace/profile；记录命令、版本、时间。
4. **可解释**：每个算法结论都要能回答“为什么”，而不只是“结果是多少”。
5. **安全边界**：不修改 P2 归档/sdn-viz；不删除非本项目 cookie 的流；
   不在事件循环跑重基准；不无上限 fork iperf。
