# Project 3 TODO List —— 可逐项验收的任务表

> 配套：`PLAN.md`（实施方案）、`CLAUDE.md`（约束与状态）、`PROJECT3_LOGIC_PROMPT.md`（需求）
> 更新时间：2026-11-19
> 总任务数：**80**（P0 3 + M0 6 + M1 7 + M2 9 + M3 7 + M4 8 + M5 7 + M6 6 + M7 7 + M8 5 + M9 4 + M10 6 + M11 5）

---

## 使用方法（必须遵守）

1. **一次只做一项**：我从 `⬜ 待做` 里取当前里程碑的第一项，完成后把状态改成
   `[~] 待验收`，并给出可复现的验证输出（命令 + 实际结果 + 产物路径）。
2. **你验收一项，我才勾一项**：只有你明确说“这项通过/可以”，我才把 `[~] 待验收`
   改成 `[x] 已验收`。未验收的任务不得勾选，也不得跳到最后一次性全勾。
3. 如果验收失败，状态回到 `[ ] 待做`，在“验收记录”里写明失败原因和下一步。
4. 涉及 Mininet/OVS/TCLink 的任务需要 root；终端会提示输入 `sudo` 密码。
   每次真机验证前先 `sudo mn -c`。
5. 所有结论以现场输出为准；没跑过的项写“未验证”，不写“应该可以”。

### 状态图例

| 标记 | 含义 |
|---|---|
| `[ ] 待做` | 尚未开始 |
| `[~] 待验收` | 已完成，等待你验收 |
| `[x] 已验收` | 你已确认通过 |
| `[!] 阻塞` | 被环境/依赖阻塞，记录原因 |

### 里程碑总览

| 里程碑 | 主题 | 任务数 | 完成 |
|---|---|---:|---:|
| P0 | 文档重写 | 3 | 3 |
| M0 | 工程基线 | 6 | 6 |
| M1 | 控制器骨架 | 7 | 7 |
| M2 | 图模型与算法 | 9 | 9 |
| M3 | 流表与路由服务 | 7 | 7 |
| M4 | 流量引擎 | 8 | 8 |
| M5 | 利用率与指标 | 7 | 7 |
| M6 | 端到端联调 | 6 | 6 |
| M7 | 对比实验 | 7 | 7 |
| M8 | 复杂度与实时性 | 5 | 5 |
| M9 | 局限性 | 4 | 4 |
| M10 | 前端联调 | 6 | 0 |
| M11 | 收尾 | 5 | 0 |

> 当前进行中：**M10 前端联调：P3 场景 API 与提示词第一版已就绪，待确认细节**；P0～M9 已验收。

---

## P0 文档重写

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| P0-01 | 重写 `PLAN.md`，覆盖 7 个任务、架构、A/B/C 算法、config、API、实验、复杂度、局限性、风险 | `PLAN.md` | `test -s PLAN.md`；文档含 §1 需求映射、§2 架构、§4 config、§7 三策略、§11 API、§12 对比、§13 复杂度、§14 局限性、§17 风险；旧“广播/割性质/`/api/mst`”只出现在“已作废/非目标/禁止”说明中 | — | `[x] 已验收` |
| P0-02 | 新建 `TODO_LIST.md`，细化为可验收小任务 | `TODO_LIST.md` | 文件存在；13 个里程碑、78 行任务；每行都有“验收标准”列；状态图例与“一次一项”规则在文首 | P0-01 | `[x] 已验收` |
| P0-03 | 重写旧 `CLAUDE.md`：删除 MST/广播/割性质硬约束，保留有效 P2 坑点，加入新方向/环境/状态 | `CLAUDE.md` | 文件存在；无“广播只能在 MST”“割性质增量修复”“`/api/mst/*`”等旧硬约束（仅允许在“旧方案作废”处出现）；包含新硬约束、运行命令、任务状态、验收流程 | P0-01、P0-02 | `[x] 已验收` |

---

## M0 工程基线

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M0-01 | 建立目录骨架；编写 `config.py`（3 个 profile、容量/速率/时长/到达间隔/并发上限、算法参数、cookie/优先级、端口、路径） | `config.py`、目录 | `python3 -c "import config; print(config.PROFILES.keys()); print(config.MAX_CONCURRENT_FLOWS, config.BW_CAPACITY_MBPS, config.FLOW_RATE_MBPS)"` 输出 `small/large/wide` 与 `30 10 (1, 10)`；`grep -n "MAX_CONCURRENT_FLOWS\|MEAN_DURATION_S\|MEAN_INTERARRIVAL_S" config.py` 命中 | P0 | `[x] 已验收` |
| M0-02 | 编写 `topo/link_metrics.py`：容量/延迟/丢包的单一真源，正反一致；TCLink 百分比换算 | `topo/link_metrics.py`、`tests/test_link_metrics.py` | `python3 -m unittest tests.test_link_metrics -v` 通过；脚本打印 `s1-s2` 与 `s2-s1` 指标完全相同；`loss=0.001` 转 `TCLink loss=0.1` 的断言通过 | M0-01 | `[x] 已验收` |
| M0-03 | 编写 `topo/topo_project3.py`：4×4 网格、16 交换机、24 条交换机链路、4 主机、TCLink 注入 bw/delay/loss | `topo/topo_project3.py` | `python3 topo/topo_project3.py --dump` 输出 switches=16、switch_links=24、hosts=4、host_links=4；主机 IP/MAC 与 P2 一致；不需要 root | M0-02 | `[x] 已验收` |
| M0-04 | 复制 P2 `graph_gen.py` 到 `benchmarks/`，补确定性链路容量/负载函数；保持纯标准库 | `benchmarks/graph_gen.py` | `python3 benchmarks/graph_gen.py --dump --kind grid --switches 16` 与 `--kind random --switches 16 --seed 20261114` 均输出合法 JSON；同一命令跑两次 `sha256sum` 相同 | M0-01 | `[x] 已验收` |
| M0-05 | 环境自检：Ryu/Mininet/iperf/psutil/PYTHONPATH；写 `requirements.txt` 与 `scripts/check_env.py` | `scripts/check_env.py`、`requirements.txt` | `/opt/ryu-venv/bin/python scripts/check_env.py` 退出码 0，逐项打印 ryu 4.34、mininet import OK、iperf 2.1.5、psutil（或明确“未安装，纯 Popen 兜底”）；`sudo` 提示存在 | M0-01 | `[x] 已验收` |
| M0-06 | 测试入口：`tests/__init__.py`、`run_tests.sh`（unit discover + 可选 integration 标记） | `run_tests.sh`、`tests/__init__.py` | `./run_tests.sh` 可执行；初始无测试时退出码 0 并打印“0 tests”；后续测试能被自动发现 | M0-01 | `[x] 已验收` |

---

## M1 控制器骨架（由 P2 `topo_discovery.py` 复制裁剪）

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M1-01 | 复制 P2 控制器 → `ryu_app/project3_controller.py`；改类名、`DUMP_PATH`、路由组名；删除 DFS、`/paths/*`、旧广播逻辑；加 `sys.path` | `ryu_app/project3_controller.py` | `timeout 8 /opt/ryu-venv/bin/ryu-manager --observe-links ryu.app.ofctl_rest ryu_app/project3_controller.py` 启动无 `ModuleNotFoundError`；日志出现 Project3 启动行；`grep -n "/paths\|dfs_longest\|MAX_EXACT_SWITCHES" ryu_app/project3_controller.py` 无命中 | M0 | `[x] 已验收` |
| M1-02 | 保留并验证事件处理：Switch/Port/Link/Host 事件、`_recompute()`、`_prune_bogus_hosts()`；状态结构与 P2 一致 | 控制器内事件与状态、`tests/test_topology_state.py` | 单测构造 4×4 假事件序列，断言 `graph` 有 16 节点、24 条双向边；注入交换机端口上的假 IPv6 主机后被 prune；测试通过 | M1-01 | `[x] 已验收` |
| M1-03 | 保留 fail-closed 安全闸：`_topo_ready()`/`_flood_safe()`；未就绪时路由/广播拒绝 | 控制器方法、单测 | 单测：空图、half-link、端口角色未知三种情况返回 `(False, reason)`；`/api/route` 在未就绪时返回 503 `topology_not_ready` | M1-02 | `[x] 已验收` |
| M1-04 | 实现统一 `GET /api/topology`：`nodes/links/hosts/mst_edges/meta`；主机/端口/容量字段；bytes→str | `ryu_app/rest_api.py`（或控制器内路由） | 真机 curl：`python3 -c` 断言 switches=16、switch_links=24、host_links=4、hosts=4；所有 `id/name/port` 为字符串；HTTP 200 | M1-02 | `[x] 已验收` |
| M1-05 | 实现 P2 兼容 `GET /topology`：`switches/links/hosts/spanning_tree/summary`，附加 `weight/utilization` 占位 | 同上 | curl `/topology` 返回 P2 字段；`links[*].utilization` 存在（初始 0/null）；sdn-viz 的 `topology_service` 能解析 | M1-04 | `[x] 已验收` |
| M1-06 | REST 基础设施：`_json`/`_body`、统一错误体、`/api/health`、状态码 400/404/409/503 | 同上、`tests/test_api.py` | curl 非法 JSON → 400；未知主机 → 404；未就绪 → 503；错误体均为 `{ok:false,error,message}`；`/api/health` 返回控制器/拓扑/引擎/策略字段 | M1-04 | `[x] 已验收` |
| M1-07 | 控制器单测：FakeDatapath/FakeReq/SimpleNamespace 绑定方法；覆盖路由注册与快照 | `tests/test_api.py`、`tests/fakes.py` | `python3 -m unittest tests.test_api -v` 全绿；FakeDatapath 捕获到 `send_msg`；快照 JSON 可序列化 | M1-06 | `[x] 已验收` |

---

## M2 图模型与算法

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M2-01 | 实现 `ryu_app/graph.py`：有向邻接、规范化链路键、容量、measured/reserved 负载、主机接入 | `graph.py`、`tests/test_graph.py` | 单测：`(u,v)`/`(v,u)` 映射同一 Link；主机链路进图；`effective=max(measured,reserved)`；测试通过 | M1-04 | `[x] 已验收` |
| M2-02 | 实现 `algorithms/spf.py`：Dijkstra + 确定性破平局 | `spf.py`、`tests/test_spf_mst.py` | 单测：与暴力枚举最短路对比 100 个随机小图；同图两次结果一致；路径无环、端点正确 | M2-01 | `[x] 已验收` |
| M2-03 | 实现 `algorithms/mst.py` Kruskal：并查集、按 `(w,u,v)` 排序、跳过成环边 | `mst.py`、测试 | 单测：MST 边数=V-1、连通、无环；总权重与独立参考实现一致 | M2-01 | `[x] 已验收` |
| M2-04 | 实现 Prim：优先队列；与 Kruskal 互校 | `mst.py`、测试 | 单测：同一图 Prim 与 Kruskal 总权重相等；边集合法；随机 100 图通过 | M2-03 | `[x] 已验收` |
| M2-05 | MST 树路径查找 + 缓存：父指针/BFS；拓扑变化失效 | `mst.py`、测试 | 单测：树上任意两点路径唯一且与独立 BFS 一致；缓存命中不重算；失效后重算 | M2-04 | `[x] 已验收` |
| M2-06 | 实现 `algorithms/residual.py` 策略 C：`cost=1/max(ρ,EPS)+β`；饱和边有限惩罚；overcommit 标记 | `residual.py`、`tests/test_residual.py` | 单测：空闲路径优先；80% 负载边被绕开；完全饱和边仍可达且 `overcommit=true`；路径合法；手算成本一致 | M2-01 | `[x] 已验收` |
| M2-07 | 统一路由服务：`route(src,dst,demand,strategy)` 分发 A/B/C；返回 path/hops/cost/compute_ms/overcommit；非法策略 400 | `route_service.py`（或 controller 方法）、测试 | 单测：三种策略都能返回合法路径；`compute_ms>=0`；`strategy=bad` 抛/返回 400；切换后只影响新调用 | M2-02、M2-05、M2-06 | `[x] 已验收` |
| M2-08 | 算法正确性回归：随机图上的路径合法性、连通性、无环、策略差异 | `tests/test_algorithms_random.py` | `python3 -m unittest tests.test_algorithms_random -v` 通过；至少 50 张随机图 × 3 策略 | M2-07 | `[x] 已验收` |
| M2-09 | 算法注释与日志：每个算法写复杂度/正确性说明；统一路由日志格式 | 代码注释、日志样本 | `grep -n "复杂度\|complexity\|正确性" ryu_app/algorithms/*.py` 命中；日志样本含 `[Traffic] Flow h1->h4 (...) routed via [CUSTOM] path: ..., Time: x.xxms` | M2-07 | `[x] 已验收` |

---

## M3 流表与路由服务

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M3-01 | `flow_manager.py` 常量与匹配域：优先级 200/100、cookie base/mask、UDP 5 元组、`in_port` | `flow_manager.py`、测试 | 单测断言常量值；构造 match 字典字段完整；cookie 生成/解析可逆 | M1-04 | `[x] 已验收` |
| M3-02 | 路径下发：每个交换机一条 FlowMod，动作 OUTPUT 到下一跳/主机端口；`hard_timeout=duration+5` | `flow_manager.py`、测试 | FakeDatapath 捕获：跳数=路径长度、每跳 out_port 正确、match 含 `udp_dst`、timeout 正确；单测通过 | M3-01、M2-07 | `[x] 已验收` |
| M3-03 | 默认目的流：为每个主机目的 IP 预装 priority-100 SPF 流；拓扑变化重装 | `flow_manager.py`、测试 | FakeDatapath 捕获 4 个目的 × 16 交换机规则；拓扑变化后旧默认流被删、新流被装；数据流不受影响 | M3-02 | `[x] 已验收` |
| M3-04 | 精确删流：按 `flow_id` cookie 或 data cookie mask；删除后释放 reserved | `flow_manager.py`、测试 | 单测：删除只命中 data cookie，不碰 default/LLDP；reserved 回到 0；重复删除幂等 | M3-03 | `[x] 已验收` |
| M3-05 | 实现 `POST /api/route` 与 `DELETE /api/route/<flow_id>`；参数校验、404/503 | `rest_api.py`、测试 | 真机 curl：`h1→h4, 5Mbps, 10s, f00001` 返回路径/hops/compute_ms/flows_installed；DELETE 返回 removed=N；未知主机 404；未就绪 503 | M3-04 | `[x] 已验收` |
| M3-06 | 流冲突测试：同 src/dst、不同 `udp_dst` 两条流；规则共存、各自计数 | `tests/test_flow_conflict.py` | FakeDatapath 捕获两组规则；cookie 不同、match 端口不同；先装流 A 再装 B，A 的规则仍在；测试通过 | M3-05 | `[x] 已验收` |
| M3-07 | 流表检查方法与文档：`/stats/flow/<dpid>`、`ovs-ofctl dump-flows` 示例 | `docs/API.md` 片段、现场记录 | curl `/stats/flow/1` 返回 data/default 规则；`sudo ovs-ofctl -O OpenFlow13 dump-flows s1` 可见 cookie/priority；命令与输出写入文档 | M3-05 | `[x] 已验收` |

---

## M4 流量引擎

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M4-01 | `traffic/process_manager.py`：Popen 注册表、poll 回收、terminate/wait/kill、atexit/SIGTERM | `process_manager.py`、`tests/test_engine.py` | 单测用 `sleep 5` 子进程：启动/轮询/停止后 `poll() is not None`；注册表为空；无僵尸；测试通过 | M0-01 | `[x] 已验收` |
| M4-02 | `traffic/engine.py`：泊松到达、负指数时长、均匀速率、随机不同主机、唯一端口、并发上限 | `engine.py`、测试 | 固定 seed 统计 1000 次：平均间隔≈配置均值（±15%）、平均时长≈均值（±15%）；端口无重复；达到 `MAX_CONCURRENT_FLOWS` 时 skipped 增加 | M4-01 | `[x] 已验收` |
| M4-03 | 流生命周期：route→server→client→到期→kill→delete；日志格式 | `engine.py`、测试 | 假 Host/假 route client：调用顺序正确；到期触发清理；DELETE 被调用；日志含需求格式 | M4-02、M3-05 | `[x] 已验收` |
| M4-04 | `traffic/control_server.py`：`127.0.0.1:8090` 的 `/start` `/stop` `/status` | `control_server.py`、测试 | 启动后 `curl 127.0.0.1:8090/status` 返回 JSON；`/start` 返回生效配置；`/stop` 停止并清理；重复 start 返回 409 | M4-03 | `[x] 已验收` |
| M4-05 | `topo/run_project3.py`：root 启动 Mininet + pingall + 引擎 + 控制端；`--no-cli`；退出清理 | `run_project3.py` | `sudo env PYTHONPATH=... /opt/ryu-venv/bin/python topo/run_project3.py --no-cli` 启动成功；日志 16 交换机/4 主机；Ctrl+C 后 `ps` 无 iperf/mn 残留 | M4-04、M0-03 | `[x] 已验收` |
| M4-06 | Ryu 代理 `/api/traffic/start|stop|status` 到 8090；tpool + 2s timeout；离线 503 | `rest_api.py` | 引擎在线：curl 转发成功；停掉引擎：curl 返回 503 `traffic_engine_unavailable`；控制器事件循环无阻塞（日志无卡顿） | M4-04、M1-06 | `[x] 已验收` |
| M4-07 | 僵尸/泄漏专项：20 条并发流后 stop，检查进程与流表 | 现场记录 | `ps -eo stat,cmd | grep '[i]perf' | wc -l` = 0；无 `Z` 状态；data cookie 规则为 0；reserved=0 | M4-05、M3-04 | `[x] 已验收` |
| M4-08 | 5 分钟稳定性：small profile 连续运行，观察活跃流/进程/内存 | 现场记录 | 运行 5 分钟无崩溃；`ps` 无僵尸；活跃流数量在配置范围内；stop 后全部清理；日志无 Traceback | M4-07 | `[x] 已验收` |

---

## M5 利用率与指标

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M5-01 | `ryu_app/stats.py`：2s 周期 `OFPPortStatsRequest` + `EventOFPPortStatsReply` 异步处理 | `stats.py`、测试 | FakeDatapath 捕获请求；FakeReply 处理后状态更新；无 `get_all_*`；单测通过 | M1-02 | `[x] 已验收` |
| M5-02 | 端口→链路映射：交换机间 + 主机接入；方向/容量 | `stats.py`、测试 | 单测：4×4 图 24 条交换机链路 + 4 条主机链路都有映射；未知端口跳过不崩溃 | M5-01 | `[x] 已验收` |
| M5-03 | 差分/EWMA：首轮基线 0、累计字节不画直线、EWMA 平滑 | `tests/test_stats.py` | 单测：第 1 轮速率 0；第 2 轮 delta 正确；累计值增大但速率稳定；EWMA 公式符合手算 | M5-02 | `[x] 已验收` |
| M5-04 | 保留带宽：准入/删除更新 reserved；`L_e=max(measured,reserved)` | `stats.py`/`route_service.py`、测试 | 单测：准入 5Mbps 后 reserved=5；删除后 0；measured=2 时 effective=5；measured=8 时 effective=8 | M5-04 依赖 M3-04 | `[x] 已验收` |
| M5-05 | 拓扑利用率：`/api/topology` 链路带 `capacity_mbps/utilization/rx_bps/tx_bps`；meta 带 max/avg | `rest_api.py`、测试 | 真机 curl：所有链路有 utilization（0–100+）；`meta.max_utilization/avg_utilization` 存在；主机链路也在列表中 | M5-03、M5-04 | `[x] 已验收` |
| M5-06 | 历史环 + `/api/metrics/history` + `/api/metrics/current`；别名/limit | `stats.py`、`rest_api.py`、测试 | `curl '/api/metrics/history?limit=10'` 返回 ≤10 个点；每点含 time/ts/max_util/avg_util/strategy/active_flows；`limit=0/99999` 被安全处理 | M5-05 | `[x] 已验收` |
| M5-07 | 现场单流验证：一条 10s 流，利用率上升、停流后回落；曲线非直线 | 现场记录、`results/verify_stats.json` | 单流期间目标链路 utilization 明显 >0；流结束后 10–15s 回到接近 0；history 中 max_util 先升后降；无一直增长 | M5-06、M4-05 | `[x] 已验收` |

---

## M6 端到端联调

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M6-01 | 启动脚本：`scripts/start_controller.sh`、`scripts/start_topology.sh`；就绪等待；`mn -c` | 两个脚本 | 脚本可执行；清理旧 Mininet；等待 `/api/health` 就绪后启动拓扑；失败时打印明确原因 | M4-05、M1-06 | `[x] 已验收` |
| M6-02 | 基线连通：pingall、h1→h4 ping、拓扑 16/24/4、主机发现 | 现场记录 | `pingall` 0% loss（或仅 ARP 首包丢失）；h1→h4 4/4；`/api/topology` 16 交换机/24 交换机链路/4 主机；`hosts` 都有 MAC/IP/端口 | M6-01 | `[x] 已验收` |
| M6-03 | 单流端到端：固定 h1→h4 5Mbps 10s；路由日志/流表/利用率 | 现场记录 | 日志出现 `[Traffic] Flow h1->h4 (5Mbps) routed via [SPF] path: ...`；`/stats/flow` 有对应 data 规则；利用率上升；结束后规则删除 | M6-02、M3-05 | `[x] 已验收` |
| M6-04 | 在线策略切换：spf→mst→custom；新流用新策略，旧流不变 | 现场记录 | 切换返回 previous/strategy；随后日志中新流标记新策略；切换前已建流的 cookie/路径仍在；`existing_flows_unchanged=true` | M6-03、M2-07 | `[x] 已验收` |
| M6-05 | 停止清理：stop 后 iperf=0、data 流=0、利用率回落 | 现场记录 | `ps` 无 iperf/僵尸；`ovs-ofctl dump-flows` 仅剩 default/LLDP/table-miss；history 在 15s 内回落；reserved=0 | M6-03、M4-07 | `[x] 已验收` |
| M6-06 | 编写 `docs/VERIFY_LIVE.md`：命令、实际输出、时间、环境 | 文档 | 文档含每一步命令与真实输出片段（不是“预期”）；含失败/异常记录；时间戳/版本/配置齐全 | M6-05 | `[x] 已验收` |

---

## M7 对比实验

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M7-01 | trace 生成器：`results/traces/trace_<seed>.json`；同 seed 完全一致 | trace 文件、生成脚本 | `--gen-trace --seed 20261114` 两次生成 `sha256sum` 相同；JSON 含 flows[t,src,dst,rate_mbps,duration_s]；参数在 profile 范围内 | M4-02 | `[x] 已验收` |
| M7-02 | 实验 runner：同一 trace 回放三种策略；轮间清流/等待回落 | `benchmarks/experiment_compare.py` | `--dry-run` 打印三轮计划；真实运行能完成至少一轮，输出开始/结束/策略/trace hash | M7-01、M6-05 | `[x] 已验收` |
| M7-03 | 汇总指标：峰值/p95/均值/平均跳数/overcommit/耗时；CSV/JSON | runner 输出 | 生成 `compare_<profile>_<seed>_{spf,mst,custom}.csv` 与 `_summary.json`；字段完整；数值可复算 | M7-02、M2-09 | `[x] 已验收` |
| M7-04 | 运行 SPF 基线并保存结果 | 结果文件 | 完整跑完 trace；无崩溃；summary 有 spf 峰值/p95；现场日志保存 | M7-03 | `[x] 已验收` |
| M7-05 | 运行 MST 基线并保存结果 | 结果文件 | 完整跑完；summary 有 mst 数据；与 SPF 同 trace hash | M7-03 | `[x] 已验收` |
| M7-06 | 运行 Custom 并保存结果 | 结果文件 | 完整跑完；summary 有 custom 数据；与 A/B 同 trace hash | M7-03 | `[x] 已验收` |
| M7-07 | 对比图表 + 结论 + 可重复性：SVG/MD；同 trace 跑两遍 | 图表、分析、两轮数据 | 生成 `compare_*.svg` 与汇总 MD；明确指出 C 相对 A/B 的改善与代价（平均跳数/耗时）；两轮峰值差异有量化说明 | M7-04~06 | `[x] 已验收` |

---

## M8 复杂度与实时性

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M8-01 | 理论复杂度表与代码注释：A/B/C 的公式和依据 | `docs/COMPLEXITY.md` 或 PLAN §13、代码注释 | 表格含 A `O((V+E)logV)`、B MST 缓存+`O(V)`、C `O((V+E)logV)`；每个算法代码有对应注释 | M2-07 | `[x] 已验收` |
| M8-02 | `benchmarks/bench_algorithms.py`：16/50/100/200 节点、grid/random、稀疏/稠密；子进程+超时；CSV/JSON/SVG | benchmark 脚本、结果 | 每档至少 1 个用例完成；输出 `bench_*.csv/json` 与 `bench_summary.svg`；超时/失败用例有错误行 | M2-07、M0-04 | `[x] 已验收` |
| M8-03 | 100 节点实时性结论 + 降级方案（快照负载/跳数上限/SPF 回退） | 分析文档 | 文档给出实测 p50/p95；明确 100 节点是否满足“几十毫秒”；降级阈值有数据依据 | M8-02 | `[x] 已验收` |
| M8-04 | 复杂度结果整理：报告可用表格/示例数据 | `results/complexity.md/json` | 表格含规模/策略/p50/p95/内存；数字与 CSV 一致 | M8-02 | `[x] 已验收` |
| M8-05 | 确认压测不在 Ryu 事件循环：代码审查 + 文档说明 | 审查记录 | `grep -rn "bench_algorithms\|timeit" ryu_app/` 无命中；文档写明离线运行命令与原因 | M8-02 | `[x] 已验收` |

---

## M9 局限性场景

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M9-01 | 单出口场景：`scenario=single_sink`，所有流→h4；运行并保存 | 场景配置、结果 | 启动后日志目的均为 h4；结果 CSV/JSON 含 max/avg util、active flows；运行完成 | M7-03 | `[x] 已验收` |
| M9-02 | 突发场景：`scenario=burst`，t=0 同时启动接近上限的流 | 场景配置、结果 | 日志显示同时到达/跳过；结果含峰值、恢复时间；无崩溃/僵尸 | M7-03 | `[x] 已验收` |
| M9-03 | 场景数据对比：A/B/C 的峰值、路径长度、overcommit、丢包/吞吐 | 汇总表 | 三种策略同场景数据齐全；C 的恶化点有具体数字；min-cut 下界解释有计算 | M9-01、M9-02 | `[x] 已验收` |
| M9-04 | 编写 `docs/LIMITATION.md`：场景、参数、数据、原因、改进方向 | 文档 | 文档引用真实结果文件；解释“为什么变差”（瓶颈/贪心/顺序）；提出可行改进 | M9-03 | `[x] 已验收` |

---

## M10 前端联调（sdn-viz）

> P3 侧只提供 API；修改 sdn-viz 的任务在 P3 验收后、经你同意再做。

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M10-01 | 冻结 API 契约并写契约测试：topology/metrics/traffic/algo/场景 的字段、单位、错误 | `tests/test_frontend_contract.py`、`docs/API.md` | 单测断言 `links[].utilization`、`meta.strategy/active_flows`、history 字段/别名、场景接口 404/503；`python3 -m unittest tests.test_frontend_contract -v` 通过 | M5-06、M4-06 | `[~] 待验收` |
| M10-02 | sdn-viz 适配：`/api/traffic/*` 代理到 Ryu 8080；topology 透传 utilization/strategy；链路三段配色；Chart.js 曲线 | sdn-viz 改动（经同意） | 前端能拉到 P3 数据；利用率颜色随流量变化；无 Mock 兜底；离线显示明确错误 | M10-01 | `[ ] 待做` |
| M10-03 | 现场 UI 验证：拓扑/利用率/曲线/启动停止/策略切换 | 截图、日志 | 启动流量后曲线上升；切换策略有新流日志；停止后曲线下降；控制按钮无报错 | M10-02、M6-05 | `[ ] 待做` |
| M10-04 | 联调文档：启动步骤、端口、代理改动、已知限制 | `docs/FRONTEND_INTEGRATION.md` | 文档含命令、截图路径、curl 输出；他人可按文档复现 | M10-03 | `[ ] 待做` |
| M10-05 | 场景逐链路数据采集与 API：`--capture-links` 每秒采 `/api/topology` 每条链路 utilization；输出 `results/scenarios/<id>.json` + `index.json`；新增 `/api/experiments/scenarios[/<id>]` | runner、`project3_controller.py`、契约测试 | 重载/轻载已采集逐链路数据；哑铃待切换拓扑后采集；静态 nodes/links + trace hash + summary；无数据 404/503，不 Mock；单测通过 | M7-07、M6-05 | `[~] 待验收` |
| M10-06 | sdn-viz 场景回放动画（只交提示词）：重载/轻载/哑铃，SPF/MST/CUSTOM 对比，逐链路三段配色、时间轴播放 | `docs/FRONTEND_SCENARIO_PROMPT.md` 提示词、sdn-viz 改动（经同意）、截图 | 动画复现重载“两算法几乎同色”、哑铃“SPF 主核心红、CUSTOM 分流到备核心”；右侧峰值/均值/跳数/耗时；无 Mock；重载/轻载场景数据已就绪；哑铃逐链路数据待采集 | M10-05、M10-03 | `[~] 待验收` |

---

## M11 收尾

| ID | 任务 | 交付物 | 验收标准（可执行） | 依赖 | 状态 |
|---|---|---|---|---|---|
| M11-01 | `docs/API.md`：全部接口、请求/响应示例、错误码、单位 | 文档 | 覆盖 PLAN §11 所有接口；每个接口有 curl 示例与实际响应；单位（Mbps/%、ms）明确 | M10-01 | `[ ] 待做` |
| M11-02 | `docs/AI_COLLAB_LOG.md`：每个里程碑的 prompt/方案/采纳/否决 | 文档 | 至少覆盖 M0–M9；每条含日期、任务、AI 建议、人工决策、理由、产物 | 全部 | `[ ] 待做` |
| M11-03 | 报告：7 个任务逐项对应；对比表/图；复杂度/局限性 | `docs/REPORT.md` 或指定报告 | 7 个任务都有结论和数据；图表引用 `results/`；不写“应该可以” | M7、M8、M9 | `[ ] 待做` |
| M11-04 | 全量回归：单测 + benchmark smoke + 现场 smoke | 回归记录 | `./run_tests.sh` 全绿；benchmark 小规模完成；现场启动→ping→单流→停止通过；`ps` 无残留 | 全部 | `[ ] 待做` |
| M11-05 | 更新 `CLAUDE.md` 状态与坑点；TODO 收尾 | `CLAUDE.md`、本文件 | 任务状态表与实际一致；新增现场坑点；未完成项明确标 `[!]` 并说明 | M11-04 | `[ ] 待做` |

---

## 验收记录

> 每验收一项，在这里追加一行：日期 / ID / 结论 / 备注。失败也记录。

| 日期 | ID | 结论 | 备注 |
|---|---|---|---|
| 2026-11-14 | P0-01 | 通过 | 用户确认 P0 完成；PLAN.md 生效 |
| 2026-11-14 | P0-02 | 通过 | 用户确认 P0 完成；本文件生效 |
| 2026-11-14 | P0-03 | 通过 | 用户确认 P0 完成；CLAUDE.md 生效；补充“sdn-viz 改动以提示词交付”约束 |
| 2026-11-14 | M0-01 | 通过 | 目录骨架 + config.py；验收命令已跑通 |
| 2026-11-14 | M0-02 | 通过 | link_metrics.py + 13 项单测通过；正反指标一致；0.001→0.1% |
| 2026-11-14 | M0-03 | 通过 | 4×4 拓扑 16/24/4/4；TCLink 参数注入；离线无 root |
| 2026-11-14 | M0-04 | 通过 | graph JSON 两次 sha256 完全一致；随机图连通 |
| 2026-11-14 | M0-05 | 通过 | check_env 退出码 0；psutil 明确告警并兜底 |
| 2026-11-14 | M0-06 | 通过 | run_tests.sh 可执行；13 项自动发现；0 tests 退出 0 |
| 2026-11-14 | M1-01 | 通过 | Ryu 启动无 ModuleNotFoundError；Project3 启动行出现；旧 P2 路径/DFS 符号 grep 无命中 |
| 2026-11-14 | M1-02 | 通过 | 假事件 4×4：16 节点、24 条双向边；假 IPv6 主机被 prune；单测通过 |
| 2026-11-14 | M1-03 | 通过 | 空图/half-link/端口角色未知均 fail-closed；未就绪 /api/route 返回 503 |
| 2026-11-14 | M1-04 | 通过 | 用户现场 Mininet 实测：nodes=16、switch_links=24、host_links=4、hosts=4，字段类型正确；verify_m1_api 全 PASS |
| 2026-11-14 | M1-05 | 通过 | 现场 /topology 返回 P2 兼容 switches/links/hosts/spanning_tree/summary 与 weight/utilization |
| 2026-11-14 | M1-06 | 通过 | 现场 /api/health、/api/algo/status、/api/route 状态码与错误体通过验收脚本；400/404/501 实测 |
| 2026-11-14 | M1-07 | 通过 | 全量单测 36 项 OK；FakeDatapath 捕获 send_msg；快照 JSON 可序列化；路由注册正确 |
| 2026-11-15 | M2-01 | 通过 | Link 对称、双向 measured/reserved、effective=max；单测通过 |
| 2026-11-15 | M2-02 | 通过 | SPF 与 100 张随机图暴力最短路一致；确定性破平局 |
| 2026-11-15 | M2-03 | 通过 | Kruskal 边数/连通/无环；与独立参考实现总权重一致 |
| 2026-11-15 | M2-04 | 通过 | Prim 与 Kruskal 100 图互校；边集合法 |
| 2026-11-15 | M2-05 | 通过 | 树路径与独立 BFS 一致；缓存命中/失效重算 |
| 2026-11-15 | M2-06 | 通过 | 策略 C 手算代价、80% 负载绕行、饱和边可达且 overcommit |
| 2026-11-15 | M2-07 | 通过 | 三策略统一入口；非法策略 400；切换只影响新调用 |
| 2026-11-15 | M2-08 | 通过 | 50 张随机图 × 3 策略路径合法；策略差异 smoke |
| 2026-11-15 | M2-09 | 通过 | 复杂度/正确性注释齐全；统一 [Traffic] 日志格式 |
| 2026-11-16 | M3-01 | 通过 | cookie 生成/解析、priority 200/100、UDP 5 元组 + in_port 单测通过；现场数据流 cookie=0x3b0000xx |
| 2026-11-16 | M3-02 | 通过 | 每条路径每交换机一条 FlowMod、hard_timeout=duration+5；端口未知 fail-closed；现场 h1→h4 下发 7 条 |
| 2026-11-16 | M3-03 | 通过 | 现场 4 目的 × 16 交换机 = 64 条默认流；重装只删 default cookie，数据流保留 |
| 2026-11-16 | M3-04 | 通过 | 按精确 cookie 删除；现场 DELETE 后 active_flows=0；LLDP/table-miss 仍在 |
| 2026-11-16 | M3-05 | 通过 | 现场 POST /api/route 200，DELETE 返回 removed；未知主机 404、非法策略 400；脚本 17/18 PASS |
| 2026-11-16 | M3-06 | 通过 | 同 src/dst 不同 udp_dst 两条流共存、cookie/端口不同、后装不覆盖先装 |
| 2026-11-16 | M3-07 | 通过 | /stats/flow/1 与 ovs-ofctl 现场输出写入 docs/API.md 第 8 节；唯一 FAIL 为脚本字段别名 tp_dst，已修正 |
| 2026-11-18 | M4-01 | 通过 | 真实子进程启动/停止/回收；20 进程并发清理 <2s；重复 stop 幂等 |
| 2026-11-18 | M4-02 | 通过 | 固定 seed 1000 次采样均值 ±15%；端口唯一；并发上限 skipped；真实 20 流并发现场通过 |
| 2026-11-18 | M4-03 | 通过 | route→server→client→到期 cleanup；日志格式逐字匹配；现场 20 流全部按生命周期清理 |
| 2026-11-18 | M4-04 | 通过 | 真实 HTTP 控制端 start/stop/status、重复 start 409；真实引擎 + 假 Host 测试通过；现场经 Ryu 代理调用成功 |
| 2026-11-18 | M4-05 | 通过 | run_project3.py --no-cli 现场启动 16 交换机/4 主机；pingall 与默认流就绪；Ctrl+C 后无 iperf 残留 |
| 2026-11-18 | M4-06 | 通过 | Ryu 代理 start/status 正常；stop 2s 超时返回 503 后引擎继续清理；现场轮询后 active=0 |
| 2026-11-18 | M4-07 | 通过 | 20 流 burst：16 台交换机无 priority-200 残留、默认流/LLDP/table-miss 保留、无 iperf/僵尸；reserved 由删除单测覆盖，REST 字段待 M5 之后补 |
| 2026-11-18 | M4-08 | 通过 | 300s soak 未中断，峰值 9 流，errors 为空，RSS≈22852KB；stop 后全部清理 |
| 2026-11-18 | M5-01 | 通过 | 首轮基线 0；OFPPortStatsRequest 异步发送；无 get_all_* |
| 2026-11-18 | M5-02 | 通过 | 28 条链路/56 方向映射；主机接入链路含在内；未知端口跳过 |
| 2026-11-18 | M5-03 | 通过 | Δbytes 差分、EWMA 手算、停流衰减、计数器回绕钳 0 |
| 2026-11-18 | M5-04 | 通过 | effective=max(measured,reserved)；准入 5/删除 0/measured 2→5、8→8 |
| 2026-11-18 | M5-05 | 通过 | 现场 24 交换机链路 + 4 主机链路均有 utilization/rx_bps/tx_bps；meta max/avg 存在 |
| 2026-11-18 | M5-06 | 通过 | history 每 2s、字段/别名完整；limit=0/99999/非法值安全 |
| 2026-11-18 | M5-07 | 通过 | 现场单流峰值 82.5%，15s 后 0.9%；曲线先升后降；stop 无 iperf |
| 2026-11-18 | M6-01 | 通过 | start_controller.sh / start_topology.sh 可执行、语法通过；启动日志落盘；start_topology 不执行 mn -c |
| 2026-11-18 | M6-02 | 通过 | 现场 16/24/4、主机 MAC/IP/端口齐全、默认流 64、pingall 0.0%、h1→h4 4/4 |
| 2026-11-18 | M6-03 | 通过 | 单流 5Mbps/10s：每跳 1 条 priority-200、端口一致、利用率峰值 51.4%、结束回落 2.5%、无残留、SPF 日志存在 |
| 2026-11-18 | M6-04 | 通过 | spf→mst→custom：previous 正确、旧流 cookie/路径/策略不变、新流策略正确、日志含 [MST]/[CUSTOM] |
| 2026-11-18 | M6-05 | 通过 | stop 后 active=0、默认流 64、16 台无数据流、reserved=0、利用率 2.67%、无 iperf/僵尸 |
| 2026-11-18 | M6-06 | 通过 | docs/VERIFY_LIVE.md 含命令、33 项实际输出、环境；live_20261118.txt + verify_live_m6.json |
| 2026-11-19 | M7-01 | 通过 | 同 seed trace sha256 完全一致；默认/轻载/哑铃三份 trace 参数在范围内；原子写 |
| 2026-11-19 | M7-02 | 通过 | dry-run 三轮计划；真实重载/轻载/哑铃运行完成；输出开始/结束/策略/trace hash |
| 2026-11-19 | M7-03 | 通过 | CSV/JSON/MD/SVG 字段完整；峰值/p95/均值/跳数/overcommit/耗时可复算 |
| 2026-11-19 | M7-04 | 通过 | SPF 重载、轻载、哑铃全部跑完；峰值 100.29/73.41/99.54 |
| 2026-11-19 | M7-05 | 通过 | MST 重载基线完整（100.29%）；哑铃 MST=99.74%、轻载 MST=73.32% 均已补跑 |
| 2026-11-19 | M7-06 | 通过 | CUSTOM 重载、轻载、哑铃全部跑完；哑铃峰值 86.10%（相对 SPF -13.44pp） |
| 2026-11-19 | M7-07 | 通过 | SVG/MD 生成；重载两轮峰值差异 <1%；哑铃数据 + 端点/核心瓶颈解释写入 ANALYSIS |
| 2026-11-19 | M8-01 | 通过 | docs/COMPLEXITY.md 理论表齐全；spf/mst/residual 文件头有复杂度注释 |
| 2026-11-19 | M8-02 | 通过 | 48 用例（16/50/100/200 × grid/random × sparse/dense × A/B/C）；子进程 30s 超时；CSV/JSON/SVG；0 error |
| 2026-11-19 | M8-03 | 通过 | 100 节点最差 p95 3.262ms，0 个 >50ms；200 节点最差 3.839ms；降级方案有数据依据 |
| 2026-11-19 | M8-04 | 通过 | results/complexity.md/json 与 CSV 一致；含规模/策略/p50/p95/RSS |
| 2026-11-19 | M8-05 | 通过 | grep bench_algorithms/timeit ryu_app 无命中；仅 metrics.py 轻量 perf_counter |
| 2026-11-19 | M9-01 | 通过 | 单出口 12 流全→h4；三策略峰值 99.63/99.65/99.54；min-cut ≤10Mbps；结果 JSON/CSV 齐全 |
| 2026-11-19 | M9-02 | 通过 | burst 32 条 t=0、cap=30、skipped=2；峰值约 100%，恢复 8.1–10.1s；无崩溃/僵尸 |
| 2026-11-19 | M9-03 | 通过 | 单出口/突发三策略峰值、跳数、overcommit、iperf 吞吐/丢包齐全；C 在两类场景均未削峰 |
| 2026-11-19 | M9-04 | 通过 | docs/LIMITATION.md 引用真实文件；min-cut 与贪心/端点原因、QoS 改进方向已写 |

---

## 依赖关系速查

```text
P0 → M0 → M1 → M2 → M3 → M4 → M5 → M6 → M7 → M8/M9 → M10 → M11
                     └──────────────┘
M2 的算法单测不依赖 Ryu；M3 起需要控制器骨架。
M4 的引擎单测可用假 Host，不需要 root；M4-05/M4-07/M4-08 需要 root/Mininet。
M5 的统计单测可用 FakeReply，不需要 root；M5-07 需要真机。
M6 起全部需要 root + 真实 Ryu/Mininet。
M7/M9 依赖 M6 的启动脚本与清理流程。
M10 需要先冻结 API 契约；修改 sdn-viz 需你单独同意。
```

---

## 当前建议顺序

1. 先验收 **P0-01 ~ P0-03**（三份文档）。
2. 然后从 **M0-01** 开始，一次一项。
3. M0/M2/M3/M4/M5 的纯逻辑部分优先用单测推进，不必每次都开 Mininet；
   到 M4-05 再集中做真机联调，减少 sudo 次数。
