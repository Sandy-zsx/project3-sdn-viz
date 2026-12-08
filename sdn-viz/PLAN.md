# SDN 可视化平台 UI 重构 + Project 3 扩展 —— 实施方案

> 状态：**M0–M4 已实现**（2026-11-08）：Flask `app.py`、`static/` 新版页面、
> 手动拓扑编辑器、agent v1.4 在线重建、DeepSeek 生成草稿均已落地；
> 启动方式与接口见 `CLAUDE.md` 第〇节。真实 Mininet 破坏性验证（重建/回滚）
> 仍需 root 手工执行。
> **2026-11-09 进行中（第二次重排）**：按用户更新后的
> `UI_UPGRADE_PROMPT.md`，页面主轴改为 **Project 3 流量工程**：随机流量压测、
> 算法切换（SPF/MST/Custom）、利用率四段配色（含 >100% 超卖）与实时折线图；
> **2026-11-20 P3 整合重排**：P3 控制器 + agent 内嵌流量引擎，见 §14/§15；
> **删除 Ping 演示与模式切换**，控制台全部进左侧栏。拖拽交互原定重新启用
> 物理引擎（静止 2 秒自动关闭），2026-11-10 用户实测否决——弹簧会把邻居
> 吸成一团，改为**不用物理的有界跟随**（见 §15.2 / T5）。细节任务见
> `TEMP_PLAN.md`，长期任务表见 §14，
> 设计见 §15。
> 与本文原计划的差异：**不做 Mock 回退**，Ryu/P3 离线时明确报错；
> DeepSeek 无 key 时也不做本地规则兜底。**保留全部动态视觉**，不以删动画
> 换性能；卡顿改由宿主机浏览器访问解决。
> 依据：`UI_UPGRADE_PROMPT.md`、`/home/lab/project3/PLAN.md`、`/home/lab/project3/CLAUDE.md`、本仓库 `CLAUDE.md`
> 第一步产物：`ui-demo.html`（静态视觉 Demo，已验证）

---

## 0. 一句话方案

保留 Project 2 已经跑通的 Ryu 拓扑发现、流表、Ping/UDP 与 agent 重建能力；
新增一层 **Flask 应用（`app.py`）** 作为浏览器唯一入口，聚合 Project 3 的
`流量生成 / 算法切换（SPF/MST/Custom）/ 利用率指标` 接口；
前端按 `ui-demo.html` 的视觉语言做 `index.html / algo-demo.html / algo-anim.html`，
所有控制台进入**左侧毛玻璃边栏**，页面主轴是流量工程监控大屏。
删除 Ping 演示与模式切换，只保留简单 ping 做连通性检查。

---

## 1. 目标与范围

### 1.1 必须交付

| # | 交付物 | 验收口径 |
|---|---|---|
| 1 | `ui-demo.html` 视觉基线 | 已完成：流体渐变、毛玻璃、透明画布、双主题、深色模式、响应式 |
| 2 | `app.py`（Flask） | 浏览器只访问它；标准 REST；Ryu/P3/agent 离线时返回明确错误，不伪造数据 |
| 3 | `index.html` | 左侧栏控制台：流量压测、算法切换、利用率配色/折线图、流表、链路弹窗、拓扑编辑 |
| 4 | 手动拓扑编辑 + 应用至 Mininet | 画布增删节点/连线、配置属性、校验、明确确认后由 root 代理重建网络 |
| 5 | `algo-demo.html` | SPF vs Custom 指标对比、3 张理论卡、极端流量场景预置 |
| 6 | `algo-anim.html` | 五阶段「流量洪峰崩溃与自救」动画；播放/暂停/重置 |
| 7 | `start_all.py` | 一条命令启动 Ryu + Mininet 代理 + Flask，等待就绪并可选 pingall |
| 8 | `TEMP_PLAN.md` / `PLAN.md` | 临时任务书（细节）与长期计划（归档） |

### 1.2 明确不做 / 暂缓

- 不在前端实现 SPF/MST/Custom、复合权重、流量生成的**权威计算**；这些由
  P3 Ryu 控制器负责，前端只发指令与展示。
- 删除 Ping 演示动画与顶部模式切换；保留单次/持续 Ping、PingAll、UDP、
  BFS/DFS 路径卡作为连通性与路径测试。
- 不把 Mininet 的 `TCLink` 参数做成运行时热更新；页面上的带宽/延迟/丢包调节只作用于**算法权重**（除非后续单独实现 tc 重配）。
- 不接入公网、不做用户系统；Flask 默认监听 `0.0.0.0` 供宿主机浏览器访问，
  可用 `--host 127.0.0.1` 收回回环。该端口会暴露管理 API，仅建议在
  宿主-虚拟机隔离网络内使用。
- 不删除旧页面；`mininet-topo.html` / `mininet-topo-v2.html` 保留为回归对照，直到新页面验收通过。
- DeepSeek 只做接口预留：没有 key 时返回明确错误（不做本地规则兜底），不把 key 写入代码/日志。

---

## 2. 现状盘点（实施前必须知道）

### 2.1 可复用资产

| 资产 | 位置 | 复用方式 |
|---|---|---|
| 拓扑发现 + BFS 生成树 + 路径接口 | `/home/lab/project2/ryu_app/topo_discovery.py` | Project 3 复制后扩展；前端不直接依赖 BFS |
| 4×4 网格拓扑 | `/home/lab/project2/topo_20nodes.py` | P3 改为 `TCLink` + 权重；作为联调基线 |
| Mininet 控制代理 | `mininet_agent.py`（v1.3） | 保留 `/health`、`/hosts`、Ping/UDP 接口；新增拓扑生命周期接口 |
| 流表/流量高亮/Ping 面板逻辑 | `mininet-topo-v2.html` | 逻辑可迁移：流表增量、ARP 过滤、入向边推断、虚线动画补丁、批量样式更新 |
| 视觉基线 | `ui-demo.html` | 直接作为新页面的 CSS/交互起点 |
| 性能结论 | 本仓库 `CLAUDE.md` 坑点 13/14 | 批量 `DataSet.update`、禁用 `shadowBlur`、30fps 只在动画时 |

### 2.2 现状缺口（会影响排期）

1. **Project 3 已完成**：控制器、流量引擎、场景数据均在
   `/home/lab/project3`；sdn-viz 只读调用，不修改其算法。P3 控制器与
   独立引擎的接口已冻结，见 `SDN_VIZ_ENGINE_INTEGRATION_PROMPT.md`。
2. **P3 拓扑接口草案不含主机与端口**：`GET /api/topology` 草案只列交换机链路与四元组指标；而 UI 的链路弹窗需要端口（`s1-eth1 <-> s2-eth2`），节点面板需要主机 MAC/IP。必须由 P3 补充，或由 Flask 用 `/hosts` + `ofctl_rest` 合并。
3. **复合权重调节没有约定接口**：P3 接口草案只接受 `algorithm`/`link`，不接受页面改过的 bw/delay/loss。要满足「手动调节并作用于计算」，需要在 P3 接口中增加 metric 覆盖参数（见 §5.2 提案）。
4. **“原有的自然语言生成拓扑”在当前页面中不存在**：`mininet-topo-v2.html` 没有 AI 输入。按新增功能处理。
5. **动态重建 Mininet 目前没有入口**：`mininet_agent.py` 启动时建一次网络并进入 CLI；需要新增受控的 teardown/rebuild 能力（§7）。
6. **Ryu/agent 离线时的行为**：不做 Mock 回退；`app.py` 返回统一错误体，
   界面明确显示上游不可用，不静默伪装成真实数据。
7. **P3 流量工程接口已存在**：`/api/traffic/*`、`/api/algo/*`、
   `/api/metrics/*`、`/api/experiments/*` 由 P3 控制器提供；流量引擎需复制进
   `backend/p3_traffic/` 并由 agent 嵌入。Flask 显式路由转发，未就绪时
   返回明确错误，前端按钮置灰并显示原因。
8. **前端没有图表库**：需要本地 vendor ECharts（`static/vendor/echarts.min.js`），
   不依赖 CDN，也不能用假数据画图。

---

## 3. 目标架构

```text
浏览器（同源，http://<虚拟机IP>:8000，宿主机可直接访问）
   │
   ▼
Flask app.py（唯一入口，监听 0.0.0.0:8000）
   ├─ 静态页面 /static（带版本号，避免强刷）
   ├─ /api/health、/api/topology      → 本地聚合（P3 + agent + Ryu）
   ├─ /api/p3/*                       → P3 控制器 :8080（health/topology）
   ├─ /api/traffic/*、/api/algo/*、/api/metrics/*
   │                                  → P3 控制器 :8080（显式路由，禁止落 agent）
   ├─ /api/experiments/*、/api/captures/* → 场景/本机采集回放
   ├─ /api/flows/*、/stats/*          → ofctl_rest（流表查询）
   ├─ /api/ping*、/api/topology/apply → agent :9000
   └─ 上游不可达时返回统一错误体（不做 Mock 回退）

agent :9000（root，唯一 Mininet 所有者）
   └─ 内嵌 P3 流量引擎 :8090（/start /stop /status），host adapter 指向当前 net
```

### 3.1 为什么用 Flask

- 标准 REST、错误处理、静态文件、同源代理都比自写 `http.server` 清晰；
- P3 的接口本来就用 WSGI/Flask 形态，聚合层容易写；
- 仍保留 `serve.py` 供旧页面使用，避免一次性推翻。

### 3.2 目录建议

```text
/home/lab/sdn-viz/
├── app.py                     # Flask 入口（浏览器唯一入口）
├── config.py                  # 监听/上游/P3 端口/spec/DeepSeek/captures
├── start_all.py               # 一键启动 P3 Ryu + agent + Flask
├── topology_spec.py           # spec 校验/规范化（agent 与 Flask 共用）
├── topology_specs/            # random20/grid20 + p3_grid4x4/p3_dumbbell/p3_funnel_single_sink + custom_*
├── mininet_agent.py           # root 控制代理（v1.5，内嵌 P3 流量引擎）
├── backend/
│   ├── ryu_client.py          # Ryu / ofctl_rest 调用与超时
│   ├── agent_client.py        # /hosts、/ping*、/topology/apply
│   ├── p3_client.py           # P3 控制器 REST 适配（新增）
│   ├── topology_service.py    # spec + P3 发现 + agent 主机 + utilization
│   ├── flow_service.py        # 流表轮询与增量
│   ├── path_service.py        # BFS/DFS、apply/clear（priority 150）
│   ├── capture_service.py     # 本机实时采集保存（新增）
│   ├── p3_traffic/            # 迁移自 P3 的流量引擎（stdlib-only）
│   └── ai_service.py          # DeepSeek（key 只读环境变量，无本地兜底）
├── static/
│   ├── index.html
│   ├── css/{tokens,base,panels,shell,stage,editor,experiment}.css
│   ├── js/{app.js,editor.js,library.js,p3ui.js,experiment.js}
│   └── vendor/{vis-network.min.js,echarts.min.js}
├── tests/                     # 现有 115 项 + P3 引擎/agent/API/capture
├── run/                       # 日志、last-good/current spec、captures/
├── serve.py                   # 旧页面代理（已停用，仅历史参考）
├── mininet-topo*.html         # 旧页面（已停用，仅历史参考）
└── PLAN.md                    # 本文件；§14 是任务表
```

> 拆文件的目的不是“为拆而拆”：`index.html` 会承载编辑、流量压测、利用率图表、弹窗，单文件继续膨胀会重演 205 KB 的维护问题。共享的 `graph.js`/`api.js` 只保留一份。

---

## 4. 数据模型与复合权重

### 4.1 统一图模型

```json
{
  "source": "live",
  "nodes": [
    {"id": "s1", "type": "switch", "label": "s1", "dpid": 1},
    {"id": "h1", "type": "host", "label": "h1", "mac": "00:00:00:00:00:01",
     "ip": "10.0.0.1", "attach": {"switch": "s1", "port": 3}}
  ],
  "links": [
    {"id": "s1-s2", "src": "s1", "dst": "s2",
     "ports": {"src": "s1-eth1", "dst": "s2-eth2"},
     "bw": 100.0, "delay_ms": 2.0, "loss": 0.001,
     "weight": 0.137, "mst": true, "failed": false,
     "rx_bps": 0, "tx_bps": 0, "utilization": 0.0}
  ],
  "mst_edges": [["s1", "s2"]],
  "hosts": [{"name": "h1", "mac": "...", "ip": "10.0.0.1"}],
  "meta": {"switches": 16, "hosts": 4, "links": 24, "ready": true,
           "strategy": "spf", "active_flows": 0}
}
```

- 边标识统一用规范化端点对；前端只展示，不另造 id。
- `mst` / `failed` 是展示字段，权威值仍来自 P3 的 `mst_edges` 与断边接口。
- `utilization`（0–100）与 `strategy` 以 P3 返回为准；缺失时置 `null`，前端显示
  「无利用率数据」并回退到速率着色，不自行估算。

### 4.2 复合权重公式（沿用 Project 3 计划）

```text
B_e = bw_e / max(bw)
D_e = delay_e / max(delay)
L_e = loss_e / max(loss)          # max=0 时取 0
w_e = α * (1 - B_e) + β * D_e + γ * L_e
α + β + γ = 1
默认 α=0.45（带宽）, β=0.15（延迟）, γ=0.40（丢包）
```

理由沿用 P3 计划：负载均衡场景下高丢包链路会重传放大拥塞，带宽决定可分担流量，
延迟影响端到端完成时间。

**重要约束**：最终 `weight` 以 Ryu 返回为准。前端只做滑块的预览值，避免两套公式漂移。若 P3 暂未返回权重的中间量，前端只显示已有字段并明确标注，不自行伪造权威权重。

### 4.3 手动调节的生效路径

页面调节 `bw / delay / loss` 后：

```text
index.html
  POST /api/topology/metrics   { "s1-s2": {"bw":50,"delay_ms":4,"loss":0.01}, ... }
        │
        ▼
Flask → Ryu（P3 新增 `POST /api/topology/metrics` 接口）
        │
        ▼
返回新的 weight 与 mst_edges；页面刷新
```

- **不直接改 Mininet 数据面**；界面上明确标注「仅影响算法权重」。
- 提供「恢复默认指标」按钮；指标修改状态写入 `localStorage` 只用于演示回放，不覆盖真实拓扑。
- 如果 P3 最终不实现 metrics 覆盖，则此功能降级为“只改变颜色/成本显示”，并在 UI 上写明，不能假装已影响算法权重。

---

## 5. API 契约

浏览器只调用 Flask；Flask 再调用 Ryu / agent。所有错误返回统一结构：

```json
{"ok": false, "error": "topology_not_ready", "message": "Ryu 拓扑尚未稳定"}
```

### 5.1 浏览器侧接口

| 方法 | 路径 | 上游 | 说明 |
|---|---|---|---|
| GET | `/api/health` | Ryu + agent | 聚合状态；`{"ryu":..., "agent":..., "source":...}` |
| GET | `/api/topology` | spec + Ryu `/topology` + agent `/hosts` | 合并主机、端口、`utilization`、权重；上游失败返回统一错误 |
| POST | `/api/traffic/start` | P3 Ryu | 启动随机 iperf 流量 |
| POST | `/api/traffic/stop` | P3 Ryu | 停止流量并清理 iperf 进程 |
| POST | `/api/algo/switch` | P3 Ryu | `{"strategy":"spf"\|"mst"\|"custom"}` |
| GET | `/api/metrics/history` | P3 Ryu | `[{time,max_util,avg_util}, ...]`，供折线图 |
| POST | `/api/topology/metrics` | Ryu（P3 扩展） | 提交页面改过的链路指标 |
| GET | `/api/flows/<dpid>` | ofctl_rest `/stats/flow/<dpid>` | 持久化/按需流表查询 |
| GET | `/api/hosts` | agent `/hosts` | 主机 MAC/IP |
| POST | `/api/ping` `/api/ping/start` `/api/pingall` `/api/udp/start` | agent | 复用现有接口 |
| POST | `/api/topology/apply` | agent（新增） | 校验通过后重建 Mininet；返回 job_id/status |
| GET | `/api/topology/apply/<job>` | agent | 进度与错误 |
| POST | `/api/path` / `/api/path/apply` / `/api/path/clear` | Flask `path_service` | BFS/DFS 计算、按 cookie `0xD20D` 下发/清除（已有） |
| GET | `/api/specs`、`/api/specs/<file>` | `topology_service` | **T9C**：文件库列表/详情，含 `dir/active/baseline` 与逐文件校验 |
| POST | `/api/specs/load`、`/api/specs/save`、`/api/specs/copy` | `topology_service` | **T9C**：只读载入 / 新建 `custom_*.json` / 复制，绝不覆盖 |
| GET/DELETE | `/api/specs/download/<file>`、`/api/specs/<file>` | `topology_service` | **T9C**：原样下载 / 删除（active、baseline 返回 409） |
| POST | `/api/topology/apply`（增补 `source_file`） | agent + Flask 结算 | 只在 `done` 后切 active；同内容复用来源文件，否则另存 `custom_*` |
| POST | `/api/ai/topology` | `ai_service` | 自然语言 → 拓扑 JSON（仅 DeepSeek，无 key 明确报错） |
| GET | `/api/ai/status` | `ai_service` | 是否配置 key，不返回 key 本身 |

### 5.2 P3 侧需要补齐/确认的字段与参数

| 事项 | 建议 |
|---|---|
| 拓扑包含主机 | `GET /api/topology` 增加 `hosts`（名称/MAC/IP/接入交换机:端口） |
| 链路端口 | `links[]` 增加 `ports:{src,dst}` 或 `port_u, port_v` |
| 链路利用率 | `links[]` 增加 `utilization`（0–100）与复合 `weight`；缺失时 UI 明确提示 |
| 全局状态 | `meta` 增加 `strategy`（`spf/mst/custom`）与 `active_flows` |
| 指标覆盖 | 新增 `POST /api/topology/metrics` 接受页面改过的 bw/delay/loss |
| 流表查询 | `GET /api/flows/<dpid>` 独立于业务触发，供点击交换机时拉取 |
| 参数名 | `POST /api/algo/switch` 的 `strategy` 值由 Flask 归一化为 `spf/mst/custom` |

> 这些是 UI 侧的硬需求，建议在 P3 接口冻结时一起确认；如果先做前端，
> 则按契约开发并显示明确的「P3 未就绪」错误，不做 Mock 数据回退。

---

## 6. 页面与交互设计

### 6.1 全局外壳（来自 `ui-demo.html`）

- CSS token 两套主题 + 深色模式；流体渐变用伪元素 + `filter: blur(100px)`，缓慢漂移。
- 所有面板：`var(--surface-glass)` + `backdrop-filter: blur(16px)` + 白色 60% 边 + 16px 圆角 + 柔和阴影。
- 微交互：全局 `transition`；按钮 hover 上浮 3px、按下 `scale(.96)`；侧栏数字更新时 text-shadow 闪烁。
- vis 画布透明；节点白底、`--primary` 边框、轻发光；普通连线半透明灰。
- 响应式：≤980px 侧栏改抽屉；≤720px 顶栏两行；`prefers-reduced-motion` 关闭漂移与虚线动画。

### 6.2 页面主轴：流量工程监控（删除模式切换）

顶部「实时流量 / Ping 演示」开关与 `#demoCard` 整块删除；页面只有一个常驻
工作台，性能全部留给拓扑实时更新与利用率图表。

**左侧栏（唯一控制台）**，页签：概览 / 流量 / 实验 / 拓扑库 / 测试 /
路径 / 终端：

1. 概览：Ryu / P3 / Agent / Engine 在线、当前 spec、任务、利用率图例与
   四段色阶、metrics 折线图；
2. 流量：启动/停止随机 iperf、活跃流数量、运行时长、最近错误（T27）；
   算法切换 `SPF / MST / Custom`、当前策略徽标、切换结果（T28）；
3. P3 展示：顶层 tab 切换全屏展示页，子页签「算法原理 / 算法对比 / 局限性分析」，
   含拓扑库下拉与离线数据包（T32–T35）；
4. 拓扑库：选择 spec、载入草稿、应用、来源路径 / 保存目录（T9C）、
   P3 压测可用徽标（T22）；
5. 测试：单次 / 持续 Ping、PingAll、UDP 单向 + T21 单光点动画；
6. 路径：BFS/DFS 计算 / 应用 / 清除、双向、静态琥珀色叠加（T16R，无箭头）；
7. 终端：job 状态、错误、下发/清除明细；另含节点 / 链路详情浮层。

- 画布 `#topology` 透明；`#pingLayer/#pingDot` 删除；`#nodeInspector`、
  `#edgePopover` 留在画布（依赖 `network.canvasToDOM()`）。
- `#dock` 整块删除，所有 id 迁入 `#sidebar`；编辑器打开时隐藏测试/压测/
  算法/路径卡，阻止启动任务。
- `body.mode-ping`、`setMode()`、`enterPing/leavePing` 等模式切换已删除；
  T21 的单光点 ping 动画另在覆盖层 `#pingFx`。
- 路径卡保留静态琥珀色：它是数据面结果，不是 Ping 过程动画。

### 6.3 `index.html` 功能

| 功能 | 交互与验收 |
|---|---|
| 拓扑渲染 | vis 透明画布；节点/链路可点击；适应窗口、自由拖动、缩放；批量样式更新 |
| 利用率映射 | 链路 `utilization` 四段：绿/黄/红/紫虚线+超卖；≥80% 呼吸；节点告警（T29） |
| 实时利用率折线图 | 本地 ECharts 双折线：最大/平均；轮询 `/api/metrics/history`（T30） |
| 流量压测 | 「流量」页签：单流 1–10 Mbps（默认 5）、并发 1–30（默认 10）、启动/停止/重启动、活跃流数量（T27） |
| 算法切换 | SPF / MST / Custom 下拉；当前策略徽标（T28） |
| 复合权重 | 详情面板展示 bw/delay/loss/静态权重；P3 权重固定 1.0 并标注 |
| 主机测试 | 单次/持续 Ping、PingAll、UDP；载荷 8–65000 B / B↔KB、包数 1–100、间隔 0.2–10s、时长 1–60s；T21 单光点动画 |
| 路径卡 | BFS/DFS 计算/应用/清除；静态琥珀色叠加，无方向箭头（T16R） |
| 交换机流表 | 点击交换机 → `GET /api/flows/<dpid>` 拉完整流表（T31） |
| 链路弹窗 | 点击边 → 毛玻璃 popover：端点+端口、bw/delay/loss、权重、RX/TX、利用率 |
| AI 生成拓扑 | 文本框输入 → 后端生成节点/链路 JSON → 校验 → 画布预览；可再编辑 |
| 手动编辑 | 工具栏 + 属性面板；见 §6.5 |

### 6.4 节点/链路详情的数据来源

- 交换机流表：`/api/flows/<dpid>`，复用 v2 的 LLDP 过滤、DPID 过滤、只看有流量；
- 链路利用率：P3 `GET /api/topology` 的 `utilization`（0–100）；缺失时
  置 `null`，前端显示「无利用率数据」并回退到速率着色，不自行估算；
- 折线图：`GET /api/metrics/history`，P3 返回 `[{time,max_util,avg_util}]`；
  前端只做窗口裁剪与绘制，不重算权威指标；
- 链路实时速率：当前 v2 的 `byte_count` 增量逻辑；按 2s 窗口；
- 链路端口：优先 P3 `topology.links[].ports`，回退到 v2 的端口映射推断；
- 主机 MAC/IP：agent `/hosts`；缓存 10s，避免每帧请求。

### 6.5 编辑模式与「应用至 Mininet」（风险最高）

**交互**

1. 进入编辑模式：工具栏（选择 / 交换机 / 主机 / 连线 / 删除）、网格吸附、撤销/重做（栈上限 50）。
2. 节点属性：名称、DPID、IP、MAC；链路属性：bw/delay/loss；实时显示合成权重。
3. 校验（前端 + 后端双重）：
   - id 唯一、名称格式合法；
   - 主机必须接且只接一台交换机；
   - 图连通、无自环、无重复边；
   - 节点/链路数量上限（建议 64 / 256，可配置）；
   - IP/MAC 格式、网段不冲突。
4. 「应用至 Mininet」：
   - 弹出二次确认，展示节点/链路摘要与「当前网络会被重建」警告，必须勾选确认；
   - 调用 `POST /api/topology/apply`，轮询 job 状态；
   - 成功后刷新拓扑；失败保留旧画布并显示 agent 返回的错误；
   - 可选择「回滚到 Project 3 基线拓扑」。

**后端安全设计**

- 只接受结构化 JSON；所有值白名单/范围校验；**绝不拼接 shell 命令**。
- 由 root 的 `mininet_agent.py` 用 Mininet Python API 重建：`net.stop()` → 重新构建 `TCLink` → `net.start()`；
- 重建前停止流量压测与 Ping/UDP 任务；重建期间接口返回 `busy`；
- 默认在 `--no-cli` 下的托管网络模式运行；若用户进入 CLI，则拒绝在线重建（需重启代理），避免线程/信号冲突；
- 操作日志写入 `run/apply-*.log`，便于回溯；
- 失败时尝试恢复上一份拓扑快照；无法恢复时明确告知需要重启代理。

> 这是本项目唯一会“改变实验环境”的功能，建议单独一个里程碑，并在真实 Mininet 上做破坏性验证（先备份）。

---

## 7. 算法页面

### 7.1 `algo-demo.html`

1. **性能指标对比表**：同一流量压测下 SPF 基线 vs Custom 的对比：
   - 全网最大链路利用率（Max Utilization）；
   - 全网平均链路利用率（Avg Utilization）；
   - 算法实时计算耗时（证明能否满足实时路由）；
   - 路由路径平均跳数（代价 Cost）；
   - 数据来自 P3 的离线压测结果（README/CSV fixture）；页面只读，不在请求里跑重基准；
   - 提供「重新读取」按钮；失败时显示上一次结果并标注来源与时间。
2. **时间复杂度与理论卡**：展示 `O(E log V)` vs `O(k·E)`；3 张可折叠学术卡：
   - 为什么「最小化最大链路利用率」是多商品流问题；
   - 自定义启发式算法的设计思路与数学逻辑；
   - 为什么严重拥塞时单纯最短路径会失效（「老鼠洞」效应）。
3. **极端场景预置**：两个按钮一键预置「突发大流场景」「热点集中汇聚场景」，
   把参数写入 `localStorage` 供主页面 / 动画页复用；不伪造压测结果。

### 7.2 `algo-anim.html`

- 播放 / 暂停 / 重置；速度 0.5×/1×/2×；阶段进度条。
- 五阶段剧本「流量洪峰的崩溃与自救」：
  1. **正常**：流量稀疏，SPF 与 Custom 都能应对，链路全绿；
  2. **热点汇聚**：大量主机向单一目标发送 UDP，压力开始集中；
  3. **基线崩溃**：SPF 把流量压到同一条核心链路，链路变红/闪烁/丢包；
  4. **自定义生效与局限**：切到 Custom，流量分散到次优路径，红色回落；
  5. **最终瓶颈**：流量继续增大，目的主机接收带宽到物理极限，边缘仍变红。
- 动画用 vis.js 在表现层播放；权威数值（利用率/丢包/耗时）来自 P3
  返回或预置 fixture，页面标注「动画重放，结果以控制器为准」。

---

## 8. 一键启动 `start_all.py`

目标：用户只执行一条命令，然后在宿主机浏览器打开页面。

```bash
cd /home/lab/sdn-viz
.venv/bin/python start_all.py                    # 默认 p3_grid4x4
.venv/bin/python start_all.py --spec topology_specs/random20.json
.venv/bin/python start_all.py --host 127.0.0.1   # 仅回环调试
.venv/bin/python start_all.py --no-pingall --open
```

参数：`--port`、`--host`、`--spec`、`--no-pingall`、`--open`、`--clean`；
`--custom/--topo`/`--ryu-controller` 随 P2 退役删除。

流程：

1. 解析参数，检查端口（8000/8080/8090/9000/6653）与依赖；
   显式 `--spec` 不存在时**直接失败**；
2. 启动 P3 Ryu：
   `/opt/ryu-venv/bin/ryu-manager --observe-links ryu.app.ofctl_rest
   /home/lab/project3/ryu_app/project3_controller.py`；
3. 启动 Mininet 代理（root）：`sudo -A /usr/bin/python3 mininet_agent.py
   --spec <spec> --no-cli --controller-port 6653
   --ryu-rest http://127.0.0.1:8080 --p3-engine-port 8090
   --p3-hosts h1,h2,h3,h4`；sudo 通过 zenity/ssh-askpass，
   脚本不读取、不保存密码；
4. 启动 Flask：`.venv/bin/python app.py --host <host> --port <port>`；
5. 轮询 `/api/health`：Ryu/agent 在线、P3 `topology.ready`、
   engine 就绪；`p3_*.json` 还要求 `p3_ready`；调用 `/api/pingall`（可关）；
6. 探测局域网 IP，打印就绪地址与 NAT/防火墙提示；
7. `Ctrl+C` 依次停止：agent 内部先 engine.stop → net.stop → Ryu → Flask，
   最后 `sudo mn -c`；日志写入 `run/*.log`；
8. **前端防缓存**：API `no-store`；静态资源 `?v=<mtime>`；改完普通刷新生效。

安全/工程约束：

- `subprocess.Popen([...], shell=False)`，argv 固定，不接受任意拼接；
- 不自动杀未知进程；端口被占用时提示并退出；
- `--clean` 执行 `sudo mn -c` 前二次确认；
- 不在脚本里读取/打印任何密钥，也不转发 sudo 密码。

---

## 9. 里程碑与验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| **M0** 视觉落位 | `ui-demo.html` 拆为 tokens/shell；三个页面骨架能加载 | 双主题/深色/响应式/透明画布通过截图检查 |
| **M1** Flask 骨架 | `app.py`、Ryu/agent 客户端、`/api/health`、`/api/topology` | Ryu 在线时返回真实数据；离线时返回明确错误；契约测试通过 |
| **M2** 左侧栏 + 拓扑 | `#dock` 删除、控制台全部入栏、自由拖动（有界跟随，不用物理） | 画布无遮挡；拖动/缩放 FPS ≥55；拖动时能看清被拖节点的连接关系 |
| **M3** 流量工程控制 | 流量压测启停、算法切换、活跃流数量、策略徽标 | 启动/停止与后端一致；P3 离线时按钮置灰并显示原因 |
| **M4** 利用率可视化 | 四段配色/线宽（含 >100% 超卖）、≥80% 呼吸、告警发光、ECharts 双折线 | 四段颜色/虚线/超卖标记清晰；折线图持续更新且无假数据 |
| **M5** 详情能力 | 交换机流表、链路弹窗、复合权重展示 | 点击节点/边显示正确数据；流表查询独立于业务动作 |
| **M6** 编辑 + 应用 | 画布编辑、校验、二次确认、agent 重建、回滚、拓扑库 | 假上游下全流程通过；真实 Mininet 上成功重建并可回滚 |
| **M7** 算法页 | `algo-demo.html`、`algo-anim.html` | 对比表、理论卡、极端场景；五阶段动画可控 |
| **M8** 一键启动 + 收尾 | `start_all.py`、宿主机访问、防缓存、性能/安全复查、文档 | 一条命令从零到可用；宿主机普通刷新即可看到改动 |

依赖关系：M1 依赖 P3 接口草案冻结（可先用假上游契约）；M3/M4 依赖 P3
流量/算法/指标接口；M5/M6 依赖 P2 流表与 agent；M7 依赖 P3 的压测数据。

---

## 10. 性能与安全预算

### 10.1 性能（沿用本仓库已验证结论）

- **批量写样式**：先算 Map → 与上一轮签名比对 → `edges.update([...])` / `nodes.update([...])` 一次；禁止逐条 update。
- **禁用 `shadowBlur` 装饰边**：利用率呼吸与告警发光用 CSS/SVG 透明度或
  `feDropShadow`，不用 canvas `shadowBlur`；虚线动画只保留在确实需要时。
- 节点发光烘焙进 SVG `feDropShadow`，不使用 canvas `shadowBlur` / vis `shadow`。
- **不使用物理引擎**：`physics:{enabled:false}` 常驻。拖拽用**有界跟随**——
  被拖节点跟手，一跳邻居按 20% 位移跟随（封顶 36px），松手 260ms 回位，
  非邻居不动；拖动时其余节点压暗、相邻边加粗，用来观察连接关系。
  「重置布局」清空覆盖坐标并回到 spec 坐标。验收时看 FPS、CPU 与拖动可读性。
- **利用率呼吸**：只对 >80% 的少量边生效，用 CSS 类切换透明度/描边，
  不逐帧重算样式；颜色/线宽变化仍走签名比对后的批量 update。
- **ECharts**：固定窗口（如 60 点），`document.hidden` 时暂停轮询；
  `animation:false` + `update('none')` 避免每帧动画。
- 轮询：拓扑/指标 2s；任务中可临时提升，结束后回落；避免 16 个并发请求
  打爆监听队列。
- 毛玻璃与流体模糊**全部保留**；性能以宿主机浏览器为准。低端设备可用
  `prefers-reduced-motion` 关闭漂移，但不以删除视觉作为默认方案。
- 验收参考：宿主机拖动/缩放 FPS ≥ 55；空闲时不产生多余整图重绘。

### 10.2 安全

- Flask 默认绑定 `0.0.0.0:8000` 供宿主机浏览器访问；这是管理入口，
  仅建议在宿主-虚拟机隔离网络使用，必要时用 `--host 127.0.0.1` 收回回环。
  不开放 CORS，不接受跨站写操作。
- agent 校验主机名白名单；Ping/UDP 只传 argv，不经过 shell。
- 拓扑应用只接受结构化 JSON 与白名单字段，限制规模；不执行任意命令。
- 清理流表沿用 cookie `0xD20D`（53773）与 mask；保留 LLDP（cookie 0）/table-miss；「清空全部」需二次确认。
- 流量压测与算法切换只通过 P3 结构化接口；前端不接受任意命令或脚本。
- DeepSeek key 只从环境变量读取；日志脱敏；无 key 时返回明确错误。

---

## 11. 测试与验证

1. **纯离线**
   - Flask test client + 假 Ryu/agent 响应：契约、错误码、上游不可达、参数校验；
   - `/api/traffic/*`、`/api/algo/switch`、`/api/metrics/history` 在后端缺失时
     返回统一错误体，**不生成假数据**；
   - 拓扑应用 JSON 校验（非法 id、重复边、断连、超限）。
2. **浏览器**
   - 无头 Firefox（geckodriver + W3C WebDriver）：页面加载、左侧栏控制、
     主题/深色、节点/链路弹窗、利用率配色、ECharts 折线、响应式、无控制台崩溃；
   - 截图检查视觉回归；性能采样（重绘次数、帧时间、拖拽时是否只有被拖节点
     与一跳邻居在移动）。
3. **真机联调**
   - Ryu + Mininet（random20 / grid20）+ agent + Flask；
   - curl 验证 P3 的 traffic/algo/metrics/flows 接口，再在页面上验一遍；
   - 流量压测启停、算法切换、利用率变化、流表、清理；
   - 拓扑应用成功后 `pingall`，再回滚到基线。
4. **一键启动**
   - 从空环境执行 `.venv/bin/python start_all.py`，等待就绪；
     宿主机浏览器可用 `http://<虚拟机IP>:8000` 打开；`--host 127.0.0.1` 时不对外；
   - 改前端后普通刷新即可看到改动（防缓存生效）。

> 测试不得占用/干扰用户正在使用的 8000/8080/9000/6633；自动化测试使用独立端口（如 18000/18080/19000）。

---

## 12. 风险与对策

| 风险 | 影响 | 对策 |
|---|---|---|
| `/api/health`、`/api/topology` 与 P3 同名 | 代理绕圈/错误来源 | Flask 只暴露自有聚合；P3 用 `/api/p3/*`；所有 P3 路由显式注册，先于 `/api/*` 兜底 |
| path/apply priority 100 与 P3 默认流 100 冲突 | 路径流与默认转发互相覆盖 | path_service priority 改 150，cookie 0xD20D 不变；回归路径测试 |
| `/api/route` 利用率是 0–1 小数 | 与 topology 百分比混用 | 路由结果展示时 ×100；内部字段命名区分 ratio/percent |
| P3 `weight` 静态 1.0、`mst_edges` 恒空 | UI 误以为有动态权重/MST 边 | 标注「静态权重」「MST 由控制器计算」，不伪造边列表 |
| 引擎迁移 import/atexit/replace_hosts | 重建后 host 失效或句柄累积 | 包内相对导入、slim config、单 ProcessManager、replace_hosts active>0 返回 409 |
| 重建与 engine/job 竞态 | iperf 僵尸、任务写入旧 net | 固定顺序 engine.stop→active=0→stop jobs→recheck→net.stop；失败保持 engine 停止 |
| 动态重建 Mininet 破坏环境 | 实验中断/资源泄漏 | 二次确认、停止任务、`net.stop()`、快照回滚、失败提示重启代理 |
| 毛玻璃/大面积模糊卡顿 | 虚拟机内浏览器掉帧 | 保留视觉，改用宿主机浏览器；可选性能模式另行评估，不默认删视觉 |
| 拖拽交互干扰观察 | 邻居被弹簧吸成一团 | 不用物理引擎；被拖节点跟手 + 邻居 20% 有界跟随 + 松手回位；拖动时聚焦压暗 |
| 利用率呼吸 + 毛玻璃叠加 | 高负载边卡顿 | 呼吸只作用于少量 >80% 边；用 CSS/SVG，不用 canvas shadowBlur |
| 流量压测与真实网络冲突 | iperf 打满链路/任务停不掉 | 启停由 P3 管理；前端只发指令，显示活跃流数；失败明确报错 |
| Ryu/agent/P3 离线被误判为正常 | 用户误以为在跑真数据 | 返回统一错误体；状态卡固定显示在线状态，离线明确报错 |
| 端口/路径冲突（Ryu `/api/*` 与 Flask `/api/*`） | 代理绕圈/404 | 浏览器只访问 Flask；Flask 内部按 host:port 调 Ryu；文档写清两者同名不同源 |
| 浏览器缓存旧页面 | 调试误判 | API `no-store`；静态资源带版本号；普通刷新即可生效 |

---

## 13. 已确认事项（2026-11-09）

1. **页面主轴**：流量压测 + 算法切换（SPF/MST/Custom）+ 利用率可视化；
   Ping 只用于连通性检查。
2. **控制台位置**：全部迁入左侧栏；`#dock` 与顶部模式开关删除。
3. **Ping 演示**：动画层、去/回程光点、`#demoCard` 全部删除；保留单次/
   持续 Ping、PingAll、UDP 与 BFS/DFS 路径卡作为测试功能。
   **2026-11-12 T21 修订**：按用户要求重新加入一种更克制的 ping 演示——
   覆盖层 `#pingFx` 上**一个带辉光的光点**沿 vis 实际绘制曲线走完整条路径
   （`edgeType.getPoint` 逐帧采样，带短拖尾），**不使用箭头**；ping 期间
   拓扑隐藏流量颜色/数字/告警，路径用指定色加粗（主题 A 链路 `#3F8FA0` /
   光点 `#2F9FB5`，主题 B 链路 `#4F7FC4` / 光点 `#3D8CE0`）、其余链路淡化；ping 结束
   立即清空光点、路径叠加与流量 hold，回归初始状态。旧动画层与
   `#demoCard` 仍不恢复。
4. **拖拽交互**（2026-11-10 修订）：**不用物理引擎**。被拖节点跟手，一跳邻居
   按 20% 位移有界跟随（封顶 36px），松手 260ms 回位；拖动期间非邻居压暗、
   相邻边加粗。节点位置写 localStorage，提供「重置布局」。
5. **利用率**：0–40% 青蓝细线 / 40–80% 橙黄中线 / 80–100% 鲜红粗线 + 呼吸；
   缺失 `utilization` 时明确显示「无利用率数据」，不自行估算。
6. **视觉**：保留流体背景、毛玻璃、微交互、视差；卡顿通过宿主机浏览器访问
   解决。速率色阶上限本轮不改。
7. **图表**：本地 vendor ECharts（`static/vendor/echarts.min.js`），不依赖 CDN。
8. **拓扑文件**：新增 `random20`、修复 `grid20`；每次新绘制/应用的拓扑
   另存为 `custom_*.json`，绝不覆盖已有文件；前端可选择文件并显示来源路径。
9. **宿主机访问**：Flask 默认监听 `0.0.0.0:8000`，`start_all.py` 打印虚拟机
   局域网地址；保留 `--host 127.0.0.1` 仅回环模式。
10. **不做 Mock**：Ryu/agent/P3 离线返回明确错误；DeepSeek 无 key 也不做本地兜底。
11. **不修改** `/home/lab/project2/` 归档；前端不实现 P3 算法本身。

---

## 14. 本轮实施顺序与进度（T0–T20）

> 规则：一次只做一项；完成 → 更新本表的勾选/状态/日期 → 汇报 → 等确认 →
> 再做下一项。详细范围与验收见 `TEMP_PLAN.md`；T20 完成后可删除该文件。

| # | 任务 | 状态 | 依赖 |
|---|---|---|---|
| T0 | 文档重排：`TEMP_PLAN.md` + 本文件同步到新 UI 方向 | ✅ 完成 2026-11-09 | — |
| T1 | 测试拓扑：新增 `random20.json`、修复 `grid20.json`、默认 spec 切换 | ✅ 完成 2026-11-09（用户验收） | — |
| T2 | 宿主机访问 + 防缓存：`0.0.0.0`、局域网 IP 打印、静态资源版本号 | ✅ 完成 2026-11-10（用户验收） | — |
| T3 | 左侧栏重构：删除 `#dock`，状态/压测/算法/测试/路径/详情/终端全部入栏；功能区标签切换 + 宽度可拖拽 | ✅ 完成 2026-11-10（用户验收） | T0 |
| T4 | 删除 Ping 演示与模式切换：移除 `#demoCard`、动画层、`setMode` 分支 | ✅ 完成 2026-11-10（用户验收） | T3 |
| T5 | 拖拽交互（有界跟随）：关物理、被拖节点跟手 + 一跳邻居 20% 跟随（封顶 36px）+ 松手 260ms 回位 + 拖动/选中时轻微虚化 | ✅ 完成 2026-11-10（用户验收） | T3 |
| T6 | 删除全局物理入口（`forceLayout()`/`#layoutForce`/bridge 出口）；编辑器改「一键散开布局（一次性计算）」——纯 FR 计算，不启用 vis 物理 | ✅ 完成 2026-11-11（用户验收） | T5 |
| T6A | 模板按数量生成：编辑器模板区新增「交换机 / 主机」数量输入（各 1–63，合计 ≤64），Grid/Ring/Star/Line 按输入规模生成 | ✅ 完成 2026-11-11（用户验收） | T6 |
| T6C | 编辑器单窗口：顶部工具条并入右侧面板，三页签（手绘/模型/AI），标题栏拖动、可折叠、位置与状态记忆 | ✅ 完成 2026-11-11（用户验收） | T6 |
| T7 | 节点图标：交换机芯片、主机笔记本、选中/高负载告警态 | ✅ 完成 2026-11-11（用户验收） | T3 |
| T8 | 伪 3D 景深：加深 SVG 烘焙阴影、idle 画布整体投影、缩放分桶微调尺寸 | ✅ 完成 2026-11-11（用户验收） | T7 |
| T9 | 主机笔记本图标：屏幕 + 底座 + `>_`，普通/激活两套，主题切换重建缓存 | ✅ 完成 2026-11-11（用户验收） | T7 |
| T9A | DeepSeek API key 配置与自检：仅环境变量、`/api/ai/status`、启动打印、未配置时面板禁用并提示 | ✅ 完成 2026-11-12（用户验收） | T0 |
| T9B | 自然语言生成拓扑：prompt → `/api/ai/topology` → 校验 → 载入编辑器草稿（不自动应用），失败明确报错 | ✅ 完成 2026-11-12（用户验收） | T9A |
| T9C | 拓扑文件库（原 T19 前移）：`/api/specs*`、选择/载入/应用 spec、另存 `custom_*.json`、来源与保存路径标注 | ✅ 完成 2026-11-12（用户验收） | T0、T3 |
| T19 | 拓扑文件库：选择 spec、另存 `custom_*.json`、来源/保存路径标注 | ✅ 随 T9C 完成 2026-11-12 | T0 |

**剩余任务（2026-11-20 按 P3 整合重排）**

| 阶段 | # | 任务 | 状态 | 前置 |
|---|---|---|---|---|
| P0 | T16R | 路径静态层去方向箭头：保留琥珀色路径/节点强调，`ov:` 去/回程箭头不再显示；双向复选框只影响 apply/clear 请求 | ✅ 已完成 | T16 |
| A | T22 | P3 三套预置 spec（grid4x4 / dumbbell / funnel_single_sink）+ 拓扑库 `p3_capable` 预检与徽标 | ✅ 已完成 | — |
| A | T23 | `backend/p3_traffic/` 迁移 + agent 嵌入、host adapter、`replace_hosts`、8090 生命周期、health 块 | ✅ 已完成 | T22 |
| A | T24 | `start_all.py` 切 P3 控制器 + Flask P3 适配层（`p3_client`、显式路由、聚合 health）+ 默认 spec 切换 + 阶段 A 联调 | ✅ 已完成 | T23 |
| B | T25 | 重建生命周期：engine.stop→等 active=0→停 job→重建→replace_hosts→P3 就绪门→warm ping；失败/回滚保持 engine 停止 | ✅ 已完成 | T24 |
| B | T26 | P3 压测安全校验：h1/h4 MAC、h1↔h4 0% 丢包、h2/h3、全部 10Mbps；`p3_ready/reason` 与统一错误 | ✅ 已完成 | T25 |
| C | T27 | 流量压测控制台（原 T11）：单流 1–10 Mbps（默认 5）、并发 1–30（默认 10）、启动/停止/重启动、active flows、运行时长、错误；未就绪禁用 | ✅ 已完成 | T24、T26 |
| C | T28 | 算法切换面板（原 T12）：SPF/MST/Custom、徽标、失败保留旧策略 | ✅ 已完成 | T24 |
| C | T29 | 利用率四段配色 + 超卖 + 告警（基础已实现；补 ≥80 呼吸/时间戳） | ✅ 已完成 | T24 |
| C | T30 | 实时利用率折线图（原 T14）：本地 ECharts、max/avg、固定窗口、隐藏页暂停（基础随 T27） | ✅ 已完成 | T24 |
| C | T31 | 链路/节点详情 + 流表补 P3 字段（原 T15） | ✅ 已完成 | T24、T29 |
| D | T32 | 顶层双视图（实时/展示）+ 展示页框架 + 离线数据包 + 拓扑库联动 | ✅ 已完成 | T27 |
| D | T33 | 算法原理动画 + 知识卡（按选中拓扑动态生成 SPF/MST/CUSTOM） | ✅ 已完成 | T32 |
| D | T34 | 压测运行采集服务 + 实测利用率对比（活跃链路峰值平均） | ✅ 已完成 | T32、T27 |
| D | T35 | 局限性分析：CUSTOM 贪心陷阱 + P3 算法推演 + 知识卡；funnel 录制后端保留 | ✅ 已完成 | T34 |
| E | T20 | 文档收尾 + 全量回归（保留原编号，移到所有新任务之后） | ⬜ 待做 | 全部 |

> 合并/前移说明：原 T17、T18 并入 T16；T16 完成后新增 T16R 去掉方向箭头。
> 原 T10 接口契约并入 T24；T11/T12/T13/T14/T15 分别并入
> T27/T28/T29/T30/T31。P3 未就绪时所有新接口必须返回明确错误，
> **不做 Mock 兜底、不伪造利用率/流量/历史回放数据**。

验收口径：

- **T0**：两份文档一致、任务表完整；未改代码。
- **T1**：random20 = 16 交换机 / 4 主机 / 25 链路；grid20 = 16/4/28；
  两者通过 `normalize_spec`；`start_all.py --spec` 可启动。
- **T2**：宿主机浏览器可访问；改前端普通刷新生效；`--host 127.0.0.1` 可收回回环。
- **T3**：画布无遮挡、所有按钮可点、移动端不溢出、首屏 fit 正常。
- **T4**：页面无「Ping 演示」痕迹；旧测试全部可用；画布零 Ping 动画。
- **T5**：拖动时被拖节点跟手、连线关系看得清；邻居不被吸成一团；松手回位；
  重置后布局恢复；不产生持续重绘。
  实测（2026-11-10，真实栈 + 无头 Firefox W3C 拖拽）：s13 拖 120×80 →
  (436,541)；邻居 s6/h1 各 +26/+17（正好 20%），非邻居不动；拖动中非邻居
  opacity 0.18；500ms 后邻居精确回位，s13 持久化、刷新一致、重置回 spec 坐标；
  物理引擎常驻关闭，空闲重绘 0 次。真机手感待用户复核。
  2026-11-10 复核后：非聚焦节点压暗改为 0.55（原来 0.18 太重），非聚焦边
  `edgeDim` 透明度 .07 → .13；修复编辑模式下节点拖不动（编辑器节点也是
  `fixed:true`，需在 `dragStart` 里先解钉、`dragEnd` 再钉回）。
- **T6**：拖动顺滑；刷新后位置保留；重置回 spec 坐标；无 `#layoutForce` 残留；
  全局无任何物理引擎入口（只剩初始化里的 `physics:{enabled:false}`）；
  编辑器「一键散开布局」点击期间 `setOptions` 调用 0 次、坐标只在计算后写一次、
  之后无漂移。实测 2026-11-11：20/20 节点重排、画布坐标与草稿一致、
  1.5s 零漂移、按钮文案已改。
- **T6A**：模板下拉 + 交换机/主机数量输入（各 1–63，合计 ≤64）；Grid/Ring/Star/Line
  按输入规模生成，主机轮流挂到各交换机且度数为 1，端口自动补齐。
  实测 2026-11-11：7 组规模全部通过（Grid 40×24 → 40/24/91）；
  50+50 自动夹到 50/14；40/24 草稿 `/api/spec/validate` 通过。
- **T6C**：编辑器只剩一个浮窗（`#editorBar` 删除），顶部工具条并入右侧面板；
  三页签「手绘生成 / 模型生成 / AI 生成」只切换页签内容，工具行与
  撤销/重做/校验/应用常驻；标题栏可拖动、双击复位、可折叠成 260px 标题条；
  位置存 `sdnviz.demo.panels.editor`、页签与折叠存 `sdnviz.editor.chrome`，刷新后保持；
  ≤860px 变贴底抽屉。实测 2026-11-11：只有一个浮窗、三页签切换与记忆正常、
  拖动/折叠/复位/窄屏切换均通过，单测 88 项全绿。
- **T7**：两类图标明显可区分；选中与 >80% 告警态可见。
  实测 2026-11-11（真实 random20 + headless Firefox）：交换机六边形芯片 /
  主机笔记本（屏幕 + `>_` + 底座）SVG 结构不同；图标主色在浅色主题下加深
  并按 WCAG 3:1 兜底（主题 A 3.10/3.20，主题 B 3.34/3.15，深色 8.25）；
  选中态含轮廓 + 3.6 发光 + size×1.15；链路 95% 时两端节点红色 `!` 徽标 +
  4.6 发光，79% 不触发；`node --check` 与 88 项单测全绿。
  2026-11-11 用户反馈深色模式偏暗：深色节点标签改 `#e4e7f0`，空闲/高亮/虚化
  边透明度提高到 .34/.64/.22（浅色主题不变）。
- **T8**：有悬浮层次感，拖动/缩放 FPS ≥ 55；不达标只保留 SVG 阴影。
  实测 2026-11-11：图标两层 `feDropShadow`（黑落影 dy 3.6 / std 4.6 /
  opacity .36–.50 + 彩色发光）；idle 画布 `drop-shadow`，拖动/缩放/悬停时
  `.is-interacting` 撤掉、700ms 后恢复；缩放三桶尺寸主机 .88/1/1.12、
  交换机 .95/1/1.05，wheel 缩放实测桶 2→1→0；同步 `redraw()` 8.7ms/次
  （< 16.7ms 预算），headless rAF 被节流无法直接报 FPS，真机待复核。
- **T9**：主机与交换机图标明显可区分；激活态发光增强。
  实测 2026-11-11：主机为圆角屏幕 + `>_` + 梯形底座 + 触控板，交换机为
  六边形芯片（die + 8 引脚），两者 SVG 结构无重叠；选中态 3.6 发光 /
  `.78` + 外轮廓（普通 1.8 / `.4`），主题 A/B 与深色切换后图标均重建；
  `node --check` 与 88 项单测全绿。T7 已实现，本轮仅复核，无代码改动。
  2026-11-11 用户验收通过。
- **T9A**：未配置时 `configured:false` 且按钮禁用并说明；配置后 `configured:true`；
  全仓、日志与响应体无 key。
  实测 2026-11-12：`config.ai_summary()` 只含布尔与模型名，Flask / start_all
  启动日志各打印一行；`/api/ai/status` 键固定为 `{configured,model,base}`；
  未配置面板显示配置命令并禁用按钮，切回 AI 页签会重新检查（3s 节流）；
  真实 key 下 `configured:true`，临时未配置实例为 `false`；91 项单测全绿，
  DOM/localStorage/仓库/`run/*.log` 均无 key 值。
- **T9B**：自然语言生成通过 `normalize_spec` 并只载入草稿（未应用徽标）；
  失败显示 422 原文；无 key 时明确报错，无本地兜底。
- **T9C**：旧文件 `sha256sum` 不变、新 `custom_*.json` 出现、来源/保存路径可见；
  失败或回滚不改 active。实测 2026-11-12：115 项单测全绿；隔离临时库的
  curl/urllib 验证列表、load、save、copy、download、delete、409/400/404 与
  三份原文件 sha256 前后一致；headless Firefox 17 项探针全过（库路径、
  徽标、详情、载入 grid20=16/4/28、上传→删除、基线不可删、无 apply 请求）；
  编辑器「保存到文件库」生成 `custom_*` 并更新来源。真实应用由用户页面验收。
- **T16R**：计算/应用后整条路径琥珀色、无任何 `ov:` 方向箭头；切换双向
  不改变视觉；清除后完全复位；T21 单光点动画不受影响。
- **T22**：三套 `p3_*.json` 通过校验；拓扑库徽标正确；random20 显示原因。
- **T23**：agent 启动/停止 engine；`/health.p3_traffic` 正确；host adapter
  只含 h1..h4；ping/UDP 不受影响。
- **T24**：`start_all` 只启动 P3 控制器；health 聚合 P3/agent/engine；
  默认 grid4x4；单条真实 iperf flow 可启动/停止；P3 路由不落 agent。
- **T25**：流量运行中重建先停 engine、无 iperf 僵尸；失败/回滚保持
  `p3_ready=false`。
- **T26**：缺 h1/h4、断连、非 10Mbps → `p3_topology_unsupported`；
  手动 apply 与 ping/UDP 仍可用。
- **T27/T28**：流量启停、活跃流、策略切换与后端一致；未就绪禁用。
- **T29**：四段颜色/线宽、>100% 紫色虚线+超卖、≥80% 呼吸、节点告警；
  无 utilization 时回退速率并标注。
- **T30**：折线图 60 点窗口、隐藏页暂停、空态/错误。
- **T31**：边弹窗/节点详情显示 P3 字段；流表可手动刷新。
- **T32**：顶部双 tab 切换；仅 Flask（无 Ryu/Mininet/P3）也能打开展示页；
  拓扑库下拉联动三个子页。
- **T33**：SPF/MST/CUSTOM 按选中拓扑动态生成，静态边权
  `延迟+100×丢包+10/带宽`，Kruskal 按边权升序，候选边先对比变色
  （成环时树径橙色），commit 后只有加入树的边保持青色；
  Dijkstra 每轮在未确定节点中选全局最小，显示候选队列/暂定距离；
  对比帧全部出边变色，提交帧只有进入最短路树的前驱边保持青色；
  CUSTOM 连续 3 条流演示置空→占用→重新算路→再占用；
  播放/暂停/重播/单步、知识卡与决策轨迹常驻；展示页与实时拓扑库共用
  `/api/specs`，节点可拖动，点击节点/链路显示详情，悬停节点显示到源距离，
  悬停链路显示负载与权重。
- **T34**：T27 手动负载标签；真实 per-link 采集入库；算法对比页只读
  本机实测采集的利用率柱状图（峰值最大 / 活跃链路峰值平均，峰值 >0.05% 才计入），删除预置数据源和跳数图；
  新增「采集拓扑」下拉（优先当前拓扑，否则选最新采集），刷新时重新
  拉取全量 captures；8 台 dumbbell 无数据不伪造。
- **T35（2026-11-23 修订）**：展示页「局限性分析」使用 CUSTOM 贪心陷阱
  拓扑（X 短路 / Y 绕路 / F2 唯一出口），由 P3 真实 SPF/MST/CUSTOM
  算法离线逐流推演；SPF/MST 峰值 90%、0 超卖，CUSTOM 把 F1 改走 Y 后
  F2 在 s4-s5 超卖 110%；侧栏知识卡解释逐流贪心/不重路由/无未来预留。
  funnel 一键录制 UI 移除，后端 `demo_recorder` 保留为数据维护能力。
- **T20**：文档与代码一致；测试全绿；新旧功能逐项可用。

依赖顺序（2026-11-20 重排）：
T16R → 验收；A：T22 → T23 → T24；B：T25 → T26；
C：T28/T29/T30/T31（T27 已完成）；D：T32 → T33 → T34 → T35；
E：T20 最后做。每项确认前不开始下一项。

---

## 15. 2026-11-09 重构：Project 3 流量工程监控大屏

### 15.1 背景

Project 3 的核心是**流量生成、负载均衡算法对比（SPF 基线 vs 自定义）、
链路利用率可视化**。底层算法与 iperf 由 P3 Ryu 控制器负责，前端只发指令
与展示。据此重构：删除 Ping 演示与模式切换，控制台全部进左侧栏，
新增流量压测、算法切换、利用率配色与折线图。

### 15.2 左侧栏与画布（T3 / T4 / T5 / T7）

- `#dock` 整块删除，所有控制控件迁入 `#sidebar`（保留全部旧 id）；
  卡片：状态、拓扑库、利用率图例、流量压测、算法切换、主机测试、路径、
  节点/链路详情、运行终端。
- 侧栏顶部分段标签「概览 / 测试 / 路径 / 终端」互斥显示对应控制框，
  选择存 `localStorage.sdnviz.sideTab`；终端有新输出时标签点提示圆点。
- 侧栏宽度可拖拽（8px 分隔条，260–620px，双击/Home 复位 344px），
  宽度存 `localStorage.sdnviz.sidebarW`；拖拽时同步 `network.setSize()`，
  并跳过自动 `fit` 以免重置用户缩放。
- 画布只保留 `#topology`、`#nodeInspector`、`#edgePopover`；
  `#pingLayer/#pingDot`、`#demoCard`、`body.mode-ping`、`setMode()`、
  `enterPing/leavePing`、`startAnimation/pingTick/stopPingAnimation` 全部删除。
- 拖拽交互（**不用物理**）：`physics:{enabled:false}` 常驻，全局没有任何
  `setOptions({physics})` 入口。被拖节点跟手；一跳邻居按 20% 位移跟随、
  单方向封顶 36px；松手 260ms 缓动回位；非邻居不动。拖动/选中期间被拖节点
  及其邻居高亮、其余轻微虚化（节点 0.55、边透明度 .13）、相邻边加粗，
  直接服务于「观察连接关系」。重置布局回到 spec 坐标；节点位置写 localStorage。
- 编辑器「一键散开布局（一次性计算）」：纯前端 Fruchterman–Reingold
  （O(n²) 斥力 + 弹簧引力 + 向心引力 + 降温，140–320 轮），算完等比缩放居中、
  写回草稿并重绘一次；不启用 vis 物理、不调用 `stabilize()`、无 rAF 循环。
- 图标：交换机微芯片/六边形（`--primary` 发光）、主机笔记本
  （`--secondary` 发光）；普通/选中/>80% 告警三态，发光烘焙进 SVG，
  不使用 canvas `shadowBlur`。

### 15.3 流量工程控制（T24 / T27 / T28）

- P3 控制器（:8080 / OFP 6653）负责算法、流表、利用率；P3 流量引擎复制进
  `backend/p3_traffic/`，由 agent 嵌入（:8090）；agent 是唯一 Mininet 所有者。
- Flask 显式路由：`/api/p3/*`、`/api/traffic/*`、`/api/algo/*`、
  `/api/metrics/*`、`/api/experiments/*`；**不能走 `/api/*` 兜底到 agent**；
  P3 未就绪返回 `p3_unavailable` / `p3_topology_unsupported`，不造假。
- 「流量」页签：单流速率 **1–10 Mbps（默认 5）**、并发流数
  **1–30（默认 10）**、启动/停止、活跃流数量、运行时长、错误；
  未 `p3_ready` 时禁用并显示原因。`/api/p3/validate` 检查 h1/h4 MAC、
  全部 10 Mbps、h1↔h4 0% 丢包、P3 topology.ready 与
  `default_flows_installed==4*N`；`/api/traffic/start` 失败返回 409
  `p3_topology_unsupported`，但手动 apply 与 ping/UDP 仍可用。
- 启动时把参数转成内联 trace（N 条流 t=0、固定速率、长时长，
  全部使用测试页签当前源/目，默认 h1→h4）交给引擎，
  保证“并发 N 条、每条 R Mbps”的精确语义；运行中改参数只提示
  「参数已修改，请点击【重新启动】生效」，重启时先 stop 等 active=0 再 start。
- 参数生效后立即触发拓扑与指标刷新；P3 统计约 2s 周期后颜色/折线更新。
  trace 的 `duration_s` 必须 ≤65530（OpenFlow hard_timeout 为 uint16），
  T27 用 60000；Flask 对超限 trace 返回 400 `invalid_trace_duration`。
  图表在未压测时显示空态、不轮询/滚动；空闲 tooltip 不显示 0%。
- 算法切换：SPF/MST/Custom；只影响之后的新流；失败保留旧策略。

### 15.4 利用率与图表（T29 / T30 / T31）

- 链路 `utilization`（百分比，可 >100）四段：
  `[0,40)` 绿 / `[40,80)` 黄 / `[80,100]` 红 / `>100` 紫 + 虚线 +「超卖」；
  线宽 2.2 / 3.2 / 4.6 / 4.6；≥80 呼吸约 2Hz。
- 配色：主题 A `#7EB89E/#E2C698/#CC8898/#987EBC`；
  主题 B `#96B888/#E8C88C/#D88C84/#A490BC`。
- 节点告警优先用 utilization >80；无 utilization 回退速率告警。
- 数据优先级：编辑模式 > ping FX > 静态琥珀路径 > utilization > 速率回退；
  回退时标注「无利用率数据」，不估算。
- 本地 `static/vendor/echarts.min.js`；轮询 `/api/metrics/history?limit=60`，
  双折线 max/avg；固定窗口、隐藏页暂停、空态/错误明确。
- 点击交换机 → `/api/flows/<dpid>` 流表；点击边 → Popover：
  端点/端口、bw/delay/loss、静态权重（P3 固定 1.0）、RX/TX、利用率。

### 15.5 路径卡与拓扑库（T16R / T22 / T9C）

- 路径卡保留 BFS/DFS、计算/应用/清除、双向；计算/应用后整条路径静态
  琥珀色；**不再显示去/回程方向箭头**（T16R），双向只影响 apply/clear；
  `clearPath()` 清空静态层。
- `topology_specs/` 新增 `p3_grid4x4.json`、`p3_dumbbell.json`、
  `p3_funnel_single_sink.json`（全部 10 Mbps，h1..h4 与 P3 一致）；
  拓扑库显示「P3 压测可用/不可用（原因）」静态预检徽标。
- 后端 `/api/specs` 等语义不变：列表跳过坏文件；载入拒绝路径穿越；
  保存用 `O_CREAT|O_EXCL` 生成 `custom_*.json`，**绝不覆盖**已有文件。
- active spec 只在 Mininet 重建成功后切换；失败/回滚不改 active；
  reset 只移动 active 指针，不写库文件。
- 前端拓扑库卡常驻显示来源路径、保存目录、`saved_to`。

### 15.6 宿主机访问与防缓存（T2）

- `config.HOST` 默认 `0.0.0.0`；`app.py --host` 跟随；`start_all.py --host`
  传给 Flask。
- `start_all.py` 探测局域网 IP，打印
  `✅ 环境已就绪，请在宿主机浏览器访问 http://<IP>:8000`；
  提示 NAT 端口转发与防火墙放行。
- 前端全部相对路径，无写死 localhost，无 WebSocket；Flask 是唯一入口，
  同源代理到 Ryu/agent，避开 CORS。
- 防缓存：API `no-store`；静态资源带版本号；改前端普通刷新即可生效。

### 15.7 边界

- 前端不实现复合权重 / SPF / MST / Custom 的权威计算；由 P3 负责。
- 复制进 `backend/p3_traffic/` 的只有流量引擎；不改 P3 算法/控制器。
- 旧页面 `mininet-topo-v2.html` / `serve.py` 在 P3 模式停用，仅历史参考。
- 保留流体背景、毛玻璃、微交互、视差；不以删视觉换性能。
- 不做 Mock 回退；Ryu/agent/P3/engine 离线明确报错。
- 不修改 `/home/lab/project2` 与 `/home/lab/project3`。
- 不修改 `/home/lab/project2/` 归档。
- DeepSeek key 只从 `DEEPSEEK_API_KEY` 读取，不进前端/日志/响应。
