# 交给 sdn-viz agent 的详细提示词：P3 流量引擎整合与前端展示

> 交付对象：负责修改 `/home/lab/sdn-viz` 的 agent。
> 本文由 P3 侧编写，**P3 不直接修改 sdn-viz**。执行者只修改
> `/home/lab/sdn-viz`，可以只读 P3 的文件；不要修改
> `/home/lab/project2`，也不要修改 P3 控制器算法。
>
> 现有场景回放提示词：`/home/lab/project3/docs/FRONTEND_SCENARIO_PROMPT.md`
> 数据/实验说明：`/home/lab/project3/docs/FRONTEND_SCENARIO_REMINDER.md`

## 1. 背景与目标

当前有两套 Mininet 所有者，同时启动会冲突：

- P3：`/home/lab/project3/topo/run_project3.py` 建 Mininet，并在同一进程
  启 P3 流量引擎（8090）；
- sdn-viz：`/home/lab/sdn-viz/mininet_agent.py` 建 Mininet，拥有
  topology apply/rebuild、ping/pingall/UDP job。

目标：

1. **sdn-viz `mininet_agent.py` 成为唯一 Mininet 所有者**；
2. P3 的流量引擎（engine/process_manager/control_server）复制进 sdn-viz，
   由 agent 嵌入启动；
3. P3 Ryu 控制器继续存在，负责算法、流表、利用率、REST；
4. `start_all.py` 改为启动 P3 控制器，彻底停用 P2
   `/home/lab/project2/ryu_app/topo_discovery.py`；
5. 保留 sdn-viz 原有手动绘图 + 应用至 Mininet、拓扑重建、ping/UDP 功能；
6. 新增算法动画、CUSTOM 局限实时展示、对比展示三块前端功能。

## 2. 进程和端口布局

| 组件 | 进程 | 地址 |
|---|---|---|
| P3 Ryu 控制器 | 非 root | REST `127.0.0.1:8080`，OFP `6653` |
| sdn-viz Mininet agent | root | `127.0.0.1:9000` |
| P3 流量引擎控制端 | 嵌入 agent | `127.0.0.1:8090` |
| sdn-viz Flask | 普通用户 | `0.0.0.0:8000` |

启动顺序：

```text
P3 Ryu -> sdn-viz agent（建网 + engine）-> Flask
```

必须修改 `start_all.py`：

- 删除 P2 controller 常量和启动分支；
- Ryu 命令改为：
  `/opt/ryu-venv/bin/ryu-manager --observe-links ryu.app.ofctl_rest
  /home/lab/project3/ryu_app/project3_controller.py`
- 给 agent 传 `--controller-port 6653`、`--ryu-rest http://127.0.0.1:8080`；
- 启动健康检查增加 P3 `/api/health` 和 engine `/status`；
- 关停顺序：engine.stop -> agent 停 net -> Ryu -> Flask；
- 不再启动 P2 `topo_discovery.py`，避免 8080 冲突。

## 3. 代码迁移边界

### 复制到 sdn-viz

新建 `/home/lab/sdn-viz/backend/p3_traffic/`，复制并适配：

- `/home/lab/project3/traffic/engine.py`
- `/home/lab/project3/traffic/process_manager.py`
- `/home/lab/project3/traffic/control_server.py`
- P3 `config.py` 中流量/profile/iperf/端口/重试常量（做一个精简
  `config.py`，不要整份复制拓扑常量）

注意：

- agent 使用系统 `/usr/bin/python3`（root），不得依赖 venv-only 包；
- 复制后的 engine 不得 import Mininet/Ryu；host 只用 `.popen()`/`.ip`；
- 日志目录继续用 `/home/lab/project3/results/logs`，这样现有
  `experiment_compare.py` 还能解析；
- 标明“运行时代码在 sdn-viz/backend/p3_traffic；P3 原文件用于离线实验”。

### 不复制

- P3 的算法、Graph、FlowManager、Stats、Ryu REST；
- `/home/lab/project3/topo/run_project3.py`；
- `Project3Topo` / `Project3DumbbellTopo`；
- P2 的 `topo_discovery.py`。

### 退役/替代

- 整合模式下不再运行 `run_project3.py`；
- P3 预置拓扑改为 sdn-viz spec（见 §6）；
- P3 `start_topology.sh` / `start_controller.sh` 不再作为整合模式启动入口。

## 4. Agent 集成

### 4.1 host adapter

在 `mininet_agent.py` 中新增：

```python
from types import SimpleNamespace

def p3_hosts(self):
    return {
        name: SimpleNamespace(popen=host.popen, ip=host.IP())
        for name, host in self.hosts.items()
        if name in self.p3_supported_hosts
    }
```

必须做到：

- 每次 topology rebuild 后重新生成，不缓存旧 Host；
- `self.hosts` 为空/rebuilding 时不要构造 engine；
- 首版 `p3_supported_hosts = ["h1", "h2", "h3", "h4"]`，通过参数传入，
  代码用 `if name in supported_hosts`，不要写 `if name == "h1"`。

### 4.2 engine 生命周期

- agent 启动并建网成功后：
  1. 校验 P3 可用性（§7）；
  2. 创建 `TrafficEngine(p3_hosts(), HttpRouteClient("http://127.0.0.1:8080"))`；
  3. `control_server.start_in_thread(engine, host="127.0.0.1", port=8090)`；
- `/health` 增加：
  `p3_traffic: {running, active_flows, engine_url, ready, reason}`；
- 拓扑重建时：

```text
engine.stop()
  -> 等 active_flows=0
  -> 停 ping/pingall/UDP jobs
  -> old_net.stop()
  -> build/start new net
  -> refresh ports/hosts
  -> engine.replace_hosts(p3_hosts())
  -> 等 P3 /api/health topology.ready
  -> 等 /api/algo/status default_flows_installed 与 expected 一致
  -> 重试 warm ping（h1..h4）
  -> 标记 p3_ready=true
```

- rebuild 失败/回滚时 engine 保持停止，`p3_ready=false`，不要自动发流。
- agent 退出顺序：engine.stop -> control_server shutdown -> net.stop。
- `engine.replace_hosts()` 只能在 active=0 时调用；否则返回 409。

### 4.3 并发与 job 隔离

- P3 iperf 进程注册表独立于 ping/pingall/UDP；
- 重建时 `stop_jobs()` 之外必须 `engine.stop()`；
- 重建锁内再检查一次 `rebuilding`，避免 job 在 stop 快照之后启动；
- agent `/health` 的 active jobs 同时统计 P3 active flows。

## 5. 拓扑重建的 P3 就绪门

agent 的 `_wait_for_ryu` 只检查 `/stats/switches`，不够。必须新增：

1. 轮询 P3 `/api/health`：`topology.ready` 且 switches 数量匹配 spec；
2. 轮询 P3 `/api/algo/status`：`default_flows_installed == 4 * switches`
   （首版 h1..h4）；
3. 重新发一次 warm ping（h1→h4），因为 settle 窗口可能丢掉第一次 ARP；
4. 全部通过后才允许 `/api/traffic/start`。

如果 P3 返回 `topology_not_ready`，engine 启动请求返回 409/503 并带原因；
不要让前端误以为已经可以压测。

## 6. 预置 topology spec

在 `/home/lab/sdn-viz/topology_specs/` 新增：

### `p3_grid4x4.json`

- 16 交换机 + h1..h4；
- h1/h2/h3/h4 的 IP/MAC 必须与 P3 config 一致：
  `10.0.0.1..4/24`、`00:00:00:00:00:01..04`；
- 交换机链路 10Mbps、delay 2ms、loss 0；
- 与 P3 4×4 网格链路一致（24 条交换机链路 + 4 条主机链路）。

### `p3_dumbbell.json`

- 4 交换机：s1,s2,s3,s4；
- 链路：s1-s3、s1-s2、s2-s4、s4-s3；
- h1/h2→s1，h3/h4→s3；
- 10Mbps。

### `p3_funnel_single_sink.json`

用于 CUSTOM 局限场景：

- s1(h1)、s2(h2)、s3(h3) 三个源边缘；
- s4/s5 核心，s4-s5 互通；
- s6 接 h4；
- 至少保证 s1/s2/s3 能经 s4/s5 到 s6；
- h4 接入链路是唯一出口，h4 固定 10Mbps；
- 具体链路数不固定，但要连通、无环或可路由，展示上能明显看出多源汇聚到 h4。

所有预置 spec：

- 只允许 h1..h4 进入 P3 压测；
- 拓扑库 UI 中标记“P3 压测可用”；
- 其它编辑器拓扑仍可 apply 至 Mininet 供 sdn-viz ping/UDP 使用。

## 7. P3 压测安全校验

用户要求：

- 手动绘制并 apply 的拓扑，如果缺少 h1/h4 或 h1/h4 不连通，
  **不能启动 P3 压测**；
- 但不能破坏 sdn-viz 原有“手动拓扑 + 下发”功能。

在 agent/Flask 中增加统一校验：

1. 必须有 MAC `00:00:00:00:00:01` 和 `00:00:00:00:00:04`；
2. h1 与 h4 必须能互相 ping 通（`net.ping([h1,h4])`，0% loss）；
3. 其他 supported_hosts（h2/h3）必须存在（预置 trace 会用到）；
4. 所有 P3 压测链路的 `bw` 必须是 10Mbps（与 P3 small profile 一致）；
5. 校验结果写入 `p3_ready` + `reason`。

失败返回：

```json
{
  "ok": false,
  "error": "p3_topology_unsupported",
  "message": "当前拓扑无法满足 P3 压测路径要求，请检查主机连通性"
}
```

前端行为：

- 手动编辑应用仍可成功；
- P3 压测/流量按钮禁用或点击后弹出上述错误；
- 预置拓扑库的 P3 spec 才显示“压测可用”。

## 8. P3 控制器兼容

保持 P3 控制器现有能力：

- LLDP 自动发现、`/api/topology` 实时拓扑；
- 算法切换、`/api/route`、流表、`/api/metrics/history`；
- 对未知主机/任意拓扑返回 404/503，不崩溃、不死锁；
- 首版 h1..h4 主机解析/默认流保持不变；
- 彻底停用 P2 controller，避免 8080 冲突。

不要修改 P3 算法；如果为了 sdn-viz spec 需要调整，只允许在
sdn-viz agent 侧传 host 列表和带宽，不改 P3 路由逻辑。

## 9. 前端三块功能

### 9.1 算法思路动画

- 独立“算法原理”页签；
- 固定示意小拓扑（不连 Ryu/Mininet）；
- 三套纯前端动画：
  - SPF：逐跳最短路；
  - MST：先建树再走树路径；
  - CUSTOM：按剩余带宽给边上色/改道；
- 有播放/暂停/重播；明确标注“示意图，不是现场流量”。

### 9.2 CUSTOM 局限场景

- 独立“局限性演示”页签；
- 使用 `p3_funnel_single_sink.json`；
- 启动 `all→h4` 的真实 trace（可用 P3 现有 `/api/traffic/start`
  with trace 文件）；
- 实时读 P3 `/api/topology` 的 utilization；
- 重点高亮 h4 接入链路变红，并显示 min-cut 说明；
- stop 后必须回落；失败显示明确错误，不伪造数据。

### 9.3 对比展示

- 一栏模式：当前 P3 拓扑实时流量，显示当前策略；
- 两栏模式：两栏只能回放**之前真实采集过**的同一拓扑、同一 trace 数据，
  必须显式标注“历史回放，非实时”；
- 不允许把一栏实时数据和另一栏历史数据混成“同时对比”；
- 没有对应采集数据时禁用两栏，提示需要先跑一次采集；
- 保留 heavy/light/dumbbell 的历史场景回放（见
  `docs/FRONTEND_SCENARIO_PROMPT.md`）。

## 10. 验收清单

1. `start_all.py` 只启动 P3 controller，不再启动 P2；
2. `/api/health` 同时显示 P3 Ryu、agent、engine；
3. 预置 grid4x4/dumbbell/funnel apply 后，P3 发现 4 主机、默认流就绪；
4. 一栏实时：启动/停止流量、active flows、utilization 正常；
5. 手动拓扑：
   - 含 h1/h4 且连通 → P3 压测可用；
   - 缺 h1/h4、断连、非 10Mbps → 400/409 明确错误；
   - sdn-viz 原有 ping/UDP 仍可用；
6. 重建：流量运行时 apply 新拓扑，engine 先停、无 iperf/僵尸、
   P3 控制器不崩、重建后可再次启动；
7. 算法动画不依赖后端，刷新页面仍可播放；
8. 局限场景能看到 h4 接入链路变红并在 stop 后回落；
9. 两栏回放有“历史回放”标签，无 Mock；
10. `./run_tests.sh` 和新增 agent/engine 集成测试通过；
11. 不修改 `/home/lab/project2`。

## 11. 分阶段执行

1. **阶段 A：引擎迁移**
   - 复制 `p3_traffic`；
   - agent 启动 engine、host adapter、8090；
   - `start_all.py` 改 P3 controller；
   - 先在预置 grid4x4 跑通单流。
2. **阶段 B：拓扑与安全**
   - 三个 spec；
   - 重建生命周期；
   - h1/h4/带宽校验；
   - 手工拓扑 apply 回归。
3. **阶段 C：前端功能**
   - 算法动画；
   - 漏斗局限实时；
   - 当前拓扑一栏实时 + 两栏历史回放；
   - 场景回放动画（已有提示词）。

每阶段结束给用户可回滚点和验收命令，不要一次性大改。

## 12. 已知风险

- P3 默认流 priority 100 与 sdn-viz path/apply priority 100 冲突；
- P3 controller 和 engine 各有一个 UDP 端口分配器，需保持“controller 返回值优先”；
- spec 默认 100Mbps 与 P3 small 10Mbps 不一致，压测必须校验；
- rebuild 期间 agent job 与 engine 有竞态，必须统一 stop/锁/generation；
- agent 是系统 Python 3.9/root，P3 engine 副本不能依赖 Ryu 或 venv-only 包；
- 不在 P3 里新增 sdn-viz 依赖；P3 控制器算法保持只读。
