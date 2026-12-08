# SDN 可视化平台（sdn-viz）

Mininet 拓扑 + Ryu 流量的实时可视化。浏览器端用 vis-network 画图，
数据来自 Ryu 的 REST API，经过一个本地反向代理（解决 CORS）。

新版工作台（`static/index.html` + Flask `app.py`）在旧版 v2 功能之上加入了
**拓扑编辑器、应用至 Mininet（在线重建）、DeepSeek 自然语言生成拓扑**，
见第〇节。旧页面 `mininet-topo.html` / `mininet-topo-v2.html` 与 `serve.py`
仍然保留，互不干扰。

---

## 〇、新版工作台（Flask + 拓扑编辑器 + AI）

### 0.1 一键启动（推荐）

```bash
cd /home/lab/sdn-viz
.venv/bin/python start_all.py              # 默认 topology_specs/p3_grid4x4.json
.venv/bin/python start_all.py --spec topology_specs/p3_dumbbell.json
.venv/bin/python start_all.py --no-pingall --open
```

`start_all.py` 依次启动：

1. P3 Ryu 控制器：`/opt/ryu-venv/bin/ryu-manager --observe-links
   ryu.app.ofctl_rest /home/lab/project3/ryu_app/project3_controller.py`
2. Mininet 控制代理（root，系统 `python3`）：
   `sudo -A /usr/bin/python3 mininet_agent.py --spec <spec> --no-cli
   --controller-port 6653 --ryu-rest http://127.0.0.1:8080
   --p3-engine-port 8090 --p3-hosts h1,h2,h3,h4`
   （agent 内嵌 P3 流量引擎，监听 8090）
3. Flask：`.venv/bin/python app.py`（默认 `0.0.0.0:8000`，宿主机可访问）

**sudo 密码**：agent 由 `start_all.py` 的子进程启动，**没有终端**，所以不能靠
`sudo -v` 的终端缓存，也不能在终端里等输入。`start_all.py` 会自动找
`zenity` / `ssh-askpass`，通过 `SUDO_ASKPASS` 弹图形密码框（密码只由用户
在弹窗输入，脚本不读取、不落盘）。机器上至少要有一个助手：

```bash
sudo apt install zenity      # 本机已装，DISPLAY/WAYLAND_DISPLAY 可用即可
```

找不到助手或没有图形会话时，`start_all.py` 会直接报错退出并给出两种替代做法，
不会启动到一半才失败。pre-auth 在无 tty 会话里执行，时间戳按 ppid 记录，
agent 子进程可直接复用，通常只弹一次密码框。

同理，agent 是 root 进程，普通用户的 `kill` 发不到它；`Ctrl+C` 收尾时
`start_all.py` 会用 `sudo -n kill -- -<pgid>` 停止整组（时间戳过期则走 askpass），
仍然失败会提示手动 `sudo pkill -f mininet_agent.py`。

日志在 `run/{ryu,agent,flask}.log`；`Ctrl+C` 依次停止（agent 先停引擎与网络，
再 Ryu，最后 Flask）。启动后会等待 `/api/health` 中 P3、agent、engine 就绪，
默认跑一次 pingall 让控制器发现主机。改前端后普通刷新即可（资源带 `?v=`）。

三个终端手动启动时（调试用）：

```bash
# 终端 1
/opt/ryu-venv/bin/ryu-manager --observe-links \
    ryu.app.ofctl_rest /home/lab/project3/ryu_app/project3_controller.py
# 终端 2（root；--no-cli 才允许在线重建）
# 注意用系统 python3：Mininet 装在 /usr/lib/python3/dist-packages，项目 venv 里没有
sudo python3 /home/lab/sdn-viz/mininet_agent.py \
    --spec /home/lab/sdn-viz/topology_specs/p3_grid4x4.json --no-cli \
    --controller-port 6653 --ryu-rest http://127.0.0.1:8080 \
    --p3-engine-port 8090 --p3-hosts h1,h2,h3,h4
# 终端 3
/home/lab/sdn-viz/.venv/bin/python /home/lab/sdn-viz/app.py
```

旧页面 `mininet-topo*.html` / `serve.py` 已停用，仅作历史参考；新工作台是
唯一支持入口。

### 0.2 拓扑 spec（唯一真源）

`topology_spec.py` 是编辑器草稿、AI 生成结果、Mininet 重建共用的校验器；
`topology_specs/` 是网页「拓扑库」管理的文件库，启动基线（baseline）默认是
`topology_specs/p3_grid4x4.json`（`SDNVIZ_SPEC` 可改），当前生效文件（active）
初始等于基线。

```json
{
  "version": 1,
  "name": "grid20",
  "switches": [{"name": "s1", "dpid": 1, "x": 120, "y": 80}],
  "hosts": [{"name": "h1", "ip": "10.0.0.1/24",
             "mac": "00:00:00:00:00:01", "x": 40, "y": 40}],
  "links": [{"a": "s1", "b": "s2", "port_a": 1, "port_b": 1,
             "bw": 100, "delay_ms": 2.0, "loss": 0.0}]
}
```

- `links` 包含**所有**物理链路（交换机↔交换机、主机↔交换机）；主机度数必须为 1。
- `bw` Mbps（1–1000）、`delay_ms`（0–1000）、`loss` 是 0–1 小数
  （写进 `TCLink` 时 ×100 变成百分比）。
- 端口可省略，服务端按最小空闲端口补齐；`dpid` / IP / MAC 缺省时自动生成。
- 上限 64 节点 / 256 链路，且必须连通；校验失败返回 422 与中文原因。

**文件库与 active / baseline（T9C）**：

- 文件库目录固定为 `config.SPEC_DIR`（`topology_specs/`），网页「拓扑库」
  页签常驻显示**完整绝对路径**；只接受库内 ASCII `.json` basename，
  拒绝路径穿越、隐藏文件、目录与符号链接，单文件上限 1 MiB。
- `baseline_path` = `start_all.py` 启动时使用的 spec，运行期不可变；
  `active_path` = 当前 `/api/spec` 的来源，**只存在内存里**。
  重启 Flask 后 active 回到 baseline，即回到 `p3_grid4x4`。
- 应用成功后：结果与来源文件规范化后相同 → active 指向原文件、**不写盘**；
  否则新建 `custom_<name>-<时间>-<微秒>.json` 并切 active；失败/回滚不改
  active。**任何情况下都不覆盖已有文件**（`O_CREAT|O_EXCL`，重名加 `-2`）。
- 删除保护：active 与 baseline 返回 409，其余文件需在页面二次确认。



### 0.3 Flask API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | P3 Ryu / agent / 流量引擎聚合状态（含 `p3`、`engine`、`p3_ready`） |
| GET | `/api/topology` | spec + P3 发现态 + agent 主机 + `utilization/capacity/tx/rx/weight/status` 合并模型（`source:"live"`） |
| GET | `/api/spec` | 当前生效的规范化 spec + `file/rel_path/abs_path/spec_dir` |
| POST | `/api/spec/validate` | 只校验，不写盘、不接触 Mininet |
| GET | `/api/specs` | 文件库列表 + `dir/active/baseline`（坏文件标 `valid:false`） |
| GET | `/api/specs/<file>` | 单文件详情（路径/大小/mtime/sha256/校验/规模） |
| POST | `/api/specs/load` | `{file}` → 只读载入 spec，不改 active |
| POST | `/api/specs/save` | `{spec,name?}` → 201 新建 `custom_*.json`（上传/草稿另存） |
| POST | `/api/specs/copy` | `{file,name?}` → 201 复制为新 `custom_*.json` |
| GET | `/api/specs/download/<file>` | 原始 JSON 附件下载 |
| DELETE | `/api/specs/<file>` | 删除；active/baseline 返回 409 |
| GET | `/api/path?src=&dst=&mode=bfs\|dfs` | Flask 侧算路（不依赖 P2 硬编码）；DFS 返回 `visited_nodes_count` / `paths_enumerated` / `elapsed_ms` / `completed` |
| POST | `/api/path/apply` | `{src,dst,mode,bidirectional}` → 经 Ryu `ofctl_rest` 装 `cookie=0xD20D, eth_dst` 流，返回 `flows_installed` |
| POST | `/api/path/clear` | `{src,dst,bidirectional}` → 按两个 MAC 删除路径流，返回 `delete_requests` |
| GET | `/api/flows` | 真实流表增量（流量高亮数据源） |
| GET | `/api/flows/<dpid>` | 单交换机完整流表（节点详情手动刷新） |
| POST | `/api/topology/apply` | `{spec?, source_file?}` → 202 `{job_id}`，交给 agent 重建；`spec` 优先，只给 `source_file` 时从库内读取 |
| GET | `/api/topology/apply/<job_id>` | 重建进度（stage/status/logs/elapsed_ms）+ 结算字段 `spec_saved/saved_to/saved_file/active_switched/superseded/active_spec` |
| POST | `/api/topology/reset` | 重新应用 agent 启动时的基线 spec |
| GET | `/api/ai/status` | `{configured, model, base}`，**不返回 key** |
| POST | `/api/ai/topology` | `{"prompt":"..."}` → 规范化 spec（只生成草稿） |
| GET | `/api/p3/health`、`/api/p3/topology` | P3 控制器健康/原始拓扑 |
| GET | `/api/p3/validate` | agent 的 P3 压测安全校验（h1/h4、10Mbps、ping、默认流） |
| GET/POST | `/api/traffic/status`、`/api/traffic/start\|stop` | 代理 P3 流量引擎（显式路由，不走 agent 兜底） |
| GET/POST | `/api/algo/status`、`/api/algo/switch` | P3 算法状态/切换 |
| GET | `/api/metrics/history\|current` | P3 利用率历史/当前 |
| GET | `/api/experiments/scenarios[/<id>]` | P3 历史场景数据（只读透传） |
| GET | `/api/captures/status` | 当前/最近一次压测采集状态 |
| GET | `/api/captures[/<id>]` | 本机采集列表/完整样本 |
| GET | `/api/showcase/topologies` | 本机采集按拓扑签名/标签分组 |
| GET | `/api/showcase/datasets?signature=` | 展示页对比用的本机采集摘要 |
| POST | `/api/demo/record_funnel` | 数据维护：一键录制 funnel all→h4 拥堵场景（单实例，busy 409；展示页已移除按钮） |
| GET | `/api/demo/record_funnel/status` | 录制阶段/耗时/活跃流/结果 |
| * | `/stats/*`、`/topology`、`/links`、`/hosts`、`/check`、`/paths/*` | 原样代理到 Ryu |
| * | 其余 `/api/*` | 代理到控制代理（ping/pingall/udp 等） |

所有响应 `Cache-Control: no-store`；上游超时 504、不可达 502，错误体统一为
`{"ok":false,"error":"...","message":"..."}`。

### 0.4 应用至 Mininet（在线重建）

- 编辑器草稿只存 `localStorage.sdnviz.editor.draft`；点「应用至 Mininet」
  且勾选二次确认后才 POST `/api/topology/apply`。
- **只有以 `--no-cli` 启动的 agent 才允许重建**；CLI 模式返回 409。
- 重建期间 agent 拒绝新的 Ping/PingAll/UDP（409），页面禁用相关按钮。
- 流程：停 P3 引擎流并等 `active_flows=0` → 停 Ping/PingAll/UDP →
  备份旧 spec → `net.stop()` → 按新 spec 构建 → 刷 hosts →
  `engine.replace_hosts()` → 等 Ryu 发现新 DPID（20s，不致命）→
  同步 ARP 预热 → 等 P3 `topology.ready` + `default_flows_installed==4*N`
  （30s）→ 重试 h1→h4 warm ping → 写 `run/current-topology.json`。
  P3 门通过才置 `p3_ready=true`；未通过时重建仍可 done（ping/UDP 可用）
  但 `p3_ready=false` 并记录原因。
- 失败自动用 last-good spec 回滚，任务状态为 `failed` 且 `rolled_back:true`；
  回滚也失败时需要人工检查（`sudo mn -c` 后重启 agent）。
- 应用成功（`status=done`）后 Flask 才结算 active：结果与来源文件相同就复用
  原文件，不同则另存新的 `custom_*.json` 再切 active；后台观察线程保证
  「浏览器关掉也会结算」，GET 轮询与观察线程用 job 注册表和锁去重。
  **旧文件字节永远不变**；失败/回滚不写文件、不切 active。
- 旧网络对象可能残留 OVS 端口时，先 `sudo mn -c` 再启动。

### 0.5 AI 生成（DeepSeek）

- **只接 DeepSeek 官方 API**，key 只从环境变量 `DEEPSEEK_API_KEY` 读取，
  不写进代码、配置文件、日志或响应体。可选：`DEEPSEEK_MODEL`
  （默认 `deepseek-chat`）、`DEEPSEEK_BASE`（默认 `https://api.deepseek.com`）、
  `DEEPSEEK_TIMEOUT`（默认 30s）。
- 未配置 key 时 `/api/ai/status` 返回 `configured:false`，编辑器里「生成草稿」
  按钮禁用并提示配置方法；**没有本地规则兜底，也不会伪造结果**。
  Flask / `start_all.py` 启动日志只打印「AI：已配置（model=…）」或
  「AI：未配置…」，不含 key；切到 AI 页签会重新检查配置（3s 节流），
  重启 Flask 后不需要退出编辑器。
- 生成结果必须通过 `normalize_spec`；首次不合法会自动带错误让模型修一次，
  仍失败返回 422 `ai_invalid_topology`。
- AI 只把 spec 载入编辑器草稿（可撤销、可继续编辑），**不会自动应用**；
  画布左上角显示「草稿编辑 · 未应用」，确认后再点应用。
- 启动方式：
  ```bash
  DEEPSEEK_API_KEY=sk-... .venv/bin/python start_all.py
  # 或只重启 Flask 那一项，改动 key 不需要动 Ryu/Mininet
  ```

### 0.6 新版文件

| 文件 | 作用 |
|---|---|
| `app.py` / `config.py` | Flask 入口与配置（端口、上游、P3、spec、DeepSeek、captures） |
| `start_all.py` | 一键启动 P3 Ryu + agent(root，含流量引擎) + Flask，写 `run/*.log` |
| `topology_spec.py` | spec 校验/规范化（agent 与 Flask 共用）、`p3_static_check` |
| `topology_specs/` | 文件库：`p3_grid4x4.json`（启动基线）、`p3_dumbbell.json`、`p3_funnel_single_sink.json`、`random20/grid20/sample_3x3`、算法演示用的 `demo_weighted_{ring,mesh,ladder}.json`、CUSTOM 局限分析用的 `demo_custom_trap.json`、运行时 `custom_*.json` |
| `backend/` | `ryu_client` / `agent_client` / `p3_client` / `topology_service` / `flow_service` / `path_service` / `ai_service` / `capture_service` / `demo_recorder` / `p3_traffic/` |
| `backend/p3_traces/` | T35 数据维护用本地 trace：`funnel_all_to_h4.json`（h1/h2/h3 各 6 Mbps 发往 h4，45s；展示页不再显示一键录制按钮） |
| `captures/` | 运行期本机压测采集 `cap_*.json`（真实 P3 指标，自动生成；不预置） |
| `static/` | 新版页面：`index.html`、`css/`（含 `showcase.css`）、`js/app.js`（渲染/流量/路径/布局）、`js/editor.js`、`js/library.js`、`js/p3ui.js`、`js/showcase.js`（P3 展示页/算法动画/采集对比/局限性分析）、`static/data/p3_showcase/`（离线数据包，含 `limitation/custom_greedy_trap.json`） |
| `tests/` | 现有单测 + `test_p3_traffic`、`test_p3_api`、`test_specs_p3`、`test_showcase_data`、`test_demo_topologies`、`test_custom_limitation_data` |
| `mininet_agent.py` | v1.6：`--spec` 构建 + `/spec`、`/topology/apply`、`/topology/reset`；内嵌 P3 流量引擎（8090）、`/p3/validate` 安全校验与 `health.p3_traffic` |

**P3 展示页「局限性分析」**：不再使用 4×4 重载或 funnel 回放，而是
`demo_custom_trap`（6 交换机、全 10 Mbps）的 CUSTOM 贪心陷阱。流剧本
F0/F1 h1→h3 4/5 Mbps、F2 h2→h4 6 Mbps；SPF/MST 让 F1 留在短路 X，
峰值 90%、0 超卖；CUSTOM 把 F1 改到绕路 Y，F2 到达时 `s4-s5` 5+6=11/10
=110%，1 条流超卖。数据由 `tools/build_custom_limitation_data.py` 调用
P3 真实 `residual.py`/`spf.py`/`mst.py` 离线逐流推演，页面固定标注
「P3 算法推演 · 非实测」；侧栏知识卡说明逐流贪心、不重路由、无未来预留。
展示页已移除一键录制按钮，`demo_recorder`/`/api/demo/record_funnel*`
仅作为数据维护能力保留。算法对比页只读**本机实测采集**的利用率
（`peak_max_util` 峰值最大 / `mean_active_link_peak_util` 活跃链路峰值平均），
不再提供「预置数据」源和平均跳数图；顶部「采集拓扑」
下拉从 `/api/showcase/datasets` 全量分组，优先当前拓扑、没有采集时选最新
采集，「刷新采集」重新拉取全量，避免新采集因当前拓扑不匹配而不显示。
`summary_grid.json` / `summary_custom_trap.json` 文件保留但不再被页面引用。

跑测试（venv 里没有 Mininet，需借系统 dist-packages）：

```bash
cd /home/lab/sdn-viz
PYTHONPATH=/usr/lib/python3/dist-packages .venv/bin/python -m unittest discover -s tests
```

### 0.7 底部控制坞 / 路径面板 / 自由布局

新版页面在画布底部常驻一个毛玻璃控制坞（`#dock`，编辑模式下隐藏），
三块内容：

1. **状态条**：Ryu / Agent 在线状态、当前 spec 名、正在运行的任务
   （`#dsRyu`、`#dsAgent`、`#dsSpec`、`#dsJobs`，每 5s 由 `/api/health` 刷新）。
2. **主机测试**：源/目的、载荷（`#testSizeUnit` 可切 **B / KB**，1 KB=1024 B）、
   包数、间隔、时长；输入框下方常驻范围提示
   「载荷 8–65000 B（0.008–63.477 KB） · 包数 1–100（PingAll ≤20） ·
   间隔 0.2–10 s · 时长 1–60 s」；
   `单次 Ping` / `持续 Ping / 停止` / `PingAll / 停止` / `UDP 单向 / 停止`。
   **选完宿主不会自动 ping**，必须点按钮；实时流量模式下也能启动，
   任务期间流量轮询切到 300ms（`POLL_FAST_MS`）；流表增量有 2.5s
   `HOLD_MS` 线性衰减，避免 ping 时边逐段闪。
   单次 Ping 预计超过 55s 时自动收敛包数（代理超时 60s）。
   **ping 动画使用的路径**：若 `S.path.applied` 与当前源/目的一致，按
   applied.mode（BFS/DFS）请求路径；否则用 BFS（控制器实际最短转发）。
   不再固定用 BFS，避免「已下发 DFS，光点却走最短路」。
   **ping 的方向演示不再用 `ov:` 箭头**：`startPingFx()` 把整条路径交给
   覆盖层 `<canvas id="pingFx">`，**全路径只有一个主题色光点**（带短拖尾），
   沿 vis 实际绘制的边曲线移动：每帧用 `network.body.edges[id].edgeType
   .getPoint(t)` 采样 `continuous` 曲线，再 `canvasToDOM` 转坐标，
   按弧长定位（`FX_SPEED=0.28 px/ms`，最短 900ms，终点停顿 220ms）；
   路径方向与物理链路相反时翻转 `t`，`edgeType` 缺失时回退直线。
   光点用径向渐变辉光 `drawImage`（不用 `shadowBlur`），**不画纯色实心核心**；
   配色固定为：主题 A 链路 `#3F8FA0` / 光点 `#2F9FB5`，主题 B 链路
   `#4F7FC4` / 光点 `#3D8CE0`（`pingFxColors()`，不随深浅色变化）。ping 期间拓扑暂停
   显示流量颜色/数字/告警，ping 路径用上述链路色加粗（3.4）、其余链路
   `edgeDim` 淡化，侧栏统计仍显示真实值。ping 结束、停止、失败或切换拓扑时
   `stopPingFx(true)` 会取消 rAF、清空画布、隐藏覆盖层，并清掉路径叠加与
   流量 hold，拓扑回到初始状态。
3. **路径**：`BFS 最短 / DFS 最长`、`计算路径`、`应用路径`、`清除路径`、
   `同时下发反向路径`；结果行显示路径链、访问节点、枚举路径、耗时、下发流数，
   DFS 因预算提前停止时会标「已提前停止」。计算/应用后画布进入**静态路径态**：
   路径链路用 `--path-amber`（浅色 `#E3A455` / 深色 `#F0B76A`）加粗（4.6），
   路径外链路 `edgeDim`、宽 1；路径节点图标 `path` 态（琥珀描边、×1.15），
   非路径节点 opacity 0.62；期间不显示流量颜色/数字。**T16R 起静态路径
   不再显示 `ov:` 去/回程方向箭头**，`S.ping.visible` 保持为空；
   「同时下发反向路径」只影响 apply/clear 的请求体。`清除路径` 成功后
   `hidePathOverlay()` + `recompute(true)`，琥珀层与节点强调一起消失；
   重复应用不叠边。应用后 20s 内开始 ping/UDP 不会重复下发，超过 20s 会
   自动补一次双向 apply（`ensurePathFresh`）。
4. **运行终端**：`#termBody`，所有 job 状态、路径结果、下发/清除明细、
   上游错误都写在这里；同名任务行原地刷新，最多保留 400 行。

**流量页签（T27）**：侧栏「流量」页签（`#tabTraffic` / `#paneTraffic`，
`static/js/p3ui.js` + `p3ui.css`）提供单流速率 **1–10 Mbps（默认 5）**、
并发 **1–30（默认 10）** 的数字框+滑杆；启动时构造 N 条 `t=0` 的内联
trace（固定速率、长时长）发给 `/api/traffic/start`，保证固定并发语义。
面板另有 **负载标签（重载/轻载/自定义）** 与可选备注，随请求的
`sdnviz` 字段发送；Flask 转发 P3 前剥离，并据此启动 `captures/` 本机采集。
运行中改参数只提示「参数已修改，请点击【重新启动】生效」，重启先 stop
等 active=0 再 start。状态卡显示策略/活跃流/运行时长/校验原因/错误；
启动后立即触发拓扑与流表刷新。利用率趋势用本地 ECharts
（`static/vendor/echarts.min.js`），仅运行中/停止后 10s 内每 2s 拉
`/api/metrics/history?limit=60`，空闲显示「无流量」且不轮询；
横轴取 `s.ts`（不是 `s.t`），tooltip 用 3 位精度显示小值。
未 `p3_ready` 时启动按钮禁用并显示原因。

Trace 的 `duration_s` 必须 ≤65530：P3 `hard_timeout=ceil(duration+5)`
写 OpenFlow uint16，86400 会触发 `'H' format requires...`；T27 用
60000，Flask 对超限返回 400 `invalid_trace_duration`。终端会记录
校验结果、活跃流变化、每 10s 摘要与引擎错误。速率回退色卡上限为
**10 Mbps**（`RATE_MAX=1.25e6 B/s`），图例不再显示 Gbps。

**链路着色依据**：概览图例的「按流量 / 按利用率」切换
（`localStorage.sdnviz.links.colorMode`，默认 rate）。util 模式按
P3 `/api/topology` 的 `utilization`：≈0%（≤0.05% 空闲噪声）灰 /
(0.05,40) 绿 / 40–80 黄 / 80–100 红 /
>100 紫虚线 +「超卖」；数值不常驻，悬停 `#edgeTip` 显示链路 id、
utilization、capacity；点击 Popover 也显示同样字段。节点图标只在 >100%
显示紫色 !，80–100% 链路红色但节点不带感叹号。编辑模式、
ping FX、静态琥珀路径仍优先于着色模式。

**自由布局**：

- spec 的 `x/y` 是权威坐标；实时模式拖动节点会把四舍五入后的坐标写进
  `localStorage.sdnviz.live.positions`，`applyTopology` 优先使用它，
  刷新后保持。编辑器模式拖动仍写草稿 `x/y`，不碰 localStorage。
- **全程不用 vis 物理引擎**（`physics:{enabled:false}` 常驻，没有任何
  `setOptions({physics:...})` 入口）。拖动 = 有界跟随：被拖节点跟手，
  一跳邻居按 20% 位移跟随（单方向封顶 36px），松手 260ms 回位，非邻居不动；
  拖动/选中时非聚焦节点 opacity 0.55、非聚焦边透明度 .13（轻微虚化）。
- 「重置布局」清除覆盖坐标并 fit。
- 编辑器「布局」块有 `重置布局`（网格重排）、`一键散开布局（一次性计算）`、
  `坐标取整`。散开布局是**纯前端 Fruchterman–Reingold 计算**（O(n²) 斥力 +
  弹簧引力 + 向心引力 + 降温，140–320 轮），算完直接写草稿 x/y 并重绘一次，
  不启用 vis 物理、不跑 rAF 循环；实现见 `static/js/editor.js`
  的 `spreadLayoutDraft()`。
- 编辑器「模板」块可选 **Grid / Ring / Star / Line**，并用两个数字框指定
  **交换机数 / 主机数**（各 1–63，两者合计 ≤64，超出会压缩主机数并回写输入框）；
  主机按顺序轮流挂到各交换机下、每台度数 1，端口由 `assignPorts()` 补齐。
  实现见 `buildTemplate(kind, nSwitches, nHosts)` / `templateCounts()`。
- 想「把眼前拓扑拿来编辑」用「从当前 Mininet 导入」（读 `/api/spec` 的生效
  spec），不要再另做从画布抓取的一份（曾做过，2026-11-11 因功能重复删除）。
- **编辑器只有一个浮窗** `#editorPanel`（顶部 `#editorBar` 已于 2026-11-11 合并删除）：
  标题栏（草稿名 / 未保存 / 折叠 / 退出）+ 常驻工具行 + 常驻信息 + 三个页签
  「手绘生成 / 模型生成 / AI 生成」+ 底部撤销/重做/校验/应用。工具行与操作常驻，
  不随页签切换；手绘页签 = 节点属性 + 布局 + 草稿文件，模型 = 模板数量，AI = DeepSeek。
  - 拖动标题栏移动（复用 app.js 的 `initPanelDrag`，双击标题栏复位），
    位置存 `localStorage.sdnviz.demo.panels.editor`；
    页签与折叠状态存 `sdnviz.editor.chrome = {tab, collapsed}`。
  - **编辑器面板打开前是 `display:none`，量不到尺寸**：`applyStoredPanels()`
    必须跳过隐藏面板（`applyPanelPosition` 里的 `hasAttribute("hidden")` 判断），
    由 `openEditor()` 在显示并渲染后再调 `B.applyPanelPosition("editor")`。
  - 编辑器用 **860px** 断点（`mqEditorMobile` / `panelMobile`），不要复用
    inspector/edge 的 720px；≤860px 变贴底抽屉，JS 会清掉内联坐标。
- 实时模式双击节点会打开编辑器并选中该节点（`window.__editor.openAt`）。

**节点图标**：`vis` 的 `shape:"image"`，图标是内联 SVG data URI
（交换机六边形芯片 / 主机笔记本：屏幕 + `>_` + 底座），发光用 `feDropShadow`
烘焙进 SVG，**不要改回 canvas `shadowBlur` / vis `shadow`**。
`iconDataUri(group, state)` 有 `normal / selected / alarm` 三态并参数化缓存，
切换主题时 `resetIcons()` 后重绘。图标主色经 `iconTone()` 处理：浅色主题
先加深一档，再按 WCAG 非文本 3:1 对当前 `--bg-base` 兜底；深色主题保持原色。
**告警态**：链路利用率 `rate×8 ÷ (bw×1e6) > 0.8` 时两端节点变红并带 `!` 徽标
（`S.nodeAlarm`，每轮 `recompute()` 重算；草稿编辑模式不告警）。

**伪 3D 景深（T8）**：图标 SVG 里先一层黑色落影
（`dy=3.6 / stdDeviation=4.6 / flood-opacity .36，深色 .50`），再叠彩色发光。
idle 时 `#topology canvas` 整体 `drop-shadow`（CSS，见 `stage.css`）；
拖动/缩放/悬停触发 `markCanvasActive()` 给 `.stage` 加 `.is-interacting`，
700ms 后恢复——**不要在交互中保留整块画布滤镜**。缩放按
`<0.75 / 0.75–1.4 / >1.4` 三桶调节点尺寸（主机 `.88/1/1.12`、
交换机 `.95/1/1.05`），只在桶变化时重算；`recompute()` 开头会同步一次桶，
覆盖 `fit()` / `moveTo()` 不触发 zoom 事件的情况。

**拓扑库页签（T9C）**：侧栏第 5 个页签 `#tabSpecs` / `#paneSpecs`，
由 `static/js/library.js` 驱动。它常驻显示文件库**完整路径**、当前生效文件与
启动基线，列表带「生效 / 基线 / 无效」徽标，支持刷新、上传本地 JSON、
复制选中、下载、删除（二次确认）、载入编辑器（不自动应用）与「应用至
Mininet」（`source_file` 走 `/api/topology/apply`，成功后列表 active 更新）。
编辑器「草稿文件」行的「保存到文件库」调用 `__editor.saveToLibrary()`，
只新建 `custom_*.json`，不应用、不清除 dirty。

---

## 一、项目背景 / Project 2 的 7 个任务目标

> ⚠️ **待补**：这一节需要 Project 2 的任务清单原文。
> 本文件初版是在没有该清单的情况下写的，为避免编造，此处留空。
> 请把 7 个任务目标贴进来（或直接编辑本文件）。
>
> 目前只确定了其中一条（来自本阶段收尾时的决定）：
> **任务 2 = 拓扑自动发现**——把前端从「写死 h1/s1/h2」升级为从 Ryu 自动读取拓扑，
> 见第六节待办。

---

## 二、可视化平台使用说明

两个页面并存，按需选用：

| 页面 | 定位 | 启动 |
|---|---|---|
| `mininet-topo.html` | **第一版**：手工端口映射，单交换机最小场景，用来对照早期实现 | §2.1 |
| `mininet-topo-v2.html` | **第二版（日常用）**：拓扑自动发现、路径计算、流表、Ping/UDP | §2.2 |

### 2.1 第一版：`mininet-topo.html`（手工端口映射）

第一版不依赖 Project 2 的控制器，用 Ryu 自带的 L2 学习交换机 + `ofctl_rest`。
三个终端：

```bash
# 终端 1：Ryu（simple_switch_13 负责转发，ofctl_rest 提供 /stats/*）
ryu-manager --observe-links ryu.app.simple_switch_13 ryu.app.ofctl_rest

# 终端 2：Mininet（2 台主机接同一台交换机）
sudo mn --topo=single,2 --controller=remote --switch=ovsk

# 终端 3：静态页面 + /stats 反向代理
python3 /home/lab/sdn-viz/serve.py
```

打开 `http://localhost:8000/mininet-topo.html`，页面上的 API 地址留默认即可。
第一版**不会自动发现拓扑**：主机接在交换机的哪个口，要手工填在「⚙ 设置」里：

```
dpid:端口=主机名 , dpid:端口=主机名 ...
```

默认 `1:1=h1,1:2=h2` 表示 dpid=1 的交换机 1 号口接 h1、2 号口接 h2。
Mininet 里主机接哪个口会变，对不上时改映射即可，不用改代码。
这一版只处理「主机 + 一台交换机」的最小场景；多交换机/自动发现请用 §2.2。

### 2.2 第二版：`mininet-topo-v2.html`（拓扑自动发现）

改用 Project 2 的控制器。`topo_discovery.py` 自己实现了生成树转发，
**不要再叠加 `simple_switch_13`**。它自带 `/topology`、`/paths/*`，
但**不含 `/stats/*`**——流表、流量高亮与清理必须由 `ofctl_rest` 提供。
**要保证前端完整可用，Ryu 启动时必须带上它。**

```bash
# 终端 1（保证前端完整功能）：拓扑发现 + 生成树转发 + /topology + /paths/* + /stats/*
/opt/ryu-venv/bin/ryu-manager --observe-links \
    ryu.app.ofctl_rest /home/lab/project2/ryu_app/topo_discovery.py

# Ryu 侧任务自测用的最新命令（不含 /stats）：
# /opt/ryu-venv/bin/ryu-manager --observe-links \
#     /home/lab/project2/ryu_app/topo_discovery.py
# 用这条时拓扑与路径接口正常，但流表区会 404、流量高亮和清理流表不可用。

# 终端 2：20 节点 4×4 网格（16 交换机 + 4 主机）
# 用控制代理启动，而不是 sudo mn；Ryu 先起后起都行
sudo python3 /home/lab/sdn-viz/mininet_agent.py \
    --custom /home/lab/project2/topo_20nodes.py --topo grid20
# 进入的是同一个 Mininet CLI；pingall 仍可让控制器尽快发现主机
mininet> pingall

# 终端 3：页面 + 代理（/topology、/links、/hosts、/check、/stats/*、/api/* 都走它）
python3 /home/lab/sdn-viz/serve.py
```

打开 `http://localhost:8000/mininet-topo-v2.html`。改过前端后**必须强刷**
（`Ctrl+Shift+R`），否则拿的是缓存。

`mininet_agent.py` 是 root 进程，用 Mininet Python API 建网，并只监听回环地址
（默认 9000）提供 ping 接口。页面里所有 Ping 相关按钮走的都是它：

| 接口 | 用途 |
|---|---|
| `POST /api/ping` | 单次 ping；可带 `count` / `size` / `interval` |
| `POST /api/ping/start` + `GET/DELETE /api/ping/{id}` | 持续 ping（每秒一包） |
| `POST /api/pingall` + `GET/DELETE /api/pingall/{id}` | 所有主机两两 ping；`duration` 秒内**多对并发 + 循环跑**（见 §6） |
| `POST /api/udp/start` + `GET/DELETE /api/udp/{id}` | 单向 UDP：目的端起临时接收 socket，源端只发不等回包；`count` 由页面按「时长 ÷ 间隔」算出 |

主机名先按 `net.hosts` 白名单校验，命令以 argv 形式传给 `node.popen()`，不经过 shell。
已结束的任务会在名额将满时先被淘汰（`ping` / `pingall` / `udp` 三类都是），
避免短时间内反复测试后拿到 429。

> 改动 `mininet_agent.py` 后必须重启终端 2 里的代理进程。正在跑的是旧进程时，
> 新接口（`/pingall`、`/udp/*`、PingAll 的 `duration`/`parallel`）会 404 或被
> 静默忽略；用 `curl -s http://127.0.0.1:9000/health` 看 `version` 是否为当前版本
> （当前 **1.6**）。1.4 增加了 `--spec` 构建模式和 `/spec`、
> `/topology/apply`、`/topology/reset` 重建接口（见第〇节）；
> 1.5 在 agent 内嵌 P3 流量引擎（`--p3-hosts` / `--p3-engine-port` / `--no-p3`），
> `/health` 增加 `p3_traffic` 块；1.6 增加 `/p3/validate` 与
> `/api/p3/validate`（h1/h4、10Mbps、ping、P3 默认流），
> `p3_traffic` 区分 `ready`（基础设施）与 `p3_ready`（安全校验）。

不进入 CLI（只跑代理）：

```bash
sudo python3 /home/lab/sdn-viz/mininet_agent.py --no-cli
```

### 地址与参数

| 项目 | 值 |
|---|---|
| 页面地址 | `http://localhost:8000/mininet-topo-v2.html`（自动发现版）|
| 旧页面 | `http://localhost:8000/mininet-topo.html`（手工端口映射版）|
| 页面上的 API 地址 | 留默认即可（自动取 `location.origin`，即 `http://localhost:8000`）|
| Ryu 原生 API | `http://localhost:8080/stats/switches`、`/stats/flow/{dpid}` |
| 代理监听端口 | 默认 8000，可改：`python3 serve.py 8001` |
| 代理上游 | 默认 `http://localhost:8080`，可改：`python3 serve.py 8000 http://localhost:8080` |
| Mininet 控制代理 | 默认 `http://127.0.0.1:9000`，可改：`MININET_AGENT=http://127.0.0.1:9001 python3 serve.py` |
| 控制代理健康检查 | `curl -s http://127.0.0.1:9000/health`（经代理：`/api/health`）|

**端口映射格式**（「⚙ 设置」对话框里，回车或「应用并重连」生效）：

```
dpid:端口=主机名 , dpid:端口=主机名 ...
```

默认值 `1:1=h1,1:2=h2` 表示：交换机 dpid=1 的 1 号口接 h1、2 号口接 h2。
Mininet 里主机接哪个口会变，对不上时改这里，不用改代码。

### 页面布局：主工作台 + 底部抽屉（v2）

页面始终只有一个工作台，功能详情在**主工作台内**展开，不再跳到全屏页面：

```
┌ header ───────────────────────────────────────────────┐
│ 入口行：Ping 测试 / 路径控制 / 流表（+清理流表）        │
│ Ping 快捷条：源 目的 单次 持续 PingAll UDP 单向 参数 ▾ │
├───────────────────────────────┬───────────────────────┤
│ 拓扑图                        │ 计数                  │
│                               │ 链路速率 ← 可拖动 ──  │
│                               │ 事件                  │
│                               │ 色阶                  │
├───────────────────────────────┴───────────────────────┤
│ 底部抽屉（可拖动高度）: Ping / 路径 / 流表 / 事件 / 命令台│
├───────────────────────────────────────────────────────┤
│ 底部停靠条：命令台最近一条请求                          │
└───────────────────────────────────────────────────────┘
```

- **入口行**：三个入口（Ping 测试 / 路径控制 / 流表）各带一行实时摘要；
  「清理流表」紧挨着「流表」入口，不再单独占一个入口。点击入口在底部打开抽屉。
- **拓扑图左上角**：「立体 / 平面」按钮切换节点绘制（默认立体，状态存
  `localStorage.sdnviz.view3d`）；「重置布局」清除手动拖动保存的位置并重新排布。
  **节点可直接拖动**，拖完位置存 `localStorage.sdnviz.positions`，刷新后沿用。
  **点击任意节点**在右侧打开详情面板；点空白、面板 × 或 `Esc` 关闭。
- **Ping 快捷条**常驻在 header，常用的源/目的与按钮直接可见；载荷、包数、间隔
  收在「参数 ▾」里，展开后生效。默认 h1/h4、4 包 × 56 B、间隔 0.2 s；
  载荷单位可选 **B / KB**（1 KB = 1024 B，发送前换算成字节），
  UDP 与 PingAll 另有各自的「时长」。
- 开始 Ping / 持续 / PingAll / UDP 时，抽屉自动打开的是**流表**视图而不是 Ping
  视图，方便边跑边看流表计数；Ping 明细仍在抽屉的「Ping 测试」标签里。
- **底部抽屉**：点入口或右栏「放大」打开，抽屉内用标签切换
  Ping / 路径 / 流表 / 事件 / 命令台。`Esc` 或「收起」关闭；地址栏会带
  `#ping`、`#paths`、`#flows`、`#events`、`#cmd`，可直接深链打开。
- **两处可拖动分隔条**（都支持拖动、聚焦后 ↑/↓ 微调，并把高度存到 localStorage）：
  - 右栏「链路速率」与「事件」之间：`sdnviz.ratesH`，向下拖增加链路速率区
  - 抽屉顶部：`sdnviz.detailH`，**向上拖增加抽屉高度**（抽屉贴底，方向与右栏相反；
    `initResizer` 的 `invert: true` 就是干这个的）

| 视图 | 行为 |
|---|---|
| Ping 测试 | 单次 / 持续 / PingAll / UDP 单向共用上面的源/目的与参数。单次显示已发送/已接收/丢包率与 RTT；持续 ping 按钮变「停止」，状态栏带载荷（如 `2015 B`）；PingAll 在下方逐对列出结果；UDP 另有「UDP 时长」；状态栏会带本次参数。运行中修改载荷/间隔/时长会自动重启当前任务，改包数只影响下一次启动 |
| 路径控制 | 选源/目的与模式（最短 BFS / 最长 DFS）；`topo_discovery.py` 提供 `/paths/compute` 与 `/paths/apply`。结果区显示完整路径链，四个指标格分别是访问节点数、枚举路径数、计算耗时、下发流数。DFS 为穷举最长简单路径。两个默认勾选项：**同时下发反向路径**（回程也走同一路径，否则 ping 只亮一半）、**拓扑高亮整条路径**（琥珀色，不依赖流表计数） |
| 流表 | 每轮从 `/stats/flow/*` 读取；可切换「显示 LLDP 发现流」、按 DPID 过滤、「只看有流量」。LLDP 默认隐藏，避免持续增长的发现流把业务流挤下去。右上角「清理流表」就在表格旁 |
| 事件 | 与右栏同一份日志，铺满抽屉高度，适合回看轮询、路径、清理过程 |
| 命令台 | **只读**请求日志：时间、通道（`AGENT` / `RYU`）、请求内容、HTTP 状态、耗时。Ping 显示代理实际执行的 argv；路径/清理显示 POST/DELETE 与请求体。**没有任意 shell，也不会向 Mininet CLI 注入命令** |

**PingAll**：对当前主机集合的全部无序主机对（`h1-h2`、`h1-h3`、…）做后台测试。
为了接近终端 `pingall` 的整体观感，代理端**同时跑 4 对**，并在「PingAll 时长」
（默认 10s，1–60s）内**循环跑完整轮**：

- 终端 `pingall` 一次只跑一对，拓扑上会「逐条亮」；并发后多条链路同时亮。
- 4 包 × 0.2s 的一对只有 0.8s，原来的实现全跑完也就几秒，图刚亮就熄；现在会持续
  到时长结束，每对的结果表按最近一轮刷新（不会越堆越长）。
- 表格上方显示 `完成/总对数 · 已跑 N 轮 · 收/发 · 丢包 · 用时`，运行中状态栏还带
  「第 N 轮 · 4 对并发 · 剩 Ns」。按钮运行期间变「停止 PingAll」。
- 启动时会**自动关闭「单向观察」**——否则拓扑只显示上一轮选定的那一条正向路径，
  看起来和单次单向 Ping 没有区别；事件日志会记录这次自动关闭。

包数取「参数」里的包数，上限 20。并发数固定为 4（代理侧上限 6），暂不做界面开关。

**单向观察 / UDP 单向**：

- 「单向观察」是**纯前端显示过滤**。勾选后用 `/paths/compute`（BFS）算出
  `src → dst` 节点链，只保留这条链上正向有向边的高亮，回程流量即使存在也被过滤。
  状态栏提示「单向流量已触发（回程可能被阻断）」，事件日志同步记录，不弹错误框。
- 「UDP 单向」是真正的单向测试：目的主机起临时接收 socket（避免内核回 ICMP
  port-unreachable），源主机持续发送 UDP，不等待回包。点它会自动勾选「单向观察」。
  发送时长由「UDP 时长」（1–60 s，默认 10 s）决定，包数自动按「时长 ÷ 间隔」算出
  （间隔上限按 1 s 计），状态栏显示 `已发/总数 · 载荷 · 已用 / 计划时长`。
- 主机列表变化、拓扑刷新或取消勾选时，会清掉已缓存的正向边集，避免拿旧拓扑过滤。

**清理流表**：入口行与流表视图里都能打开原生 `<dialog>`：

- 默认按 cookie `0xD20D`（53773）删除业务流，保留 LLDP（cookie 0、优先级 65535）和 table-miss
- 「清空全部…」先展开二次确认，必须勾选「我明白后果」后「确认清空全部」才可点，
  才会发 `DELETE /stats/flowentry/clear/{dpid}`

### 清理请求

清理默认对每台交换机发：

```json
POST /stats/flowentry/delete
{"cookie": 53773, "cookie_mask": 4294967295}
```

「清空全部」会删掉 LLDP 和 table-miss，拓扑发现会停，只有次级确认才允许。
清理完成后会清空 `prevBytes` 并在 0.4 秒后主动轮询一轮，下一轮重新建立增量基线。

---

## 三、关键文件

| 文件 | 作用 |
|---|---|
| `mininet-topo-v2.html` | **自动发现版前端**。主工作台 = 拓扑图 + 入口行 + Ping 快捷条 + 右栏；入口在底部展开抽屉（Ping / 路径 / 流表 / 事件 / 只读命令台），支持 `#hash` 深链与 Esc 收起；右栏与抽屉各有可拖动分隔条。每轮从 `/topology` 取交换机/链路/主机，支持任意多交换机拓扑；4×4 网格走固定坐标布局，其它拓扑走力导向并在稳定后冻结；**立体/平面视图切换**（`shape:"custom"` 自绘等距方块/球体，见坑点 11）；**节点可拖动并记住位置**（「重置布局」恢复自动排布）；**空闲链路只画一条无箭头细线**，有流量/在路径上才展开有向弧；**点击节点查看详情**（交换机：DPID、端口/度、接入主机、邻居、流表、实时收发速率；主机：MAC、IP、接入端口、路径角色，并可一键设为 Ping/路径端点）；**路径琥珀色整条高亮 + 加宽浮起**（背景压暗，不使用 shadowBlur）不依赖流表计数；保留有向高亮、虚线动画、链路表、流表筛选、单向显示过滤、`__topo` 调试出口 |
| `mininet-topo.html` | 旧版前端（手工端口映射）。单文件，无构建步骤 |
| `mininet_agent.py` | **Mininet 控制代理**。用 Mininet Python API 启动自定义拓扑，连接远端 Ryu，在 `127.0.0.1:9000` 提供 `/health`、`/hosts`、`/ping`、`/ping/start`、`/ping/{id}`、`/pingall`、`/pingall/{id}`、`/udp/start`、`/udp/{id}`；响应里带 `command` 字段（实际执行的 ping argv），供页面只读命令台展示；同时进入 CLI |
| `serve.py` | 静态文件服务 + 双上游反向代理：`/stats/*`、`/topology`、`/links`、`/hosts`、`/check`、`/v1.0/topology/*`、`/paths/*` → Ryu；`/api/*` → Mininet 控制代理。支持 GET/HEAD/POST/DELETE 与请求体转发。顺带提供 `Cache-Control: no-store`、上游超时/故障的 JSON 错误、线程化 |
| `vis-network.min.js` | vis-network 9.1.9 standalone（673 KB，来自 cdnjs），**本地化引用**，见坑点 2 |

页面、`serve.py`、`vis-network.min.js`、`mininet_agent.py` 放在同一目录——
`serve.py` 以自身所在目录为根，页面相对引用 `vis-network.min.js`。

---

## 四、已知坑点与修复记录

### 1. CORS：浏览器无法直连 Ryu

Ryu 的 WSGI 不返回 `Access-Control-Allow-Origin`。页面若从 `file://` 或别的端口打开、
去 fetch `localhost:8080`，响应会被浏览器丢弃。**表现**：连接失败，控制台有 CORS 报错。

**修法**：一律通过 `serve.py` 打开页面并填 `http://localhost:8000`，与 `/stats` 同源。
（临时绕过：`google-chrome --disable-web-security --user-data-dir=/tmp/x`，仅调试用。）

### 2. vis-network 加载失败 → 整页静默假死

本机网络上 unpkg 极慢（8 秒下不完 28 KB）、jsdelivr TLS 不通；只有 cdnjs 可用。

**最坑的不是慢，是失败方式**：`<script src>` 加载不出来时 `vis` 是 undefined，
而 `new vis.Network(...)` 写在脚本顶层、排在 `start()` 之前，抛 ReferenceError 会
**从那里截断整个脚本**。**表现**：页面显示「等待中」、交换机数 0、代理日志里
连一条 `/stats` 请求都没有。看起来像数据问题，其实是 JS 根本没跑到轮询。

**修法**：
- 库本地化（`vis-network.min.js` 放同目录，相对引用）
- 启动流程包进 `boot()`，加载失败/API 不匹配走 `fatal()` 显示红色横幅，不再静默
- 保留 CDN 兜底列表（cdnjs → unpkg）并带超时

### 3. vis 的导出名（照抄旧示例会踩）

vis-network 9.x 的顶层导出是 **`vis.Network` / `vis.DataSet`**；
`vis.network.Network` 是老的 vis.js 4.x 写法，**在这个包里根本不存在**（`g.network` 无此导出）。
写错会得到 `TypeError: Cannot read properties of undefined`。

另外 **`vis.VERSION` 是 `undefined` 属正常**——bundle 里那句 `g.VERSION="2.0.17-rc"`
属于内嵌子模块，没导出到外层（外层只有 11 个键）。别拿它判断版本，没用。

代码里用 `visCtor(kind)` 做了兼容（新名优先，旧名兜底）。

### 4. `_drawDashedLine` 接管：虚线动画的唯一出路

**vis 没提供让虚线动起来的接口。** 源码里：

```js
_drawDashedLine: function(g,t,...){
  var I = Rh(t.dashes) ? t.dashes : [5,5];   // dashes 只认布尔或数组
  g.setLineDash(I);
  g.lineDashOffset = 0;                       // ← 写死的 0，dashes.offset 没人读
```

所以传 `dashes:{enabled,length,gap,offset}` 对象是无效的（会退化成 `[5,5]` 且不动）。

**修法**：替换 `Edge` 的 `_drawDashedLine`，唯一改动是读自己的相位表。
三个必须知道的细节：

1. **锚点找对**：绘制方法不在 `body.edges[id]`（那是 Edge 包装对象）上，而在
   **`body.edges[id].edgeType`** 的原型链上。实测层级：
   ```
   body.edges[id]                      ← 包装对象: options/from/to/id/edgeType/draw
     └ .edgeType  proto#0 → _line, getViaNode
                  proto#1 → _findBorderPositionBezier, _bezierCurve
                  proto#2 → _drawDashedLine, _getCircleData   ← 打补丁打这一层
   ```
   从包装对象开始 `getPrototypeOf` 会一路走到 `Object.prototype`，然后报
   「原型链上找不到 _drawDashedLine」——**这个报错跟 vis 版本无关**，是找错了对象。
2. **用 `hasOwnProperty` 往上找「拥有者」再打**，并对不同 owner 去重，
   这样曲线边/直线边等不同 edgeType 都能覆盖到。
3. 失败**不要一次性锁死**：留重试（现在最多 15 次轮询），成功时日志打
   `虚线流动已接管（ok:N）`。

**滚动方向**：`DASH_DIR = -1`。vis 的路径是 `moveTo(fromPoint) → quadraticCurveTo(..., toPoint)`，
即 from→to；canvas 的 `lineDashOffset` 增大时虚线朝路径起点退，所以要取负。
若看到滚反了，把它改成 `+1`（就一处）。**这一处是唯一没能机器验证、只能靠肉眼确认的**。

### 5. 色阶与低速段

内部速率单位是 **B/s**（不是 bps）。常量在 `mininet-topo-v2.html` 顶部：

```js
const RATE_MIN = 12500;     // 100 Kbps → 青（主色阶起点）
const RATE_MAX = 1.25e9;    // 10 Gbps  → 玫   （5 个数量级）
const RATE_FLOOR = 100;     // 100 B/s → 深青（低速段起点）
const ACTIVE_WIDTH = 4;     // 活跃边统一宽度
```

显示分三档（只有恰好 0 才算空闲）：

| 速率 | 边 | 计数 |
|---|---|---|
| `= 0` | 空闲灰 `#33373d` + 虚线静止 | 不计入活跃方向 |
| `0 < x < 100 Kbps` | 深青 `#0e7490` → 青 `#22d3ee`（对数插值，越慢越深）+ 虚线滚动 | 计入 |
| `>= 100 Kbps` | 按主色阶（青→紫→玫）着色 + 虚线滚动 | 计入 |

对照表：`100 Kbps→#22d3ee` / `1 Mbps→#57b6f3` / `10 Mbps→#8c99f8` /
`100 Mbps→#b886e3` / `1 Gbps→#d97bb4` / `10 Gbps→#fb7185`。
图例上会印出端点，不用背。

**为什么低速段还要再分色**：只用一个青色时，ping 改载荷（64 B → 1 KB）虽然实际
速率变了 10 倍，图上颜色却完全一样，看起来像没生效。现在低速段从 100 B/s 到
100 Kbps 做深青→青插值，5 Kbps 与 50 Kbps 已经能看出差别；超过 100 Kbps 才交给
主色阶。

踩过的坑：
- **别把「低于阈值」当空闲**：ping 只有 784 bps，若按空闲灰渲染，就跟「完全没流量」
  分不开了。低速率必须仍是青色系（有流量但慢）。
- **宽度不要按速率缩放**：原来的 `1.5 + min(5, log10(速率)*1.3)` 在 **56 Kbps 左右就顶满**，
  之后所有速率都是同一个粗细，等于一个不携带信息的二值通道（iperf 场景下正反两个方向
  宽度完全一样）。现在统一成常量，量级交给颜色和数字。
- **不要加 `edge.shadow` 辉光**：同色辉光在青色上几乎看不见、在玫红上很扎眼，
  会让两种状态看起来不是一套样式。

### 6. 有向高亮：一条链路拆两条边

每条物理链路生成两条有向边，各自独立计时：

| 边 id | 方向 | 来源 |
|---|---|---|
| `s{dpid}:{port}:in` | 主机 → 交换机 | 流表的 `match.in_port` |
| `s{dpid}:{port}:out` | 交换机 → 主机 | 流表的 `actions` 里的 `OUTPUT:N` |

所以 h1→h2 的流（`in_port=1, OUTPUT:2`）只点亮 `s1:1:in` 和 `s1:2:out`，反向两条保持空闲。

**两条弧都用 `curvedCW`**：vis 是在 from→to 坐标系里算弧线的，端点一对调就自动翻到另一侧；
一条 CW 一条 CCW 反而会叠在同一侧（已按 vis 公式逐点复算确认）。

### 7. 「有流量」= `byte_count` 的**增量**

流表的 `byte_count` 是累计值，只要流还在就永远非零。必须记录上一轮的值做差，
增量 > 0 才算这一轮有流量。首轮只建立基线（delta 恒为 0），所以**刚打开页面第一轮
不会有任何高亮**，这是正常的。

顺带一个有用的换算：`784 bps ≈ 98 B/s`，正好是一个默认 ping 包（56 载荷 + 8 ICMP +
20 IP + 14 以太网 = 98 字节）每 2 秒过一个。看到 784 bps 就说明对端在 1 秒一次地 ping。

### 8. 源主机的入向边：拓扑推断，不能看流表

`topo_discovery.py` 下发的业务流**只匹配 `dl_dst`、没有 `in_port`**，所以
「源主机 → 首台交换机」这条入向边永远不会有流表条目直接对应它。
靠 `in_port` 推导只能得到目的侧的 `s:port:out`，以及路径中间交换机的方向。

**单流强制源**：单次/持续 Ping 或 UDP 运行时，前端请求
`/api/flows?src=h1&dst=h2`；后端直接把真实源主机接入链路（如 h1-s1）
点亮，跳过下面的猜测。PingAll 仍走推断。

`inferHostIngress()` 的做法（顺序很重要）：

1. 从目的交换机出发，只在「目的交换机 + 本轮速率 > 0」的交换机上做 BFS 算距离；
   历史路径的 `rate=0` 条目已经过期，不参与距离，避免旧路径把候选带偏。
2. 用本轮流表里真实的 `OUTPUT` 端口搭一张**活跃有向图**，算每台交换机的入度。
   对一条 `h1 → … → h4` 的流，真正的源交换机在这张图里入度是 0。
3. 候选 = 本轮速率 > 0、且只挂一台主机的交换机；优先取**入度 0** 的候选，
   没有（流表缺跳）时**不再退回**「距离最远」：那会把 DFS 路径中间、
   恰好接了一台主机的交换机（如 s13/h3）误判为源，凭空点亮 h3-s13。
   宁可少亮一条源入向边，也不画错；完全没有 OUTPUT 信息时才用旧判据。
4. 源与目的挂同一台交换机是特例：目的交换机只挂这两台主机时直接取另一台，
   否则「距离最远」会把别的交换机误判成源。

不能简单取「叶子交换机 = 源」：流条目有 30s `idle_timeout`，PingAll 连续跑几对
主机后，同一目的 MAC 的流是**多条历史路径的并集**，会同时点亮错误的叶子。
另外邻接表必须用**字符串 dpid** 做键，用 `Number` 键时 `nbrs` 永远为空，
每台带主机的交换机都会被误判成叶子。

### 9. ARP 会把「已停止」的边继续点亮

ARP 回复 42 B/1 包，恰好也匹配 `dl_dst` 流程，ping 停止后还会持续几秒。
每轮用 `delta_bytes / delta_packets` 求平均帧长，**< 50 B 的窗口不计入高亮**
（流表里仍显示真实速率）。阈值依据：ARP 42 B；最小 UDP（8 B 载荷）50 B、
ICMP 98 B、TCP ACK ≥54 B，都不会被误伤。

### 10. 采样节奏：2s 空闲 / 0.25s 任务中 / 停止后 2s 收尾

- 空闲 `POLL_MS = 2000`；Ping/PingAll/UDP 任务运行期间 `POLL_FAST_MS = 250`。
  一轮轮询本身约 0.2–0.5s（16 台交换机、并发 4），实际采样周期约 0.5–0.7s。
  2s 采样会让 PingAll 的一对主机（4 包 × 0.2s）整对都采不到，看起来像「有延迟」。
- 任务结束/停止后 `settleFast()` 再保持 2s 快轮询：最后一轮窗口里往往还夹着
  停止前几百毫秒的真实流量，立刻回 2s 会让高亮多挂近两秒。
- `poll()` 返回 `false` 只在「上一轮还在途、本轮被跳过」时；`schedulePoll` 收到
  `false` 用 120ms 重试，否则用 `pollPeriod()`。否则 `kickPoll` 会被在途轮询吞掉。
- 单轮流表请求**并发上限 4**（`fetchFlows`）。16 个并发请求打 `http.server` 时，
  默认监听队列只有 5，多出的连接被内核丢掉，浏览器要等 1 秒重传；实测一轮从
  ~60ms 变成 ~1030ms，这正是「流量慢一拍」的另一个来源。`serve.py` 同时把
  `ProxyHTTPServer.request_queue_size` 提到 128 作为双保险。
- 顶栏 `tick` 会显示「每 x 秒轮询（任务中） · 本轮 y ms」，可直接判断节奏与耗时。

### 11. vis-network：group 的 `shape` 会覆盖节点自己的 `shape`

自定义绘制（`shape:"custom"` + `ctxRenderer`）写在**节点**上不生效：

```js
// 不生效：group 里的 shape 把节点值顶掉
nodes.add({ id:"s13", group:"switch", shape:"custom", ctxRenderer: nodeRenderer, ... });
// 实测 network.body.nodes["s13"].options.shape === "box"，渲染出来还是默认矩形，
// 标签也还是 vis 默认的内部居中；页面自己画的球体/方块完全没被调用。
```

vis-network 合并选项的顺序是 **group 覆盖 node**，而 `groups.switch.shape = "box"`
（旧版样式）会赢。修法：把 `shape:"custom"` 和 `ctxRenderer` 写进
`groups.host` / `groups.switch`；节点上的同名字段保留作兜底即可。

判断是否真的接管：`network.body.nodes[id].options.shape` 应为 `"custom"`。
另外自定义节点的标签由返回的 `drawExternalLabel` 画，默认位置在节点下方
（`pad` 分别按主机/交换机取），所以**标签不会再出现在形状内部**——这是正常现象。

### 12. 其他

- 请求超时 1.5s，`inFlight` 锁避免请求堆积
- `dl_src`/`dl_dst` 来自 Ryu 的 `match_to_str`（它把 `eth_src/eth_dst` 映射成 `dl_src/dl_dst`）。
  但 `simple_switch_13` 是 L2 学习交换机，下发的流**只匹配 `in_port`**，
  所以这两列在默认拓扑下会显示 `—`，属正常
- 间歇性流量（ping 间隔 > 轮询间隔）会让边在两轮之间青↔灰闪一下。目前没做迟滞

### 13. DataSet 逐条 update = 逐条整图重绘（页面卡顿的真凶）

vis 9 的调用链：`DataSet.update(单条)` → Body emit `_dataUpdated`/`_dataChanged`
→ Network 的监听里 `startSimulation()`。physics 关闭时 `startSimulation` 走的是
`this.body.emitter.emit("_redraw")`，而 `_redraw` 的监听**直接同步调用 `_draw()`**，
不经过 `_requestRedraw` 的节流。也就是说：

> 每调用一次 `edges.update({id,...})` / `nodes.update({id,...})`，就是一次完整重绘。

旧的 `poll()` 每轮先 `resetEdgeStyles()`（50 条边 + 20 个节点逐条 update），
再 `paintGraph()` 又逐条更新一遍，一轮就是 70–140 次整图重绘；空闲 2s 一轮、
任务中 250ms 一轮，页面自然越来越卡。实测（无头 Firefox 1400×900 软件渲染）
修复前空闲 3s 内 **280 次 draw（平均 7.4ms/次）**，修复后 **0 次**。

**修法**：样式先在 Map 里算完整，再和上一轮签名比对，最后一次性
`edges.update([...批量])` / `nodes.update([...批量])`。DataSet 对数组只 emit
一次事件，所以一轮最多 1–2 次重绘；稳态（颜色/宽度/标签都没变）连一次都没有。
拓扑重建（`syncTopology`）时要清空签名缓存，否则重新 add 的元素会被误判为
「样式没变」。

**不要用 `shadowBlur` 装饰边或节点**：canvas 对每一次 fill/stroke 单独做
高斯模糊，虚线每个小段各算一次；虚线动画又是 30fps 整图重绘。实测：

- 5 条虚线路径边开 `shadowBlur:14`：单帧 10.6ms，关掉 2.7ms；
- 路径节点 `ctx.shadowBlur=7` 叠上去后，BFS 路径 ping 单帧从 4.2ms 涨到
  16.4ms、FPS 从 60 掉到 42；
- 即使画面静止，12 条带柔光的路径边也让一次整图重绘从 3.5ms 涨到 12.3ms——
  拖动节点、缩放、抽屉拉伸时都会按鼠标/帧率重绘，所以「静止时才发光」也不够。

现在路径完全不使用 shadowBlur，靠**琥珀色 + 加宽（3.6/4.8）+ 背景压暗 +
路径节点描边/顶面提亮**表达「浮起」。

### 14. 其他性能约束（改动画/新增样式前先看）

- 虚线动画（`dashLoop`）只在 `activeEdges.size > 0` 时重绘，频率 30fps
  （`FRAME_MS = 33`）；它对整张画布重绘，所以**任何逐帧成本都会被放大 30 倍**。
- 自定义节点（`ctxRenderer`）每帧都会重跑。画静态形状可以，别在里面建大对象、
  做模糊或读 DOM。
- 拓扑轮询本身在无头环境一轮几百毫秒，真机会低很多；顶栏「本轮 N ms」可直接
  判断是轮询慢还是渲染慢（渲染慢时 FPS 掉、draw 次数高）。

---

## 五、常用命令速查

```bash
# 启动三个组件（v2：拓扑发现 + 路径接口 + 控制台）
# 终端 1：ofctl_rest 提供 /stats/*，不加它就没有流表 / 流量高亮 / 清理流表
/opt/ryu-venv/bin/ryu-manager --observe-links \
    ryu.app.ofctl_rest /home/lab/project2/ryu_app/topo_discovery.py
sudo python3 /home/lab/sdn-viz/mininet_agent.py \
    --custom /home/lab/project2/topo_20nodes.py --topo grid20               # 终端 2
python3 /home/lab/sdn-viz/serve.py                                         # 终端 3

# 页面：改完 HTML 后必须强刷，否则拿的是缓存（旧版页面曾引用失效的 CDN）
#   Ctrl+Shift+R

# 造流量
mininet> h2 iperf -s &            # 先起服务端
mininet> h1 iperf -c h2 -t 30     # 单向：看 h1→s1 和 s1→h2 两个方向亮

mininet> h1 ping -f h2            # flood ping（方向单一且量大）
mininet> h1 ping h2               # 普通 ping：四个方向都是青（双向等量、速率相同）

# 排查
curl -s http://localhost:8080/stats/switches          # Ryu 直连
curl -s http://localhost:8000/stats/switches          # 经代理（页面实际走的路径）
curl -s http://localhost:9000/health                  # Mininet 控制代理
curl -s http://localhost:8000/api/health              # 经 serve.py 的同一路径
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8000/mininet-topo-v2.html
ss -ltnp | grep -E ':(8000|8080|9000)'                # 端口占用

# 控制代理由 serve.py 转发；直接调也行
curl -s -X POST http://localhost:8000/api/ping \
    -H 'Content-Type: application/json' \
    -d '{"src":"h1","dst":"h4","count":4}'
JOB=$(curl -s -X POST http://localhost:8000/api/ping/start \
    -H 'Content-Type: application/json' -d '{"src":"h1","dst":"h4"}' \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["job_id"])')
curl -s http://localhost:8000/api/ping/$JOB
curl -s -X DELETE http://localhost:8000/api/ping/$JOB

# PingAll：4 对并发，持续 10 秒（期间循环跑完所有主机对）
JOB=$(curl -s -X POST http://localhost:8000/api/pingall \
    -H 'Content-Type: application/json' \
    -d '{"count":4,"interval":0.2,"duration":10,"parallel":4}' \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["job_id"])')
curl -s http://localhost:8000/api/pingall/$JOB
curl -s -X DELETE http://localhost:8000/api/pingall/$JOB

# 清理业务流（保留 LLDP / table-miss）
curl -s -X POST http://localhost:8000/stats/flowentry/delete \
    -H 'Content-Type: application/json' \
    -d '{"cookie":53773,"cookie_mask":4294967295}'
# 清空某台交换机的全部流表（危险；页面里要次级确认）
curl -s -X DELETE http://localhost:8000/stats/flowentry/clear/1

# 换端口 / 换上游
python3 /home/lab/sdn-viz/serve.py 8001
python3 /home/lab/sdn-viz/serve.py 8000 http://localhost:8080
MININET_AGENT=http://127.0.0.1:9001 python3 /home/lab/sdn-viz/serve.py
```

---

## 六、后续阶段待办

### 已完成：拓扑从「写死」升级为「Ryu 自动发现」（Project 2 任务 2）

`mininet-topo-v2.html` 已实现：

1. 每轮读取 `/topology`（失败时依次回退 `/v1.0/topology/*`、`/stats/switches`），
   自动得到 交换机↔交换机、交换机↔主机 的连接关系
2. 主机优先级：`/topology.hosts` > 输入框覆盖 > 四角占位
   （`h1→s1:3, h2→s4:3, h3→s13:3, h4→s16:3`）；
   **只要 `/topology` 有 hosts，输入框完全忽略**
3. 多交换机支持：4×4 网格识别为确定性坐标布局；其它拓扑力导向 +
   `stabilizationIterationsDone` 后冻结与 fit；跨交换机有向高亮按端口端点映射
4. 设置对话框（⚙）里的「主机覆盖」已降级为仅调试用

### 已完成：通用控制台（Ping / 路径 UI / 清理）

1. **Ping**：独立的 `mininet_agent.py`（方案 B）。只有启动 Mininet 的进程知道
   主机 PID，代理直接用 `node.popen()` 在主机命名空间里跑 ping，避免外部猜 PID、
   杀错进程；主机名白名单校验，argv 传参，不经过 shell。
2. **清理**：默认按业务流 cookie `0xD20D` 批量删除，保留 LLDP 与 table-miss；
   「清空全部」藏在次级确认后面，且需要勾选「我明白后果」。
3. **路径 UI + 控制器接口**：源/目的、BFS/DFS 模式、计算/应用按钮都已就位；
   `topo_discovery.py` 已实现 `/paths/compute` 与 `/paths/apply`。

### 已完成：主工作台内嵌抽屉 + 可调分栏 + 只读命令台

把原先的全屏工作台改为**主工作台内分出一块区域**：

- 入口行保留，点击后在底部展开抽屉；抽屉与拓扑图同时可见，不再遮挡整个页面
- 抽屉标签：Ping / 路径 / 流表 / 事件 / 命令台；Esc / 收起关闭，
  `#ping`/`#paths`/`#flows`/`#events`/`#cmd` 可深链
- 右栏「链路速率」与「事件」之间、抽屉顶部各有一条分隔条：可拖动、可键盘微调，
  高度写入 localStorage（`sdnviz.ratesH` / `sdnviz.detailH`）；布局变化后调用
  `network.setSize("100%","100%")` 和 `redraw()`，避免 vis 画布留白
- 流表新增 LLDP 显示开关、DPID 过滤、只看有流量；「清理流表」移到流表表格旁
- 路径结果做成指标格（访问节点 / 枚举路径 / 耗时 / 下发流数）
- ≤860px 时改为纵向堆叠，抽屉排在拓扑图前面，避免被挤出屏幕
- 只读命令台记录页面发出的 POST/DELETE 请求、HTTP 状态与耗时；Ping 显示
  agent 返回的实际 argv（`command` 字段）。通道按路径区分（`/api/*` = AGENT，
  其余 = RYU），**不能按 base 判断**，因为默认两者同源（都是 `serve.py`）

命令台只记录页面自己发出的请求，不读取 Ryu / agent 的进程输出；它也没有执行任意
命令或向 Mininet CLI 注入的入口。

### 已完成：PingAll / 单向观察 / UDP 单向 / 流量参数

- **PingAll**：`/api/pingall` 后台任务，默认 **4 对主机并发**，并在「PingAll 时长」
  （默认 10s）内循环跑完整轮；页面逐秒轮询 `/api/pingall/{id}`，显示轮次、收发合计
  与逐对明细（每对只保留最近一轮结果），可随时停止。并发与循环是为了接近终端
  `pingall` 的观感——见下面的「PingAll 观感」。
- **单向观察**：纯前端过滤。用 `/paths/compute` 的 BFS 路径生成允许的正向有向边，
  其余方向（含回程）从本轮高亮里剔除；状态栏与事件日志都带「单向流量已触发
  （回程可能被阻断）」，不弹错误框。拓扑或主机变化时缓存自动失效。
- **UDP 单向**：`/api/udp/start` 在目的主机起临时接收 socket、源主机只发不收；
  点按钮会自动打开「单向观察」，用真实的单向流量验证过滤效果。
- **流量参数**：载荷 8–65000 B（输入框可选 B / KB，KB 下 0.008–63.477，发送前
  换算成字节）、包数 1–100、间隔 0.2–10 s，单次/持续/PingAll/UDP 共用；
  UDP 另有「时长」1–60 s（默认 10），包数由 `时长 ÷ interval` 自动算。
  单次 ping 的预计耗时超过 55 s 时先提示，`serve.py` 对 agent 的超时相应放宽到
  60 s（持续/批量任务立即返回 `job_id`，不受影响）。
- **参数即时生效**：载荷 / 间隔 / UDP 时长改动后（`change` 事件，350 ms 去抖），
  正在跑的持续 Ping 或 UDP 会先停再按新参数重启，事件日志记「参数已更新」。
  **包数、PingAll 运行中的改动（含 PingAll 时长）不会重启任务**，留到下一次启动生效。
  这样「改载荷 → 链路速率 → 颜色」在运行中也能立即看到，不必手动停止再开始。
- 低速段颜色：`rateColor` 在 100 B/s–100 Kbps 之间做深青→青的插值，
  所以 ping 这类几百 B/s 的流量也能随载荷（56 B vs 2015 B）呈现不同深浅，
  不会再统一钳成同一个青色。

### 已完成：流量显示的实时性修复（2026-10）

针对「PingAll 流量明显延迟 / 部分链路不显示 / 停止后高亮不退」：

- 任务运行期间轮询改为 0.25s（空闲仍 2s），停止后保留 2s 快轮询收尾
- 流表请求并发上限 4；`serve.py` 监听队列 `request_queue_size` 5 → 128
- 流表 delta 同时记录 `{bytes, packets}`，平均帧长 < 50 B 判为 ARP，不点亮边
- 主机入向边改为按「目的侧 BFS 距离 + 只在有该 MAC 流的交换机上搜」推断，
  修掉 PingAll 后误亮的 `d:h2>s4:3`（历史路径并集导致）
- `kickPoll` 不再被在途轮询吞掉（`poll()` 用返回值区分「跳过」与「跑完」）
- 顶栏 tick 增加「本轮 N ms」，便于区分节奏问题与上游慢

### 已完成：PingAll 观感（并发 + 时长 + 轮次，2026-10）

问题：页面里的 PingAll「持续时间太短，链路逐条亮」，不如终端里直接 `pingall`。

原因有两个，缺一不可：

1. 旧实现**一次只跑一对**，一对 4 包 × 0.2s 只有 0.8s，6 对全部跑完约 3–5s；
2. 采样只认「本轮 `byte_count` 增量」，一对结束后它的流就不再有增量，
   所以前一对着色、后一对接上，看起来就是逐条扫过去。

改法：

- `PingAllJob` 改为 `parallel` 个 worker 线程共享一个循环下标，默认 **4 对并发**；
  `parallel` 上限 6（HTTP 侧校验 1–6）。
- `POST /api/pingall` 新增 `duration`（1–60s，默认 10）。到点后不再派发新对，
  已在跑的 ping 让它收尾；时长内会反复跑完所有主机对。
- 快照新增 `duration` / `parallel` / `rounds` / `runs` / `active`；
  `results` 按主机对去重，只保留**最近一轮**，表格不会越跑越长。
- 前端「参数 ▾」新增「PingAll 时长」；摘要显示 `x/y 对 · 已跑 N 轮 · 收/发`，
  运行中状态栏显示「第 N 轮 · 4 对并发 · 剩 Ns」。
- 单测（不需要 Mininet）：假主机 + `sleep` 代替 ping，验证并发数、时长上界、
  循环轮次与 `stop()` 的响应速度。

注意：**并发会同时产生 4 条互不相同的 ping 流**，比终端 pingall 更「满」，
但每对仍然只有 4 个包，流量很小，不会把实验链路打满。

### 已完成：载荷单位 / 路径耗时显示 / 开始时打开流表（2026-10）

- **载荷单位选择**：「参数 ▾」里的载荷输入框旁加了 `B / KB` 下拉框
  （`#ping-size-unit`，1 KB = 1024 B）。页面内部始终换算成字节再发给代理，
  所以 `ping -s` 和接口语义不变；切换单位时会把当前数字换算过去
  （2048 B → 2 KB），并触发和普通改载荷一样的「运行中任务重启」逻辑。
  KB 下范围 0.008–63.477（即 8–65000 B）。
- **「改载荷后跳到 63.477」的根因与修法**：63.477 是 KB 模式的上限
  （65000 B ÷ 1024）。旧实现把所有越界值静默钳到上限，于是「单位停在 KB、
  习惯性地输入 2000（想填 2000 B）」会被改成 63.477，再切回 B 就变成 65000。
  现在：
  - KB 模式下输入 ≥ 1000 的数字视为字节量级，**自动切回 B 并按该数字计算**
    （2000 → 2000 B），不再静默跳成 63.477；
  - 63.477–999 之间仍按 KB 超限夹到上限，但输入框旁 `#size-bytes` 会实时显示
    `= 65000 B · 超上限` 并转警告色；
  - 输入框旁常驻 `= N B`，任何单位下都能直接看到实际发送的字节数；
  - 页面加载时用当前 `<select>` 值重设 min/max/step 与 `data-prev`，
    避免浏览器恢复 KB 选择后仍按 B 换算。
- **路径耗时显示为 0**：后端 `elapsed_ms` 来自 `time.perf_counter()`，
  16 台交换机的 BFS 实测只有 **0.0x–0.3 ms**，原来前端用 `Math.round()`
  四舍五入成整数，于是永远显示 `0 ms`。现在 `fmtMs()`：
  `<0.01` 显示 `<0.01 ms`，`<10` 保留两位小数，其余取整。DFS 穷举通常更大，
  仍按整数显示。**后端没有计时问题，纯粹是显示精度。**
- **开始时打开流表**：单次 Ping / 持续 Ping / PingAll / UDP 启动时不再
  `openDetail("ping")`，改为打开「流表」视图；Ping 明细仍在抽屉的 Ping 标签里，
  PingAll 结果表也照常更新。
- 验证：无头 Firefox 探针 7 项全过（默认 56 B、2048 B→2 KB、
  `-s 2048` 到达代理、BFS 显示 `0.34 ms`、DFS 显示 `3.70 ms`、
  单次/持续 ping 都打开流表视图）；单位回归探针另测 9 项（KB 2000 自动切 B、
  KB 100 夹到上限并告警、`-s 2000` 到达代理、刷新后边界与 `data-prev` 一致）。

### 已完成：立体拓扑 / 节点详情 / 最长路径高亮修复（2026-10）

**1. 立体视图（`#view-3d`，默认开）**

- 交换机画成等距方块（顶面、左右侧面、地面阴影），主机画成带高光的球体；
  关闭后回到平面矩形/椭圆。只改绘制，不改布局坐标，网格/力导向都适用。
- 切换状态存 `localStorage.sdnviz.view3d`；按钮文案在「立体 / 平面」间切换。
- 坑点：`shape:"custom"` 必须写在 `groups` 里，节点上的值会被 group 覆盖，
  见坑点 11。**这是本次差点让整个立体视图静默不生效的原因。**

**2. 节点详情面板（右侧 `#node-info`）**

- 单击任意节点打开；点空白处、右上角 ×、`Esc` 关闭。节点每轮轮询刷新，
  面板打开时也会同步刷新（`renderNodeInfo(true)`）。
- 交换机：DPID、端口/度、接入主机、相邻交换机、在路径中的角色、流表项数、
  实时发出/收到速率、活跃方向数；下方列出本机流量最大的前几条业务流；
  按钮「在流表中只看这台交换机」会同时切到流表视图并设置 DPID 过滤。
- 主机：MAC、IP（经 `/api/hosts` 取，带缓存）、接入交换机:端口、路径角色、
  实时收发速率、发现状态；按钮可直接设为 Ping 源/目的或路径源/目的，
  也可跳到其接入交换机。
- 面板是浮层，不改变画布大小；≤860px 时改为贴底横条。

**3. 最长路径 ping 时高亮不全：根因与修法**

实测（h1→h4 DFS，13 节点）发现三个独立原因，缺一不可：

- **回程走的是 BFS**：`/paths/apply` 默认只装正向流，ping 的 reply 由
  `packet_in_handler` 按最短路径转发。图上只有正向长路径亮，回程另一条短路径亮，
  看起来就是「只亮了一半」。现在路径面板默认勾选「同时下发反向路径」
  （`bidirectional:true`），apply 会为反方向装流，回程沿同一路径返回。
- **路径流 30s 闲置过期**：控制器装流用 `idle_timeout=30`。算完路径先看一会儿图
  再点 Ping，流已过期，流量又退回 BFS。新增 `ensurePathFresh()`：开始单次/持续
  Ping 或 UDP 前，若当前路径已应用超过 20s，自动按原 `src/dst/mode` 补发一次
  双向流，事件日志记「路径流闲置超过 20s，开始在测试前自动重新下发（含反向）」。
- **源主机入向边推断失败**：见坑点 8。长路径下旧的「距离最远」会选错交换机。
  现在按活跃有向图的入度选源，入度 0 优先。

另外两点让高频短测试也看得全：

- **拓扑高亮整条路径**（`#path-highlight`，默认开）：用 `/paths/compute` 的节点链
  生成 12 条有向边，整条涂琥珀色，**不依赖流表 delta**；路径外节点/边压暗，
  有流量的路径边仍按速率着色并显示数字。这样即使流表还没建立、或单次 ping
  被采样错过，路径本身也不会「缺一段」。
- **单次 Ping 结束后补一轮快轮询**：`finally` 里调 `settleFast()`，把最后一段
  流量收进高亮。**不要在启动前 kickPoll**——0.8s 的 ping 很容易和基线轮询交错，
  后半段交换机的计数器已经含了本批包，下一轮就看不到增量，反而只亮路径中段。
  即便如此，单次 ping 的速率着色仍可能只覆盖一段；整条路径由琥珀色 overlay
  保证，流表增量只回答「哪些段此刻有流量」。

验证（无头 Firefox + 真实 Ryu/Mininet，DFS h1→h4）：

- 计算得到 `h1→s13→s6→s14→s9→s8→s7→s5→s10→s2→s1→s4→h4`（12 条有向边）；
- apply 返回 22 条流（反向 11 条）；
- 持续 ping 运行中连续采样：正向 12/12、反向 12/12、源/目的入向边 2/2 全部出现，
  路径外活跃边 **0**；停止后 2s 内 `activeEdges` 归零；
- 面板同步显示 h1 `4.5 Kbps`、s13 `8.4 Kbps` 与两条业务流。

### 已完成：边太多看不清 → 可拖拽布局 + 连线精简 + 路径浮起（2026-10）

针对「21 条链路画成 50 条有向弧，箭头一片，拓扑关系看不清」：

**1. 节点可拖动 + 位置持久化**

- `interaction.dragNodes = true`；拖完在 `dragEnd` 里固定该节点并写入
  `localStorage.sdnviz.positions`（`{id:{x,y}}`）。
- 拓扑刷新/页面重载时，`syncTopology` 优先用保存的坐标（`fixed:true`）；
  没有保存的节点仍走网格/力导向。
- 左上角新增「重置布局」：清空 `sdnviz.positions`，网格拓扑回到固定坐标，
  其它拓扑 `fixed:false` 后重新 `stabilize()` 并 fit。
- 被拖过的节点都会 `fixed:true`，避免残余力导向把刚摆好的位置拉走。

**2. 空闲链路只画一条线**

- 每条物理链路仍保留两条有向弧（高亮/方向判断不变），但**空闲时只显示一条**
  细灰线、**关闭箭头**，另一条 `hidden:true`；有流量或属于当前路径的方向才打开。
- 结果：空闲时 50 条弧 → 25 条线（`hidden: 25`），跑流量/看路径时自动展开成
  有向弧；流量停止后再收回。vis 9.1.9 支持 per-edge `hidden`，实测有效。
- 路径外的空闲边在路径模式下改成 `#24282e`、宽 1，作为背景网保留（不是全隐藏），
  这样既突出路径，又还能看出拓扑关系。

**3. 路径“浮起来”**

- 路径弧加琥珀色柔光**曾**用 `PATH_SHADOW`（`shadowBlur:14`）。
  **2026-10 性能修复后已彻底移除**：canvas 对每条边/每个节点单独做高斯模糊，
  静止路径 12 段就让一次重绘从 3.5ms 涨到 12.3ms，拖动时非常明显
  （见坑点 13）。「浮起」改由琥珀色 + 加宽 + 背景压暗表达。
- 路径弧加宽：无流量的路径段 3.6，有流量的路径段 4.8（普通活跃边 4）。
- 路径外方向在成对链路里被隐藏，所以选定路径看起来是一条单弧“抬”在网面上。
- 节点侧的琥珀描边、非路径节点压暗沿用原来的实现；节点不使用
  `ctx.shadowBlur`（同样计入逐帧成本）。

验证：

- 空闲：50 条边中 25 条 `hidden`，箭头全部关闭；截图确认是干净的单线网。
- 拖动 s13 (+90,+50) 后 `localStorage` 立即记录坐标；刷新页面位置保持不变
  （delta 0/0）；「重置布局」清空存储并重新稳定。
- 持续 ping 时正向/反向 12/12、入向边 2/2 全部打开，`hidden` 规则不影响高亮；
  点击节点打开详情、`Esc` 关闭均正常。

### 已完成：页面明显变卡 → 批量样式更新 + 移除 shadowBlur（2026-10）

现象：最新一轮（立体节点 + 路径浮起 + 连线精简）之后，页面比之前卡很多，
空闲时也能感觉到掉帧。

根因（实测，均来自无头 Firefox 1400×900 软件渲染）：

1. **逐条 DataSet update 触发逐条整图重绘**（详见坑点 13）。旧 `poll()` 每轮
   `resetEdgeStyles()` + `paintGraph()` 逐条更新 50 条边和 20 个节点，一轮
   70–140 次整图重绘；空闲 3s 内 280 次 draw（平均 7.4ms/次）。
2. **`shadowBlur` 叠在会动的虚线上**。虚线动画 30fps 整图重绘；5 条虚线路径边
   开 `shadowBlur:14` 单帧 10.6ms，关掉 2.7ms；路径节点 `ctx.shadowBlur=7`
   再叠上去，BFS 路径 ping 单帧 16.4ms、FPS 42。
3. 两者叠加：任务中（250ms 轮询）既重绘风暴又逐帧模糊。

修法：

- `paintGraph` 改为「先算完整样式 → 签名比对 → 批量 update」；稳态一轮 0 次
  更新。`nodes.update` / `edges.update` 都只传一次数组。
- 删除 `resetEdgeStyles()`（逐条 update 的源头）；paintGraph 本来就为所有
  边/节点算出完整样式。
- **彻底移除 canvas `shadowBlur`**（路径边柔光 + 路径节点发光）。它不是只在
  动画时贵：静止路径 12 段就会让一次重绘从 3.5ms 涨到 12.3ms，拖动/缩放时
  一样卡。路径感改由琥珀色、加宽、背景压暗、节点描边/顶面提亮表达。

验证：

| 场景 | 修复前 | 修复后 |
|---|---|---|
| 空闲 3s 重绘次数 | 280 次（7.4ms/次） | **0 次** |
| 空闲 3s 平均 FPS | ~46 | 58–60 |
| BFS 路径 + 持续 ping | 16.4ms/帧、FPS 42.6 | **4–6ms/帧、FPS 58–60** |
| 无路径高亮 + 持续 ping | — | 4–5ms/帧、FPS 58–60 |
| DFS 12 段路径 + 持续 ping | — | 8.6ms/帧、FPS 46（软件渲染；真机更快） |
| 静止路径（12 段）单次重绘 | 12.3ms | **3.5ms** |
| 停止 ping 3.5s 后 | — | 0 次重绘，`activeEdges` 归零 |

功能回归：路径计算/应用（8 条流，含反向 4 条）、高亮开关、Ping 高亮与数字、
停止后回落、25 条可见空闲线 + 25 条 hidden、箭头只在有方向意义时出现，均正常。

### 未解决（先搁置）：改载荷后颜色变化不明显

用户反馈：修改载荷后看不到颜色变化（2026-10，暂时不处理）。

已核实的事实：

- 页面确实读到了新参数并重启任务（命令台能看到 `-s` 变化）；
- 真机 UDP 对照：56 B → 约 712 B/s，2000 B → 约 15065 B/s，**速率差 21 倍**；
- mock 端到端用例也断言了「56 B 与 2500 B 的边颜色不同」。

推测是**低速段的颜色对比不够**：ping 的速率只在几百 B/s–几 KB/s，落在这条
深青→青插值带上，屏幕上很难分辨；而边宽是恒定的（见坑点 5），更容易让人觉得
「没变化」。后续如果要修，优先考虑：加大低速段对比 / 在边上直接标速率数字 /
提供「按速率调宽」的可选开关，而不是继续加高色阶上限。

真实接口（Ryu 侧任务 3）：

```
POST /paths/compute   {"src":"h1","dst":"h4","mode":"bfs"|"dfs"}
  → 200 {"ok":true, "path":["h1","s1","s5","s16","h4"], "sw_path":[1,5,16],
         "hops":5, "switch_hops":2,
         "visited_nodes_count":…, "paths_enumerated":…|null,
         "elapsed_ms":…, "search_space":{...}, "bfs_reference":{...}}
POST /paths/apply     {"src":"h1","dst":"h4","mode":"bfs"|"dfs",
                       "bidirectional": false}
  → 200 {"ok":true, "path":[...], "installed":[{...}], "flows_installed":N, ...}
```

注意：

- **apply 会自己重新计算路径**，前端传来的 `path` 字段会被忽略；真正决定路径的是
  `src/dst/mode`。apply 还支持 `bidirectional:true`（页面上暂时没放这个开关）。
- `installed` 是「装流明细列表」，不是条数；条数用 `flows_installed`
  或 `installed.length`。
- DFS 已按「真正的**最长简单路径**」实现：DFS + 回溯、穷举所有简单路径、取节点最多的一条，
  **没有剪枝**。响应里的 `visited_nodes_count` / `paths_enumerated` / `elapsed_ms`
  就是任务 4 要的组合爆炸指标；200 节点场景（任务 5）预计需要另加时间预算或上限。

### 待做

- 前端可增加 `bidirectional` 开关，对接 apply 已有的反向路径能力。
- 应用路径后可考虑在拓扑图上叠加整条路径的高亮。
- 命令台目前是「页面请求日志」，若要看 Ryu / agent 的 stdout，需要另做日志采集。
- 不带 `ofctl_rest` 时，流表区与「清理流表」不可用（见第二节启动说明）。

### 其他

- 间歇性流量的青↔灰闪烁：加一轮迟滞
- 力导向布局对大型任意拓扑的收敛时间与重叠情况还可再调
- 页面目前靠 `serve.py` 提供；若要独立分发，考虑把 vis 库内联或用 `<script>` 校验兜底

---

## 七、附：如何验证改动（可复用，重要）

改前端时**不要只靠 grep 和语法检查**——本项目已经因此漏过一次运行时错误
（`RATE_MAX is not defined`：`node --check` 只查语法，grep 只查字符串在不在，
两者都放过了它，结果是页面直接白屏）。

**可用的真验证手段**：这份 bundle 的 UMD 在 node 下会走 `exports` 分支，
所以 **`require()` 能加载它**，于是可以在 node 里用真实的 vis 跑页面的真实代码：

```bash
node -e 'const v=require("/home/lab/sdn-viz/vis-network.min.js");
         console.log(Object.keys(v))'   # 11 个导出键
```

再配一套最小 DOM/canvas 桩就能真的 `new vis.Network(...)`、真的调 `edge.draw(ctx)`
验证绘制行为。踩过的三个桩坑：

- 需要 `global.Element` / `HTMLElement`（vis 会做 `instanceof` 检查）
- 容器要有 `hasChildNodes()`（否则 `this.body.container.hasChildNodes is not a function`）
- `requestAnimationFrame` 要换成**永不回调**的空实现，否则 vis 的帧循环会把进程挂死

另外两个调试出口：

- 页面里有 `window.__topo`：`__topo.diag()` 会打印 vis 版本、`body.edges` 数量、
  `dashReason`/`dashHookOk`、`edgeType` 原型链上的绘制方法、各方向实时速率、色阶端点。
  这些变量都在模块作用域，不暴露的话 Console 够不着
- `__topo.network` 是 vis 的 Network 实例；注意
  `__topo.edges.get(id)`（页面 DataSet，存 color/dashes/width）
  和 `__topo.network.body.edges[id]`（vis 的 Edge 包装对象，存 options/edgeType）
  是**两个不同的东西**，读错属性会得到 undefined
