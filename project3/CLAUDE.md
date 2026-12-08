# Project 3 — 真实流量生成 · Min-Max 负载均衡（Ryu + Mininet）

> 需求原文：[PROJECT3_LOGIC_PROMPT.md](PROJECT3_LOGIC_PROMPT.md)
> 实施方案：[PLAN.md](PLAN.md)
> 逐项任务：[TODO_LIST.md](TODO_LIST.md)
> 状态：P0 文档、M0 工程基线、M1 控制器骨架、M2 图模型与算法、M3 流表与
> 路由服务、M4 流量引擎、M5 利用率与指标、M6 端到端联调、M7 对比实验
> 均已验收（M7 重载/轻载/哑铃、M8 复杂度、M9 单出口/突发现场数据，
> 2026-11-19）。M10 前端联调：P3 场景 API 与提示词第一版已完成，
> 哑铃逐链路数据待采集，待确认提示词细节。

## 项目目标（对应需求 7 个任务）

1. **真实流量生成**：Mininet 主机命名空间内跑 `iperf`，到达服从泊松过程，
   持续时间服从负指数分布，到期自动 kill 并删流。
2. **负载均衡算法**：自主设计策略 C，目标压低全网最大链路利用率（Min-Max），
   并说明设计依据。
3. **算法对比**：SPF（A）/ MST（B）/ 自定义（C）在同一份随机流量 trace 上对比
   最大利用率、平均利用率、路径长度、计算耗时与代价。
4. **复杂度与实时性**：分析 A/B/C 复杂度，离线压测 16/50/100/200 节点，
   判断流到达时能否在几十毫秒内完成路由，给出降级方案。
5. **局限性**：设计单出口/突发场景，用真实数据证明 C 也会变差并解释原因。
6. **可视化联动**：Ryu 每 2s 采集链路利用率，暴露 REST；前端画利用率时间曲线。
7. **AI 协作日志**：记录 prompt、AI 方案、人工采纳/否决与理由。

> **旧方案已作废**：Project 3 不再做“复合权重 MST / 广播 / 动态收敛”，
> 不再提供旧的生成树/广播接口。不要把旧任务混进本轮实现。

## 硬约束（必须遵守）

1. **只用真实流量**：不允许用随机数/假数据冒充 iperf 结果；没有现场数据就写“未验证”。
2. **算法在 Ryu 侧**：路由决策、策略切换、利用率、流表都在控制器；前端只调 API。
3. **三种策略可在线切换**：`spf` / `mst` / `custom`；切换只影响新流，
   已建流保持原路径（避免流表冲突），响应里明确说明。
4. **策略 C 的公式与理由**：`cost(e)=1/max(ρ_e,EPS)+HOP_PENALTY`，
   `ρ_e=1-(L_e+d)/C_e`；代码注释和报告都要写清“为什么这样设计”和“代价是什么”。
5. **利用率必须是差分**：端口统计返回累计字节，必须用 `Δbytes*8/Δt/容量`；
   首轮只建基线（0）；停流后曲线必须回落。禁止把累计值直接画图。
6. **不阻塞 Ryu 事件循环**：禁止 `get_all_*` 阻塞 RPC；端口统计用异步
   `OFPPortStatsRequest` + `EventOFPPortStatsReply`；Ryu→流量引擎的 HTTP 代理走
   `eventlet.tpool`，不让 WSGI 请求卡住 LLDP/packet-in。
7. **流表分层与防冲突**：数据流 priority 200 + 唯一 `udp_dst` + 5 元组 + per-flow cookie；
   默认流 priority 100；只按本项目 cookie/mask 删除，绝不碰 LLDP（cookie 0）和 table-miss。
8. **进程安全**：iperf 用严格 `Popen` 注册表管理，轮询回收，`MAX_CONCURRENT_FLOWS` 硬上限，
   `atexit`/SIGTERM 全量清理；禁止 `shell=True`；不允许僵尸进程堆积。
9. **同一 Python 环境**：Ryu 与 Mininet/流量引擎都使用 `/opt/ryu-venv/bin/python`；
   引擎进程通过 `PYTHONPATH=/usr/lib/python3/dist-packages` 加载系统 Mininet。
   Ryu 非 root（8080），Mininet/引擎 root（8090）。
10. **fail-closed**：拓扑未就绪、存在 half-link、端口角色未知时，`/api/route` 返回
    503，宁可不发流，不做“猜测式”转发。
11. **压测离线**：大规模复杂度/对比实验用子进程离线跑，不在 Ryu 事件循环里做重基准。
12. **复制不跨项目 import**：P2 与 sdn-viz 都是只读参考；复制到 P3 后裁剪，
    不加 `sys.path` 指向 P2，不做软链接，不修改归档。
13. **现场数据可复现**：固定 seed/trace/profile，记录命令、版本、时间；
    报告里不写“应该可以”。
14. **一次一项**：按 `TODO_LIST.md` 推进，完成一项标 `[~] 待验收`，用户确认后才改
    `[x] 已验收`；未验收不得勾选。

## 环境

| 组件 | 版本/路径 |
|---|---|
| Ryu | 4.34，`/opt/ryu-venv/bin/ryu-manager` |
| Python | 3.9.25（venv 与系统同版本） |
| Mininet | 2.3.0，系统 `/usr/lib/python3/dist-packages`；venv 需 `PYTHONPATH` |
| Open vSwitch | 2.17.12 |
| iperf | 2.1.5（`/usr/bin/iperf`）；iperf3 3.9 备用 |
| psutil | 未安装；计划 `pip install psutil`，未装时纯 `Popen` 兜底 |
| REST | Ryu `8080`；流量引擎 `127.0.0.1:8090`；sdn-viz Flask `8000` |
| 权限 | `sudo` 需要交互密码；`mn -c`、OVS、TCLink 都要 root |

### 启动命令

```bash
# 终端 1：控制器（非 root）
/opt/ryu-venv/bin/ryu-manager --observe-links \
    ryu.app.ofctl_rest /home/lab/project3/ryu_app/project3_controller.py

# 终端 2：拓扑 + 流量引擎（root，同一个 venv）
# 顺序：先 sudo mn -c，再启动 Ryu，最后启动本脚本；不要在 Ryu 启动后再 mn -c。
sudo env PYTHONPATH=/usr/lib/python3/dist-packages \
    /opt/ryu-venv/bin/python /home/lab/project3/topo/run_project3.py \
    --profile small --no-cli
# M7 哑铃实验：追加 --topology dumbbell（4 交换机，双核心路径）

# 仅调试拓扑、不启流量引擎时仍可用 Mininet CLI：
# cd /home/lab/project3
# sudo mn --custom /home/lab/project3/topo/topo_project3.py \
#     --topo project3 --controller remote --link tc

# 终端 3（可选）：前端
/home/lab/sdn-viz/.venv/bin/python /home/lab/sdn-viz/app.py
```

每次真机验证前：`sudo mn -c`。启动后先 `curl` 验证，再让前端画图。

## 架构决策（已确认）

1. **独立流量引擎 + 同一个 venv**：Mininet/引擎是 root 进程，Ryu 是非 root 进程；
   两者都跑 `/opt/ryu-venv/bin/python`。不把 iperf 塞进 Ryu 事件循环。
2. **策略 C**：剩余带宽加权 Dijkstra（用户选定），一次 `O((V+E)logV)`，
   不做二分/枚举；代价与局限性在报告中量化。
3. **容量/流量规模两套 profile**：`small`（10 Mbps 链路，默认）与
   `large`（50 Mbps + 更多并发）/`wide`（100 Mbps）；全部在 `config.py`。
4. **`MAX_CONCURRENT_FLOWS` 必须存在**：防止 iperf 爆炸；也是大拓扑拥塞实验的阀门。
5. **P3 不写前端**：sdn-viz 是前端；P3 只保证 API 契约与真实数据。

## 目录约定

```text
project3/
├── config.py
├── ryu_app/
│   ├── project3_controller.py   # 由 P2 topo_discovery.py 复制裁剪
│   ├── graph.py
│   ├── algorithms/{spf,mst,residual,metrics}.py
│   ├── flow_manager.py
│   ├── stats.py
│   └── rest_api.py
├── topo/{link_metrics,topo_project3,run_project3}.py
├── traffic/{engine,process_manager,control_server}.py
├── benchmarks/{graph_gen,bench_algorithms,experiment_compare}.py
├── tests/
├── results/{logs,traces,...}
└── docs/{API,VERIFY_LIVE,LIMITATION,AI_COLLAB_LOG}.md
```

## 关键参数（`config.py`）

| 键 | 默认 | 说明 |
|---|---|---|
| `DEFAULT_PROFILE` | `small` | `small` / `large` / `wide` |
| `BW_CAPACITY_MBPS` | 10 | 链路容量，来自 profile |
| `FLOW_RATE_MBPS` | `(1, 10)` | 每条流 UDP 速率范围 |
| `MAX_CONCURRENT_FLOWS` | 30 | 并发 iperf 硬上限 |
| `MEAN_DURATION_S` | 10.0 | 负指数时长均值 |
| `MEAN_INTERARRIVAL_S` | 2.0 | 泊松到达平均间隔 |
| `STATS_INTERVAL_S` | 2.0 | 端口统计/历史采样周期 |
| `HOP_PENALTY` | 0.2 | 策略 C 每跳惩罚 |
| `RESIDUAL_EPS` | 0.01 | 剩余带宽比例下限 |
| `OVERCOMMIT_PENALTY` | 100.0 | 饱和边有限代价 |
| `DEFAULT_STRATEGY` | `spf` | 初始策略 |
| `COOKIE_DATA_BASE` | `0x3B000000` | 数据流 cookie |
| `COOKIE_DEFAULT_BASE` | `0x3B100000` | 默认目的流 cookie |

## 从 Project 2 复用

> 总原则：复制后裁剪，不跨项目 import，不做软链接，不修改 `/home/lab/project2`。

| P2 来源 | P3 目标 | 处理 |
|---|---|---|
| `ryu_app/topo_discovery.py` | `ryu_app/project3_controller.py` | 复制事件/发现/安全闸/快照/REST 骨架；删除 DFS、`/paths/*`、旧广播 |
| `topo_20nodes.py` | `topo/topo_project3.py` | 保留 4×4 布局与 h1..h4 地址；`addLink` 改 `TCLink` 注入指标 |
| `graph_gen.py` | `benchmarks/graph_gen.py` | 纯标准库复制；补确定性容量/负载 |
| `benchmark_dfs.py` | `benchmarks/bench_algorithms.py` | 复用子进程隔离/超时/CSV/JSON/SVG 骨架，替换算法 |
| `test_task3_paths.py` | `tests/fakes.py` 等 | 复用 FakeDatapath/FakeReq/绑定方法写法；不 import P2 |
| `verify_task2_net.py`、`run_task2_verify.sh` | `docs/VERIFY_LIVE.md`、启动脚本 | 复用“等就绪→pingall→快照→清理”流程 |

**必须替换/删除**：`dfs_longest_simple_path`、`MAX_EXACT_SWITCHES`、`/paths/compute`、
`/paths/apply`、旧的无权 BFS 生成树作为广播路径的逻辑；P2 的 `/home/lab/project2/...`
路径与文案全部改掉。

**必须修改**：`DUMP_PATH` → `/home/lab/project3/results/topology_discovered.json`；
`FLOW_COOKIE` → 数据流 `0x3B000000|seq`、默认流 `0x3B100000|hash`；
路由组名用 `p3`，不要与 P2 的 `topo2`/`paths` 混用。

## 与 sdn-viz 的契约

- sdn-viz 的 `TEMP_PLAN.md` T10–T14 已定义前端改造；P3 只提供数据。
- P3 必须暴露：
  - `GET /api/topology`：`links[].utilization`（0–100）、`meta.strategy`、
    `meta.active_flows`、主机/端口/容量；
  - `POST /api/algo/switch`：`{"strategy":"spf"|"mst"|"custom"}`；
  - `POST /api/traffic/start|stop`、`GET /api/traffic/status`；
  - `GET /api/metrics/history`：每 2s 一个点，含 `max_util/avg_util/strategy/active_flows`。
- 统一错误体 `{ok:false,error,message}`；P3 离线/引擎离线返回 503，**不做 Mock 兜底**。
- **M10 场景回放（已定需求，待实现）**：前端要能分别播放“重载 4×4”和
  “哑铃双核心”的逐链路利用率动画，而不是只画一条通用曲线。
  - 计划 P3 数据：`--capture-links` 每秒记录每条链路 utilization，
    `results/scenarios/m7_<scenario>_<strategy>.json`；
    `GET /api/experiments/scenarios[/<id>]` 只读真实结果，无数据 404/503。
  - 动画必须体现：重载两个策略几乎同色（SPF 100.29% / CUSTOM 100.87%）；
    哑铃 SPF 主核心红（99.54%）、MST 同级（99.74%）、CUSTOM 把一条
    2Mbps 流分到备核心（86.10%）。
  - 哑铃三种策略已齐；轻载 4×4 的 MST 尚未跑，前端要么明确标“未测”，
    要么在 M10 用 `--strategies spf,custom,mst --tag light` 补跑后加入，
    不允许伪造数据。
  - 具体交互动画由 sdn-viz 实现，P3 只提供数据与提示词。
- 在 P3 验收前不要修改 sdn-viz；联调任务需要用户单独同意。

## 从 P2 继承的坑（仍然有效）

1. **事件循环里不要调 `get_all_*`**：阻塞 RPC 会和 `switches` app 互等；
   RREST 请求会超时且无 traceback。端口统计必须异步。
2. **Ryu 主机表会有 IPv6 脏数据**：交换机间端口上的 `0x86dd` 帧会被记成主机；
   用 `sw_ports` 的端口角色校正，保留 `_prune_bogus_hosts()`。
3. **主机发现是流量驱动的**：LLDP 不能发现主机；启动后必须 `pingAll()` 触达 ARP。
4. **Ryu `Port.name` 是 bytes**：JSON 序列化前统一转 `str`。
5. **Mininet 残留会伪造结果**：每次真机验证前 `sudo mn -c`。
6. **WSGI handler 在 Ryu 事件循环里**：长计算会卡 LLDP/packet-in；
   重基准离线跑，代理走 `tpool`。
7. **`idle_timeout` 会让流规则消失**：数据流用 `hard_timeout=duration+5`，
   或确保随后立即有流量；不要依赖 30s idle 的旧默认。
8. **不要删 LLDP/table-miss**：只按本项目 cookie/mask 删；LLDP 是 cookie 0、
   priority 0xFFFF，table-miss 是 cookie 0、priority 0。
9. **快照不能被空拓扑覆盖**：只在拓扑非空且就绪时原子写（tmp + `os.replace`）。
10. **JSON 格式化安全**：BFS/算法返回值可能是 `None`，日志用安全格式化，
    不要用 `%d` 直接打 `None`。

## 本项目新增的坑（重点）

1. **iperf2 的 TCP 控制连接**：UDP 数据流表不覆盖 TCP 5001 控制连接；
   必须预装 priority-100 的按目的 IP 默认流，否则 iperf 起不来。
2. **ARP/主机位置**：不预装静态 ARP 时，table-miss + BFS 树 PacketOut 泛洪；
   不要用 `OFPP_FLOOD`。若主机位置未知，`/api/route` 返回 404，不要猜。
3. **累计字节 → 速率**：端口统计是累计值；首轮 0，后续差分；停流后必须回落。
4. **TCLink 的 loss 是百分比**：逻辑 `0.001` 要传 `loss=0.1`。
5. **流表冲突**：同源同目的多条流必须用不同 `udp_dst`；否则后下发的规则覆盖前面的。
6. **僵尸进程**：只 `Popen` 不 `poll/wait` 会堆僵尸；必须有注册表、轮询、上限、退出清理。
7. **主机接入链路也要统计**：只统计交换机间链路会漏掉单出口瓶颈。
8. **策略切换不改旧流**：切换只影响新流；不要偷偷删旧流，否则演示时流量中断。
9. **允许超卖**：利用率可以 >100%；报告中必须标注，不要悄悄截断。
10. **Ryu→引擎代理**：用 `eventlet.tpool.execute` + 2s timeout；引擎离线返回 503，
    不要把异常抛成 500。
11. **`sudo mn -c` 会 killall `ryu-manager`**：它的清理列表包含 `ryu-manager`，
    跑完清理必须重启 Ryu。推荐顺序：`sudo mn -c` → 启动 Ryu → 启动 Mininet；
    不要在 Ryu 已启动后再 `mn -c`，否则 Mininet 会报
    `Unable to contact the remote controller at 127.0.0.1:6653`，`pingall` 100% 丢包。
12. **默认目的流要等主机端口学习后再装**：`h1..h4` 的接入端口在 `pingall`
    前是未知的；此时 `/api/route` 必须返回 503，不能猜端口。默认流由
    `_report_worker` 在拓扑静默后安装，共 4 个目的 × 16 交换机 = 64 条。
13. **重装默认流只删 default cookie**：用 `COOKIE_DEFAULT_BASE + COOKIE_MASK`，
    不要用 `COOKIE_DATA_BASE`，更不能用空 cookie；否则会把正在跑的数据流
    或 LLDP/table-miss 一起删掉。数据流删除必须用 per-flow 精确 cookie
    （`cookie_mask=0xFFFFFFFF`）。
14. **iperf 端口以 `/api/route` 返回的 `udp_dst` 为准**：引擎把端口池候选值
    随路由请求提交，控制器采纳后写入 OpenFlow match；iperf 的 `-p` 必须用
    响应里的同一个值，否则数据包匹配不到 priority-200 规则。
15. **Ryu 代理固定 2s 超时**：`/api/traffic/stop` 清理 20+ 条流时可能先返回
    503，但引擎仍在后台 kill/DELETE；用 `GET /api/traffic/status` 轮询到
    `running=false, active_flows=0` 再判定失败，不要看到 503 就重复发流。
16. **`run_project3.py` 里不要调用 `mn -c`**：它会把已启动的 Ryu 一起杀掉；
    清理只能放在启动 Ryu 之前。

## M7 场景解读：重载 vs 轻载 vs 哑铃

三组实验，结论必须分开写，不能混为一谈。

### 重载（已跑，2026-11-18）

- trace：`results/traces/trace_20261114.json`，30 条流，速率 1–10Mbps；
- 每台主机的接入链路平均承载约 **13Mbps > 10Mbps**，端点接入链路先饱和；
- 实测峰值：SPF 100.29%、MST 100.29%、CUSTOM 100.87%；
- CUSTOM 的均值 max 只低 0.84pp，但平均跳数 3.80→4.67、决策 p95
  1.086ms→10.053ms，25 条流选了超卖路径；
- **结论：重载瓶颈在主机接入链路，任何中间绕路都绕不过端点，C 无法降低
  峰值；它的绕路还会抬高平均利用率和跳数。** 这是任务 5 的局限性素材。
- 报告/答辩可引用（用户确认，2026-11-19）：重载时瓶颈从网络核心转移到
  终端接入，路由算法无法突破最后一公里的物理带宽；C 只呈现“降低峰值的
  趋势”，代价是约 5% 平均跳数，说明局部最优不等于全局最优；实际 SDN
  部署不能只靠控制器路由，还要结合数据链路层 QoS 队列限制。

### 轻载 4×4（已跑，2026-11-19）

- trace：`results/traces/trace_20261114_light.json`，12 条流，1–4Mbps；
- SPF 73.44%、MST 73.32%、CUSTOM 73.41%（C 相对 SPF -0.04%）；
  均值 max 39.10%/39.88%/39.89%；平均跳数 3.50/4.50/3.67；
  决策 p95 1.534ms/0.344ms/0.434ms；
- 12 条流下端点接入仍有压力，C 只降低均值，不降峰值。

### 哑铃双核心（4 交换机历史基线，2026-11-19；8 交换机见下）

> 2026-11-25：前端展示已切换为 8 交换机哑铃；三策略实测 SPF 99.97%、
> MST 99.97%、CUSTOM 64.61%（-35.35pp，active_links 7/7/12）。
> 下面 4 交换机数据仅作历史基线，演示数据见
> `results/scenarios/dumbbell_8.json`。

### 4 交换机历史基线

- 4 交换机：左 h1/h2→s1，右 h3/h4→s3；主核心 s1-s3，备核心
  s1-s2-s4-s3；trace 为 5 条跨侧流、每条 2Mbps/20s；
- SPF 峰值 **99.54%**、MST **99.74%**、CUSTOM **86.10%**，C 相对 SPF
  降低 **13.44pp**；均值 max 70.32%→54.50%，平均跳数 1.0→1.4，
  决策 p95 1.147ms→1.530ms；
- C 把一条 2Mbps 流分到备核心，主核心从 99.54% 降到 86.10%；MST 只用
  一棵树，峰值与 SPF 几乎相同；HOP_PENALTY 限制了继续绕路，所以没有
  压到更低；
- **结论：端点不再是瓶颈、且核心有两条可选路径时，C 的剩余带宽权重
  才能转化为真实的 Min-Peak 收益；代价是更长路径和略高的均值利用率。**
- 口径：哑铃已补跑 MST（SPF/CUSTOM/MST 同表）；重载 4×4 有 MST；
  轻载 4×4 也已补跑 MST。重载/轻载/哑铃三套场景均有 SPF/MST/CUSTOM
  数据。

## 任务状态

| 里程碑 | 主题 | 状态 |
|---|---|---|
| P0 | PLAN / TODO / CLAUDE 三份文档 | `[x] 已验收` |
| M0 | 工程基线（config、link_metrics、拓扑、graph_gen） | `[x] 已验收` |
| M1 | 控制器骨架（复制裁剪、发现、`/api/topology`） | `[x] 已验收` |
| M2 | 图模型与算法（SPF / Kruskal / Prim / 策略 C） | `[x] 已验收` |
| M3 | 流表与路由服务 | `[x] 已验收` |
| M4 | 流量引擎（iperf 生命周期、防僵尸） | `[x] 已验收` |
| M5 | 利用率与指标 API | `[x] 已验收` |
| M6 | 端到端联调（单流、切换、清理） | `[x] 已验收` |
| M7 | 对比实验（同一 trace，A/B/C） | `[x] 已验收` |
| M8 | 复杂度与实时性 | `[x] 已验收` |
| M9 | 局限性场景 | `[x] 已验收` |
| M10 | 前端联调（sdn-viz） | `[~] 待验收` |
| M11 | 收尾（API/报告/AI 日志/回归） | `[ ] 待做` |

## 工作流程

1. 打开 `TODO_LIST.md`，取当前里程碑的第一项 `[ ]`。
2. 实现并自测；产出可复现的验收命令/输出。
3. 把该项改为 `[~] 待验收`，在回复里给出：
   - 改了什么文件；
   - 验收命令与实际输出；
   - 产物路径（日志/CSV/JSON/截图）。
4. 用户明确通过后，改为 `[x] 已验收`，并在“验收记录”追加日期/结论。
5. 失败则回到 `[ ] 待做`，记录原因；不要跳过继续做下一项。
6. 完成一个里程碑后更新本文件的“任务状态”表。

## 禁止事项

- 禁止用 Mock/假数据绕过真实 Ryu/Mininet/iperf。
- 禁止把 `OFPP_FLOOD`、BFS 生成树当作负载均衡策略；MST 只作为基线 B。
- 禁止修改 `/home/lab/project2` 与 `/home/lab/sdn-viz`（联调阶段经同意除外）。
- **sdn-viz 的任何改动都不能由本项目直接落盘**：需要改什么，写成可直接交给另一个
  agent 的提示词（含文件、目标、验收方式），由用户转交执行。
- 禁止在 Ryu 事件循环里跑 benchmark 或阻塞式端口统计。
- 禁止无上限地 fork iperf；必须受 `MAX_CONCURRENT_FLOWS` 约束。
- 禁止在报告/文档里写没有现场数据支撑的“应该可以”。
