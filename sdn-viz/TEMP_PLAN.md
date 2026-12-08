# 临时计划：Project 3 流量工程 UI 重构（2026-11-09，2026-11-20 P3 整合重排）

> 状态：T0–T9C、T16、T16R、T21–T35 已验收（2026-11-24）；T20 收尾待做。
> 2026-11-23：T35 修订为「局限性分析」（CUSTOM 贪心陷阱），funnel 录制 UI 移除、后端保留。
> 用户确认前不开始下一项。
> 2026-11-20 重排：Project 3 已完成，依据
> `SDN_VIZ_ENGINE_INTEGRATION_PROMPT.md` 把剩余任务改为
> 「引擎迁移 → 拓扑/安全 → 实时面板 → 实验场景 → 收尾」五阶段。
> 本节任务表同步写入 `PLAN.md` §14/§15 长期归档。T20 完成后本文件可删除。
>
> 依据：用户 2026-11-09 `UI_UPGRADE_PROMPT.md` +
> 2026-11-20 `SDN_VIZ_ENGINE_INTEGRATION_PROMPT.md`。
> 约束：真实 Ryu/Mininet/P3 数据，不做 Mock 回退；不修改
> `/home/lab/project2/` 与 P3 控制器算法；DeepSeek key 只从
> `DEEPSEEK_API_KEY` 读取。

## 1. 这次变化了什么

旧版计划围绕「Ping 演示 + 模式切换 + 底部控制坞」；最新 UI 文件改为
**Project 3 流量工程监控大屏**：

- 核心功能变为：随机流量压测、算法切换（SPF / MST / Custom）、
  链路利用率四段配色（含 >100% 超卖）、实时利用率折线图；
- **删除 Ping 演示与模式切换**，只保留简单 ping 做连通性检查；
- 所有控制台进入**左侧毛玻璃边栏**，不再有底部控制坞；
- 拖拽交互要能帮助观察拓扑连接关系（原稿写的是「重新启用 vis 物理引擎，
  静止 2 秒后自动关闭」；2026-11-10 用户实测反馈弹簧会把邻居吸成一团，
  已改为**不使用物理引擎的有界跟随**，见 T5）；
- 增加宿主机浏览器访问与前端防缓存要求。

用户补充确认：

- **不 Mock**：Ryu/P3 后端离线时明确报错，不生成假数据；
- 折线图用**本地 vendor 的 ECharts**；
- **PingAll / UDP 单向 / BFS-DFS 路径卡保留**，只移除 Ping 演示动画与模式切换。

## 2. 已确认决策

| 项目 | 决策 |
|---|---|
| 页面主轴 | 流量压测 + 算法切换 + 利用率可视化；Ping 只做连通性检查 |
| 模式切换 | 删除顶部「实时流量 / Ping 演示」开关与 `#demoCard` |
| 旧测试 | 单次 Ping、持续 Ping、PingAll、UDP 单向、BFS/DFS 路径卡保留 |
| Ping 动画 | 删除去/回程虚线动画、光点、`S.ping` 动画层；路径卡只保留静态琥珀色 |
| 控制台 | 全部进左侧栏；删除 `#dock` 及其定位/收起逻辑 |
| 拖拽交互 | **不用物理引擎**（用户 2026-11-10 否决弹簧方案）：被拖节点跟手，一跳邻居按 20% 位移跟随（封顶 36px），松手 260ms 回位；拖动时其余节点压暗、相邻边加粗 |
| P3 整合 | P3 控制器（:8080 / OFP 6653）负责算法、流表、利用率；流量引擎复制进 `backend/p3_traffic/`，由 agent 嵌入（:8090）；P2 `topo_discovery.py` 退役 |
| 默认拓扑 | `start_all.py` 默认 `topology_specs/p3_grid4x4.json`；random20/grid20 仍可 `--spec` 选择 |
| 旧页面 | `mininet-topo.html` / `mininet-topo-v2.html` / `serve.py` 保留文件但标记停用，新工作台为唯一支持入口 |
| T16 修订 | 保留静态琥珀色路径、删除去/回程 `ov:` 方向箭头；双向复选框只影响 apply/clear |
| 利用率 | `utilization`：`≤0.05%` 空闲灰（空载噪声按 0）、`(0.05,40)` 绿、`[40,80)` 黄、`[80,100]` 红、`>100` 紫 + 虚线 + 「超卖」；配色见 §4.5 |
| 高负载告警 | 利用率 >80%（或超卖）时链路呼吸、节点图标告警；用批量样式/CSS，不用 canvas `shadowBlur` |
| 图表 | 本地 `static/vendor/echarts.min.js`；双折线：最大利用率 / 平均利用率 |
| 实验回放 | P3 预置 heavy/light/dumbbell + **本机实时采集保存**；两栏只允许同一拓扑 + 同一 trace 的历史数据，显式标注「历史回放，非实时」 |
| 离线策略 | 不 Mock；`/api/traffic/*`、`/api/algo/switch`、`/api/metrics/history` 缺失时明确报错 |
| 宿主机访问 | Flask 默认 `0.0.0.0`；`start_all.py` 打印局域网 IP；保留 `--host 127.0.0.1` |
| 防缓存 | API 继续 `no-store`；静态资源加版本号/时间戳，避免每次强刷 |
| 动态视觉 | 保留流体背景、毛玻璃、微交互、视差；不以删视觉换性能 |
| 拓扑文件 | 保留上一轮要求：新拓扑另存 `custom_*.json`，绝不覆盖，前端可选并标注路径 |

## 3. 任务表（一次一项，完成即更新状态）

| # | 任务 | 状态 | 依赖 |
|---|---|---|---|
| T0 | 文档重排：本文件 + `PLAN.md` 同步到新 UI 方向 | ✅ 完成 2026-11-09 | — |
| T1 | 测试拓扑：新增 `random20.json`、修复 `grid20.json`、默认 spec 切换 | ✅ 完成 2026-11-09（用户验收） | — |
| T2 | 宿主机访问 + 防缓存：`0.0.0.0`、局域网 IP 打印、静态资源版本号 | ✅ 完成 2026-11-10（用户验收） | — |
| T3 | 左侧栏重构：删除 `#dock`，状态/压测/算法/测试/路径/详情/终端全部入栏；功能区标签切换 + 宽度可拖拽 | ✅ 完成 2026-11-10（用户验收） | T0 |
| T4 | 删除 Ping 演示与模式切换：移除 `#demoCard`、动画层、`setMode` 分支 | ✅ 完成 2026-11-10（用户验收） | T3 |
| T5 | 拖拽交互（有界跟随）：关物理、被拖节点跟手 + 一跳邻居 20% 跟随（封顶 36px）+ 松手 260ms 回位 + 拖动/选中时轻微虚化 | ✅ 完成 2026-11-10（用户验收） | T3 |
| T6 | 删除全局物理入口 + 编辑器一次性散开布局：删 `forceLayout()`/`#layoutForce`/bridge 出口；编辑器改为纯计算 FR 布局 | ✅ 完成 2026-11-11（用户验收） | T5 |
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

> 合并/前移说明：原 T17、T18 并入 **T16**；T16 完成后用户要求新增 **T16R**
> 去掉方向箭头。原 T10 接口契约并入 T24；T11/T12/T13/T14/T15 分别并入
> T27/T28/T29/T30/T31。P3 未就绪时所有新接口必须返回明确错误，
> **不做 Mock 兜底、不伪造利用率/流量/历史回放数据**。

## 4. 逐项范围与验收

### T0 文档重排

- 新建本文件；把 `PLAN.md` 的项目目标、架构、页面、API、风险、任务表同步到
  新 UI 方向；删除与「Ping 演示 / 模式切换 / 底部坞」冲突的旧描述。
- 验收：两份文档一致，任务表可勾选；未改代码。

### T1 测试拓扑

- `topology_specs/random20.json`：P2 默认种子 20261020，16 交换机、
  21 条交换机链路、4 主机；
- 修复 `topology_specs/grid20.json`：s1–s16，24 条交换机链路 + 4 条主机链路；
- `config.DEFAULT_SPEC_PATH` 与 `start_all.py --spec` 默认切到 random20。
- 验收：两文件通过 `normalize_spec`；数量分别为 16/4/25 与 16/4/28；
  `start_all.py --spec ...` 可启动。

### T2 宿主机访问 + 防缓存

- `config.HOST` 默认 `0.0.0.0`；`app.py --host` 跟随；`start_all.py --host`
  传给 Flask；
- `detect_lan_ip()`：`ip route get` → UDP socket → `gethostbyname`；
- 就绪打印 `✅ 环境已就绪，请在宿主机浏览器访问 http://<IP>:8000`，
  提示 NAT 端口转发与 ufw/firewalld；
- 静态资源引用加版本号（`?v=<mtime/hash>`）或 Flask 侧 `no-store`；
- 验收：宿主机 Chrome/Edge 可访问；改前端后普通刷新即可生效；
  `--host 127.0.0.1` 时仅本机可访问。

### T3 左侧栏重构

- 删除 `#dock`，把以下卡片迁入 `#sidebar`（保留全部旧 id）：
  状态、拓扑库、实时吞吐/图例、流量压测、算法切换、主机测试、路径、
  节点/链路详情、运行终端；
- **功能区切换**（用户 2026-11-10 追加）：侧栏顶部一条分段标签
  「概览 / 测试 / 路径 / 终端」，只渲染当前功能区的控制框；
  选择存 `localStorage.sdnviz.sideTab`；终端有新输出而当前不在终端页时，
  「终端」标签右上角点提示圆点，切过去自动清除；
- **宽度可调**（用户 2026-11-10 追加）：侧栏与画布之间 8px 拖拽条，
  260–620px（且至少给画布留约 560px），双击或聚焦后按 `Home` 复位 344px，
  `←/→` 每次 16px；宽度存 `localStorage.sdnviz.sidebarW`；
  拖拽期间同步 `network.setSize()` 并临时跳过自动 `fit`，不重置用户缩放；
  ≤980px 抽屉模式隐藏拖拽条；
- 动画层/检查器/边弹窗继续留在 `#stage`；
- 编辑器打开时隐藏测试/压测/算法/路径卡，对应功能区显示「已隐藏」说明；
- 验收：画布无遮挡、按钮全可点、移动端不溢出、首屏 fit 正常；
  四个标签互斥显示、刷新后保持上次选择；拖拽条能改宽度、刷新后保持、
  双击复位，画布不留白。

### T4 删除 Ping 演示与模式切换

- 删除顶部模式开关、`body.mode-ping`、`#demoCard`、`enterPing/leavePing`、
  `startAnimation/pingTick/stopPingAnimation`、去/回程 overlay 与光点；
- 保留单次/持续 Ping、PingAll、UDP、路径卡；它们只发真实请求、写终端、
  靠流表着色；
- 验收：页面无「Ping 演示」痕迹；旧测试全部可用；画布零 Ping 动画。

**实际改动（2026-11-10）**：

- HTML：删除 `.mode-switch`（含 `#modeGlider`）、`#pingReplay`/`.term-controls`、
  `#pingLayer/#pingDot`、吞吐卡上的「已冻结」徽标；图例「去程 · 光点沿边滚动 /
  回程 · 沿原路返回」改为「去程路径 / 回程路径」，侧栏「当前模式」改为「采样说明」。
- CSS：删除 `.mode-switch*`、`.mode-glider`、`body.mode-ping *`、`.ping-layer`、
  `.ping-dot`、`.node-pulse`/`@keyframes node-pulse`、`.term-controls`、
  `.term-replay`、`.frozen-badge`、图例光点覆盖（回到虚线 swatch）、
  `.ping-dot` 的 reduced-motion 行、`body.is-editing .mode-switch`；
  并在 `tokens.css` 删除随之无用的 `--glider`。`.top-actions` 补
  `margin-left: auto`，模式开关删除后顶栏按钮仍靠右。
- JS：删除 `S.mode` 与全部分支、`enterPing/leavePing/setMode/moveGlider/
  updateChrome`、`startAnimation/pingTick`、`buildTimeline/firePingEvent/
  logHop/updateDot/pulseNode/stopPingAnimation`、`#pingReplay` 监听、
  `setDragLock`、`HOP/FLASH/HOLD`；`S.test.pingWanted` 取代动画的 loop 标志，
  中止持续 Ping 仍会真正删除 job；`resetChromeText()` 负责退出编辑时复位文案。
- 静态路径叠加保留（`S.ping.active/shown/visible/path/pathNodes/pathLinks`），
  只由 `/paths/compute` 数据驱动，不随「演示」播放；T16/T17 再改为琥珀色。
- 验证：`node --check` 两个 JS 通过；HTML id 与 JS 引用交叉检查无缺失/重复；
  CSS 括号平衡；headless Firefox 探针确认无 `.mode-switch`/`#pingLayer`/
  `#pingDot`/`#pingReplay`/`.ping-dot`/`.node-pulse`，`body` 无 `mode-ping`；
  单次 Ping h1→h4 真实返回 4/4、终端 3 行、MutationObserver 期间新增动画节点 0；
  路径卡计算仍返回 `h1 → s13 → s6 → s1 → s4 → h4`；单测 88 项全绿。

### T5 拖拽交互（有界跟随）

**目标**：拖动的意义是「把某个节点抽出来，看清它和邻居的连接」，不是模拟弹簧。
因此**不使用 vis 物理引擎**：物理会把相邻节点互相拉扯、聚成一团，越拖越难看。

- 被拖节点**完全跟手**；
- 一跳邻居按拖动位移的 **20%** 平移，单方向位移封顶 **36 px**——既能看到
  「谁和它相连」，又不会被拉走成一片；
- 松手后邻居 **260ms** 缓动回拖前位置（easeOutCubic），被拖节点留在落点并持久化；
- 非邻居节点在任何阶段都不动；
- 拖动期间进入聚焦态：被拖节点及其一跳邻居保持高亮，其余节点压暗到
  0.18、连线淡出；被拖节点的相邻边加粗（≥2.6）并提亮；
- 网络初始化即 `physics: { enabled: false }`，全程无物理计算、无 stabilization；
- 位置写入 `localStorage.sdnviz.live.positions`，刷新沿用；
  「重置布局」清空覆盖坐标、回到 spec 的 `x/y`。

**实际改动（2026-11-10，`static/js/app.js`）**

- 删除上一版物理实现：`PHYSICS_IDLE_MS`、`wakePhysics` / `sleepPhysics` /
  `schedulePhysicsSleep` / `stopPhysicsTimer` / `physicsEdgeLengths` /
  `clearPhysicsEdgeLengths`，以及 `S.layout.physicsOn` / `physicsTimer`。
- `S.drag = {focused, homes, start, dragIds, raf}`；新增
  `beginDragTug` / `dragTug` / `endDragTug` / `stopDragTug(restore)` /
  `cancelTugAnim` / `pinDragNodes`，常量 `TUG_RATIO=0.2`、`TUG_MAX=36`、
  `TUG_BACK_MS=260`。
- **vis 固定节点不能拖动**：`onDragStart` 先 emit `dragStart` 事件、再读
  `node.options.fixed.x` 存进 `xFixed`，`onDrag` 只移动 `xFixed===false` 的节点。
  所以 `beginDragTug` 必须**先在被拖节点上 `fixed:false`**，`endDragTug` /
  `stopDragTug` 再用落点坐标 `fixed:true` 钉回去。（首版漏了这步，拖不动的根因。）
- 事件接线：`dragStart` → `beginDragTug`；`dragging` → `dragTug`；
  `dragEnd` → 记录坐标 + 钉住 + `endDragTug`（编辑器模式仍走 `EDITOR` 分支）。
- 聚焦：`focusInfo()` 读取 `S.drag.focused`；`styleForNode` 把被拖节点及其
  邻居算作 active；`styleForEdge` 对相邻边加粗提亮。
- 生命周期：`applyTopology`（拓扑变化）、`enterEditor`、`forceLayout`
  都会先 `stopDragTug(...)`，避免残留下半截偏移或旧邻居位置。
- `resetLayout` 开头显式 `physics:{enabled:false}`，保证不会被历史状态打开。
- 顺带修复 `backend/topology_service.py`：交换机↔交换机链路未被 Ryu 发现时
  `port_a` 未赋值导致 `UnboundLocalError`（`/api/topology` 500）；现沿用 spec 端口。

**验证（2026-11-10，真实 Ryu/Flask + headless Firefox W3C Actions 真实鼠标拖拽）**

- 按住 s13 拖 120×80 px：s13 (300,450) → (436,541)，完全跟手；
  邻居 s6 (877,564) → (903,581)、h1 (215,450) → (241,467)，正好是 20%
  （+26/+17）；非邻居 s1 / s2 / s4 坐标完全不变。
- 拖动中样式：`s13/s6/h1` opacity 1，`s1` 0.18；s13 相邻边宽度提升；
  截图 `tug_drag_shot.png` 确认「一条主干亮、背景网淡出」。
- 松手瞬间邻居仍在偏移位置（`raf:true`），500ms 后 s6 回到 (877,564)、
  h1 回到 (215,450)，s13 停在 (436,541) 并写入
  `localStorage.sdnviz.live.positions = {"s13":{"x":436,"y":541}}`。
- 刷新后 s13 仍在落点、邻居在 home 位置；「重置布局」后 spec 坐标恢复、
  localStorage 为 null、拖拽状态清空。
- `node --check static/js/app.js` / `editor.js` 通过；单测 88 项全绿。
- 无连续物理重绘，空闲重绘次数仍为 0；**真机手感需用户复核**。

**用户复核后的两处修正（2026-11-10 第二轮）**

1. **压暗过重**：非聚焦节点 opacity `0.18 → 0.55`，非聚焦边
   `edgeDim` 透明度 `.07 → .13`（普通边 `.17/.20`），标签 `.42 → .58`。
   现在只是「轻微虚化」，选中一个节点仍能看清整张背景网。
   实测（headless Firefox，点选 s13）：s1 opacity 0.55，
   非邻接边 `rgba(76,83,95,.13)`、邻接边 `.20`。
2. **编辑模式下节点拖不动（真实 bug）**：编辑器里节点建出来也是 `fixed:true`，
   `dragStart` 的 editor 分支只调 `EDITOR.dragStartHandler`，没有解钉，
   vis 于是完全不移动节点。现改为 editor 分支同样先
   `nodes.update([{id, fixed:false}])`，`dragEnd` 再按落点 `fixed:true` 钉回。
   实测：编辑模式拖 s13 → (391,509)，`__editor.draft.switches[s13]` 同步
   `{x:391,y:509}`，「未保存」标记出现（撤销栈正常入栈）。
   注：探针首轮选中 s6 失败，是因为 s6 在编辑器右侧属性面板**后面**，
   指针被面板挡住——不是拖动失效；换到画布空白区可见的 s13 后正常。

### T6 删除全局物理入口 + 编辑器一次性散开布局

> 用户 2026-11-11 确认方案：侧栏的力导向按钮直接删；编辑器保留这个能力，
> 但必须是**纯计算**，不得用 `network.setOptions({physics:true})`。

**实际改动（2026-11-11）**

- `static/js/app.js`：删除 `forceLayout()`（含 `physics.enabled:true`、
  `stabilizationIterationsDone`、3s 兜底冻结）、`#layoutForce` 监听、
  `__editorBridge.forceLayout` / `__demo.forceLayout` 出口、
  `S.layout.forcing` 字段与 `dragEnd` 里的 `if (S.layout.forcing) return;`。
  `resetLayout()` 里的防御性 `setOptions({physics:false})` 也删掉——
  全仓现在**只剩网络初始化处的一处 `physics:{enabled:false}`**，
  没有任何 `setOptions` 调用（`grep -c setOptions static/js/app.js` = 0）。
- `static/index.html`：删除侧栏 `#layoutForce`；编辑器按钮文案改为
  「一键散开布局（一次性计算）」，title 注明「纯前端一次性计算，不挂物理引擎」。
- `static/js/editor.js`：`forceLayoutDraft()`（走 bridge → vis 物理）替换为
  `spreadLayoutDraft()`：
  - 纯前端 Fruchterman–Reingold：O(n²) 斥力（64 节点上限，≈130 万次运算）+
    链路弹簧引力 + **向心引力**（不加会把稀疏图拉成细长蛇形并甩出画布）+
    位移限幅与线性降温；迭代 400/280/180 轮（按节点数分档）；
  - 初始位置沿用草稿坐标，缺失或全部重合时按圆周铺开；
  - 算完等比缩放（900×720，`scale` 上限 3）并居中到 (500,400)，
    **直接写草稿 `x/y` → `commit()` → 一次重绘 → `network.fit()`**；
    不调用 `setOptions({physics})`、不调 `stabilize()`、无 rAF 循环。
- `CLAUDE.md` §0.7 自由布局段落同步改写。

**验证（2026-11-11，Flask-only + headless Firefox；Ryu/agent 未启动）**

- DOM：`#layoutForce` 不存在；`typeof __demo.forceLayout` / 
  `__editorBridge.forceLayout` 均为 `undefined`；按钮文案
  「一键散开布局（一次性计算）」。
- 点击前 `network.physics.options.enabled === false`；给 `network.setOptions`
  打桩记录，**点击期间调用次数 0**（`setOpts: []`）——没有任何一次打开物理。
- 20/20 节点坐标变化；草稿写回与画布 `getPositions` 逐一一致
  （`canvas_mismatch: []`，说明就是写坐标还原，不是物理漂移）；
  1.5s 后坐标零漂移（`drift_after_1_5s: []`）；「未保存」标记出现（可撤销）。
- 布局结果：节点最小间距 59px（主机与其接入交换机），整体落在
  900×720 画幅内并自动 fit；截图确认没有重叠堆叠。
- `node --check` 两个 JS 通过；单测 88 项全绿。
- 注：验证时只临时起了 Flask（Ryu/agent 离线，页面显示「Ryu 离线」），
  验证后已停止；未使用 `start_all.py`。

### T6A 模板按数量生成（用户 2026-11-11 追加）

用户原话：「需要可以在控制台设置主机和交换机数量再选定模板后生成对应拓扑。
现在的模板生成是固定主机和交换机数量的，很不方便。」

**改动**

- `static/js/editor.js`：`buildTemplate(kind)` → `buildTemplate(kind, nSwitches, nHosts)`。
  - Grid：`cols = min(ceil(sqrt(nSwitches)), nSwitches)`，行列按需自适应，
    `gapX/gapY` 随规模收缩，保证不越出 900×720 画幅；
  - Ring：半径 `150 + min(n,16)*13`，圆心 (560,360)；
  - Star：中心 + `nSwitches-1` 个叶子，`leafRad = min(300, 70+leaves*26)`；
  - Line：`gap = min(200, 1080/(n-1))`，从 x=160,y=360 起排。
  - 主机按 `i % swCount` **轮流**挂到各交换机下，每台交换机外挂角度
    按该交换机名下主机数均分（`a = π/2 + (nth-(m-1)/2)*0.55`），
    偏移 86×66，避免叠在交换机图标上；
  - 端口仍由 `assignPorts(spec)` 统一补齐；spec 名
    `template-<kind>-<n>s<n>h`。
- `templateCounts()`：两个输入各夹到 1–63；两者相加大于 64 时压缩主机数
  （`nHosts = max(1, 64-nSwitches)`）并把修正后的值写回输入框。
- `static/index.html`：模板块改为
  `[模板下拉] 交换机[n] 主机[n] [生成]`，并注明「交换机 + 主机总数不超过 64；
  主机按顺序平均挂到各交换机下」。
- `static/css/editor.css`：新增 `.editor-num` 紧凑输入样式。

**验证（2026-11-11，真实运行中的 random20 + headless Firefox）**

| 输入 | 结果 |
|---|---|
| Grid 9×9 | 9 交换机 / 9 主机 / 20 链路 |
| Grid 4×3 | 4/3/6 |
| Ring 7×7 | 7/7/14 |
| Star 1×1 | 1/1/1 |
| Star 5×10 | 5/10/14 |
| Line 12×8 | 12/8/19 |
| Grid 40×24 | 40/24/91 |

- 全部用例：节点名唯一、每条链路两端端口都已分配、**每台主机度数恰好 1**
  （`badHosts: []`）、`window.__editor.errors` 为空；
- 输入 50 交换机 + 50 主机 → 自动夹到 **50 / 14**，输入框同步回写；
- 40/24 草稿送 `POST /api/spec/validate` → `ok:true`（服务端规范化通过）。

### T6C 编辑器双框合并为单窗口（用户 2026-11-11 反馈）

用户原话：「现在拓扑编辑页面有两个控制框（右侧和上面）。1.他们都不能挪动，
会当这观察画布 2.他们之间有点重叠，影响观感。」随后确认方案：**合并成一个窗口**，
顶部控制栏并入右侧；右侧用按钮切换三个模块（手绘生成 / 模型生成 / AI 生成）；
要折叠并记忆位置与状态。

**结构**

- `static/index.html`：删除 `#editorBar`，把工具行、提示、撤销/重做/校验/应用
  全部并入 `#editorPanel`。新面板自上而下：
  1. 标题栏 `#editorPanelHead`（草稿名 + 未保存徽标 + 折叠 `#editorCollapse` + 退出 `#editorClose`），
     整个标题栏即拖动手柄；
  2. 常驻工具行（5 个 `[data-tool]` 按钮 + `#editorHint`）；
  3. 常驻信息（`#edName` / `#edStats` / `#edErrors` / `#edNote`）；
  4. 三页签 `手动生成 #edPaneManual` / `模型生成 #edPaneModel` / `AI 生成 #edPaneAi`；
  5. 底部操作（撤销 / 重做 / 校验 / 应用至 Mininet）。
- 模块划分（按用户选择）：手绘 = 节点属性 + 布局 + 草稿文件；模型 = 模板与数量；
  AI = DeepSeek。工具行与撤销/校验/应用常驻，不占页签。
- `static/css/editor.css`：面板改为 flex 纵向布局（`overflow:hidden`），滚动只发生在
  页签内部；删除全部 `.editor-bar*` 规则；新增页签、折叠 `.is-collapsed`、
  拖动 `.is-dragging`（z-index 20）、`[hidden]` 兜底加入 `.editor-tab-pane[hidden]`。
  窄屏（≤860px）仍是贴底抽屉，用 `!important` 防止宽屏拖动留下的内联坐标穿透。
- `static/js/app.js`：复用现成的 `initPanelDrag` / `placePanel` / `resetPanel`：
  `panelById` 新增 `"editor"`；位置存 `sdnviz.demo.panels.editor`（与 inspector/edge 同一套）；
  新增 `applyPanelPosition()` 并让 `applyStoredPanels()` 调用它——编辑器面板在打开前
  是 `display:none`，量不到尺寸，**必须跳过隐藏面板**，由 `openEditor()` 在显示并渲染后
  再套用记忆坐标；编辑器单独用 860px 断点（`mqEditorMobile` / `panelMobile`），
  不复用 inspector/edge 的 720px。双击标题栏 = 复位。
- `static/js/editor.js`：新增 `sdnviz.editor.chrome = {tab, collapsed}` 记忆页签与折叠；
  `setEditorTab()` / `setEditorCollapsed()` / `applyEditorChrome()`；页签支持点击与
  ←/→ 键盘切换；折叠时把焦点移出被隐藏区域；两处 `#editorBar .editor-tools` 选择器
  改为 `#editorPanel .editor-tools`；`openEditor()` / `exitEditorUI()` 只显隐面板。

**验证（2026-11-11，真实 random20 + headless Firefox）**

- `#editorBar` 已不存在；打开编辑器时画布上只有一个浮窗（`#nodeInspector` /
  `#edgePopover` 在编辑模式下仍隐藏）。默认位置：画布内右侧 16px、顶部 16px、宽 320。
- 页签：手绘 ↔ 模型 ↔ AI 切换后只显示对应页签内容，`aria-selected` 同步，
  `sdnviz.editor.chrome.tab` 落盘；页签高度不同时面板自动重新夹回画布。
- 工具：点「+ 主机」后 `is-active` 转移、提示变为「点击画布空白添加主机」。
- 拖动：标题栏拖 +90/+46 → 内联 `left/top` 与 `sdnviz.demo.panels.editor` 同步，
  受画布边界夹紧；刷新并重新打开编辑器后位置不变。
- 折叠：收起后只剩 260×61 标题条（工具/信息/页签/底部全部隐藏，
  `aria-expanded="false"`、箭头变 ▸），刷新后仍保持折叠；展开后恢复原高度与页签。
- 复位：双击标题栏清空内联坐标并删除 `sdnviz.demo.panels.editor`，回到默认停靠。
- 窄屏 800px：面板变为贴底抽屉（左右各 8px、离底 8px、宽 760），内联坐标已清空、
  提示行隐藏；回到宽屏后恢复默认停靠。
- `node --check` 两个 JS 通过；单测 88 项全绿；编辑器相关 id 全部唯一且存在。

### T7 节点图标与告警态

- 交换机：微芯片/六边形，绑定 `--primary`；主机：极简笔记本，绑定 `--secondary`；
- **图标主色加深一档**（用户 2026-11-09 反馈：现在偏浅，肉眼看吃力）；
  加深的是图标自身的描边/填充，不改 `tokens.css` 里的主题变量；
- 普通/选中/高负载三套或参数化缓存；主题切换后 `resetIcons()`；
- 发光烘焙进 SVG（`feDropShadow`），不用 canvas `shadowBlur`；
- 验收：两类图标明显可区分；选中与 >80% 告警态可见；浅色/深色主题下对比度都够。

**实现（2026-11-11）**

- `iconDataUri(group, state)`，`state` = `normal | selected | alarm`，缓存键含
  状态、主题色与深浅模式；主题切换已走 `resetIcons()` 重建。
- 交换机：六边形封装 + 内 die + 八根引脚 + 中心触点；主机：屏幕 + `>_` +
  梯形键盘底座（二者 SVG 结构完全不同，26px / 19px 下仍可区分）。
- **加深**：`iconTone()` 先在浅色主题把 token 色向深色混合 24%，再按 WCAG
  非文本 3:1 逐步加深；背景取当前 `--bg-base`（主题 A/B 各自不同），
  深色主题保持原色、不足才向白色补光。只作用于图标自身描边/填充，未改
  `tokens.css`。
- 选中：主色改为加深后的 `--path-fwd`，`feDropShadow` 半径 3.6、不透明度 .78，
  外加一圈轮廓（交换机六边形 / 主机圆角框），节点 size ×1.15。
- 告警：链路利用率 `rate×8 ÷ (bw×1e6) > 0.8` 时，两端节点切告警态——红色
  图标 + 右上角 `!` 徽标 + 半径 4.6 的强发光，节点 size ×1.1；草稿编辑模式
  不告警。状态存在 `S.nodeAlarm`，由 `recompute()` 每轮重算。
- 发光仍全部烘焙在 SVG 的 `feDropShadow` 里，项目代码零 `canvas.shadowBlur`。
- 用户 2026-11-11 反馈深色模式拓扑偏暗：深色下节点标签由 `#3a3d44` 改为
  `#e4e7f0`（虚化态 `.62`），空闲边 `.17` → `.34`、高亮边 `.42` → `.64`、
  虚化边 `.13` → `.22`；浅色主题数值不变。

**验证（2026-11-11，真实 random20 + headless Firefox 1440×900）**

- 两类图标 SVG 结构、data URI 均不同；交换机含六边形与引脚，主机含底座与 `>_`。
- 浅色主题 A：交换机描边 `rgb(146,135,161)` 对 `#F4F5F6` 对比度 3.10，
  主机 `rgb(119,141,147)` 对比度 3.20；主题 B：交换机 3.34、主机 3.15；
  深色主题交换机 `rgb(182,169,200)` 对 `#14151A` 对比度 8.25。
- 选中：图标与普通态不同、含轮廓与 3.6 发光，s3 size 29.9（普通 26）。
- 告警：把 `l:s6-s7` 设为 95% 带宽后 `nodeAlarm={s6,s7}`，图标含红色
  `!` 徽标与 4.6 发光；79% 时不告警。截图确认 s6/s7 明显变红。
- `node --check` 两个 JS 通过；单测 88 项全绿。

### T8 伪 3D 景深

- 加深图标 `feDropShadow`（`dy≈4`、`stdDeviation≈5`、不透明度 `.35–.45`）；
- idle 时给画布整体投影，交互开始后移除；
- 监听 `zoom`，按 `getScale()` 分 `<0.75 / 0.75–1.4 / >1.4` 三档，
  仅桶变化时更新主机/交换机相对尺寸，避免每帧重算；
- 验收：有悬浮层次感，拖动/缩放 FPS ≥55；不达标则只保留 SVG 阴影。

**实现（2026-11-11）**

- 图标 SVG 滤镜改为两层 `feDropShadow`：第一层黑色落影
  `dy=3.6 / stdDeviation=4.6 / flood-opacity=.36（深色 .50）`，第二层保留
  原来的彩色发光。两层都烘焙在 data URI 里，vis 每帧只是 `drawImage`。
- **idle 画布投影**：`static/css/stage.css` 给 `#topology canvas` 加
  `drop-shadow(0 14px 22px rgba(30,32,44,.16))`（深色 `0 16px 26px
  rgba(0,0,0,.55)`，含 `[data-dark="true"]` 与 `prefers-color-scheme` 两套）。
  `markCanvasActive()` 在拖动/缩放/悬停时给 `.stage` 加 `.is-interacting`
  并撤掉滤镜，最后一次交互 700ms 后恢复；`transition: filter 240ms`。
- **缩放分桶**：`zoomBucketFor(scale)` 分 `<0.75 / 0.75–1.4 / >1.4` 三档，
  尺寸倍率主机 `[.88, 1, 1.12]`、交换机 `[.95, 1, 1.05]`。`network.on("zoom")`
  只在桶变化时 `recompute(true)`；`recompute()` 开头额外同步一次桶，覆盖
  `fit()` / `moveTo()` 这类不触发 zoom 事件的程序化缩放。

**验证（2026-11-11，真实 random20 + headless Firefox 1440×900）**

- SVG 含 `dy="3.6" stdDeviation="4.6" flood-opacity="0.36"` 落影层。
- idle 时唯一画布（`#topology canvas` 共 1 块）计算样式为
  `drop-shadow(rgba(30,32,44,.16) 0 14px 22px)`；缩放/悬停期间
  `.is-interacting` 为 true、滤镜进入撤销过渡；约 0.9s 后恢复。
- 尺寸分桶：scale .5 → bucket 0，主机 16.72 / 交换机 24.7；
  scale 1 → 19 / 26；scale 2 → bucket 2，主机 21.28 / 交换机 27.3。
- 合成 wheel 能驱动真实 zoom：scale 2 → 1.18 → 0.63，桶 2 → 1 → 0，
  尺寸同步变化。
- 绘制成本（软件渲染同步 `redraw()` 1s）：过滤开启 8.7ms/次、
  交互态 7.81ms/次，均低于 60fps 的 16.7ms 预算（headless 的 rAF 被节流，
  不能直接报 FPS；真机手感待用户复核）。

### T9 主机笔记本图标

- `iconDataUri("host", active)` 改为极简笔记本：圆角屏幕 + 梯形键盘底座 +
  屏幕内 `>_`，描边/发光绑定 `--secondary`；
- 普通/激活两套，按主题签名缓存；主题切换后 `resetIcons()` 重建；
- 验收：主机与交换机图标明显可区分；激活态发光增强。

**实现与验证（2026-11-11）**

- 与 T7 重叠：T7 的图标改造已包含本任务全部内容。主机 SVG = 圆角屏幕
  `rect(13,12,38×30,rx4.5)` + 屏幕内 `>_`（折线 + 光标横线）+ 梯形底座
  `M10 42h44l-3 6H13Z` + 触控板线；描边与发光取 `iconTone(--secondary)`。
- 状态：普通 1.8 发光 / `.4` 不透明度；选中 3.6 / `.78` + 外轮廓；
  告警 4.6 / `.9` + `!` 徽标（选中/告警为 T7 的超集，T9 只要求两套）。
- 缓存键含 group / state / 主色 / 次色 / 路径色 / 深浅主题；
  `applyTheme()` 调 `resetIcons()` 后重绘，主题 A/B 与深色切换均重建。
- 验证（headless Firefox 1440×900，真实 random20）：主机 SVG 五项结构标记
  全部命中，交换机六边形 / 内 die / 8 引脚命中且不含主机标记；节点
  `h1`/`s1` 的 `image` 与函数返回值一致；选中态含 ring 与 3.6/`.78`；
  点击 `#themeToggle`、`#darkToggle` 后主机图标 data URI 均变化；
  笔记本与六边形芯片的 SVG 结构完全可区分、选中态光环明显。
- `node --check` 所有前端 JS 通过；单测 88 项全绿。
- 本轮无代码改动（T7 已实现），仅按 T9 验收口径复核。
- 2026-11-11 用户验收通过。

### T9A DeepSeek API key 配置与自检（用户 2026-11-10 追加，T10 前完成）

目标：在不把 key 写进仓库/日志/响应的前提下，让「配置 key → 面板可用」这条路可靠、
可自检。

- key **只从环境变量** `DEEPSEEK_API_KEY` 读取（沿用 `config.py` 现状）；不新增
  `.env`、配置文件或前端输入框，不写进 localStorage / localStorage、不落盘；
- 可选环境变量：`DEEPSEEK_MODEL`（默认 `deepseek-chat`）、`DEEPSEEK_BASE`
  （默认 `https://api.deepseek.com`）、`DEEPSEEK_TIMEOUT`；
- `GET /api/ai/status` 返回 `{configured, model, base}`，**不返回 key 和其片段**；
- 启动自检：Flask / `start_all.py` 启动日志打印「AI：已配置（model）/ 未配置」，
  只打印布尔与模型名；
- 编辑器 AI 面板：未配置时「生成草稿」禁用并显示配置方法
  （`DEEPSEEK_API_KEY=... .venv/bin/python start_all.py`）；配置后自动恢复可用；
- 前端 `#aiStatus` 显示当前状态；任何错误只显示上游 `message`，不回显请求头；
- 验收：未配置时 `/api/ai/status` 为 `configured:false`、按钮禁用且有说明；
  设置环境变量重启 Flask 后 `configured:true`；全仓 grep 无 key 字样、
  `run/*.log` 与响应体都不含 key。

**实现与验证（2026-11-12）**

- `config.ai_summary()`：只返回「已配置（model=…）」或「未配置…」，不拼接
  key、base 或任何片段；`app.py main()` 与 `start_all.py main()` 启动时各打印
  一行（Flask 的那行写进 `run/flask.log`，start_all 的那行进控制台）。
- `/api/ai/status` 维持 `{configured, model, base}` 三个键；新增单测断言
  键集合精确、响应体不含 `sk-…` 与 `api_key`。
- 前端：新增常驻 `#aiConfigHint`，仅在未配置时显示
  `DEEPSEEK_API_KEY=sk-... .venv/bin/python start_all.py`；`#aiGenerate`
  在「检查中 / 未配置 / 生成中」都禁用。切到 AI 页签会重新拉一次状态
  （3 秒节流），未配置时点「生成草稿」也会强制重查，配置好后无需退出编辑器。
- 验证：单测 **91 项全绿**（新增 3 项）；`node --check` 全部 JS 通过；
  真实配置态 `/api/ai/status` 返回 `configured:true`、`model=deepseek-chat`；
  临时起未配置 Flask（8001）与配置态 Flask（8002）分别确认按钮禁用/可用、
  提示显隐、启动日志为「AI：未配置…」/「AI：已配置（model=deepseek-chat）」；
  页面 DOM 与 localStorage 中无 `sk-` 真 key 模式；
  `grep -rE 'sk-[A-Za-z0-9_-]{20,}'` 仓库与 `run/*.log` 均无命中。
- 钥匙环持久化（用户侧，不在仓库内）：`~/.bashrc` 通过
  `python3.10 -m keyring get` 读取，新终端 `DEEPSEEK_API_KEY` 长度 35，
  无需重复导出。

### T9B 自然语言生成拓扑（用户 2026-11-10 追加，T10 前完成）

目标：把现有编辑器 AI 面板做成完整闭环——自然语言 → 规范化 spec → 草稿 → 手工微调
→ 应用至 Mininet，全程不自动应用、不伪造结果。

- 前端：编辑器「AI 生成（DeepSeek）」面板 `#aiPrompt` / `#aiGenerate` / `#aiStatus`；
  生成中显示进行中状态并禁用按钮，失败显示 422 `ai_invalid_topology` 的中文原因；
- 后端：`POST /api/ai/topology` 只生成草稿；结果必须通过 `normalize_spec`
  （≤64 节点 / ≤256 链路、必须连通、主机度为 1、端口与 dpid 补齐）；
  首次不合法时带着错误让模型自修一次，仍失败返回 422；
- 生成成功：载入编辑器草稿（可撤销、可继续编辑），画布左上角显示
  「草稿编辑 · 未应用」，**不自动调用 `/api/topology/apply`**；
- 主机/交换机数量、链路带宽/延迟/丢包在生成后可在属性面板继续改；
- 验收：真实 DeepSeek 调用生成 3×3 网格、环形等示例并通过校验；
  生成后能撤销、能编辑、能保存（T9C）与应用于 Mininet；
  无 key 时按钮禁用并提示，不出现本地规则兜底或假拓扑。

**实现与验证（2026-11-12）**

- 后端 `backend/ai_service.py`：`generate()` 携带 Bearer key 调
  `https://api.deepseek.com/chat/completions`（`deepseek-chat`，
  `response_format=json_object`，30s 超时）；结果必须过 `normalize_spec`，
  首次不合法带错误重试一次，仍失败返回 422 `ai_invalid_topology`；
  未配置 key 返回 503，无本地规则兜底。
- 真实调用（非 mock）：
  - 环形 prompt → HTTP 200 / `source:deepseek` / `repaired:false` /
    `ring3_2hosts` / 3 交换机 + 6 主机 + 9 链路 / 1637 tokens；
  - 3×3 网格 prompt（WebDriver 走完整页面流程）→ 9 交换机 + 9 主机 + 21 链路，
    状态「已生成草稿（未应用） · 2266 tokens」，徽标「编辑草稿 · 未应用」，
    `__editor.errors` 为空；草稿已写入 `localStorage.sdnviz.editor.draft`；
  - 撤销回到生成前 16/4/25，重做恢复 9/9/21；选中 h1 改 X 200→217 无校验错误；
  - Resource Timing 只有 `/api/ai/topology`，**没有** `/api/topology/apply`。
- 失败路径单测：模型两次都返回空拓扑 → `post.call_count == 2`、
  422 `ai_invalid_topology`、响应体不含 key。
- 说明：T9B 只生成草稿；「保存为 `custom_*.json`」属于 T9C，
  本轮未对正在运行的 Mininet 执行重建。

### T9C 拓扑文件库（原 T19 前移，T10 前完成）

目标：在网页上直接浏览、新增、删除拓扑文件库，并把库内文件应用到 Mininet；
完整展示文件库路径。**任何操作都不覆盖已有文件**，active 只在重建成功后切换。

**实现（2026-11-12）**

- 后端 `backend/topology_service.py`：
  - `baseline_path`（启动基线，不可变）与 `active_path`（当前 `/api/spec`，
    仅内存）解耦；`spec_path` 保留为 active 的兼容别名。
  - `list_specs()` 用 `os.scandir` 跳过目录、符号链接、隐藏文件与非 `.json`；
    每个文件独立 try/except，坏文件标 `valid:false` 与中文原因，不影响整体；
    排序 active → baseline → 文件名。
  - 路径安全：只接受 ASCII `.json` basename，`realpath` 必须仍在库内，
    拒绝符号链接、目录、NUL、`..`、`/`；`O_NOFOLLOW` 读取，单文件上限 1 MiB。
  - `read_spec_file` / `save_spec_copy` / `copy_spec_file` /
    `delete_spec_file` / `activate_spec` / `activate_baseline`；
    新建文件名 `custom_<slug>-<YYYYmmdd-HHMMSS>-<微秒>.json`，
    `O_CREAT|O_EXCL`，重名自动 `-2`…`-50`。
- Flask `app.py`：
  - 新增 `GET /api/specs`、`GET /api/specs/<file>`、`POST /api/specs/load`、
    `POST /api/specs/save`、`POST /api/specs/copy`、
    `GET /api/specs/download/<file>`、`DELETE /api/specs/<file>`；
    `/api/spec` 增补 `file/rel_path/abs_path/spec_dir`。
  - `/api/topology/apply` 接受 `{spec?, source_file?}`；只给 `source_file`
    时从库内读取。apply 结算改为 job 注册表（`kind/source_file/seq/settled/
    result`）+ 锁 + `_latest_apply_seq`：只有最新提交且 `status=done` 才切
    active；结果与来源内容相同复用原文件，不同则另存 custom；
    reset done 回基线且不写文件；失败/回滚不写文件、不切 active。
- 前端：
  - 侧栏第 5 页签「拓扑库」（`#tabSpecs` / `#paneSpecs`）：常驻完整库路径、
    当前生效文件、启动基线、文件数；列表（生效/基线/无效徽标、规模、
    相对路径）、详情（绝对路径/大小/mtime/sha256/校验/可删除原因）、
    刷新、上传本地 JSON、复制、下载、删除二次确认、载入编辑器、应用至 Mininet。
  - 编辑器新增来源跟踪 `sourceFile/sourcePath`（随草稿持久化），
    「保存到文件库」只新建文件、不应用、不清 dirty；apply 请求带
    `source_file`，成功后把 `saved_to/active_spec` 写回来源并刷新库。
- 文档：`PLAN.md` / `CLAUDE.md` 同步 active/baseline 语义与接口。

**验证（不截图，2026-11-12）**

- 单测 **115 项全绿**（新增 `tests/test_specs_api.py` 15 项，重写
  `tests/test_apply_proxy.py` 的落盘语义）；`node --check static/js/*.js` 全过。
- 隔离验证：临时库目录（复制 random20/grid20/sample_3x3）起 Flask 8001，
  curl/urllib 实测：列表 active/baseline 正确；load grid20 返回 16/4/28 且
  active 不变；save/copy 新建 `custom_*`、download 字节一致且带
  `Content-Disposition: attachment`；删除临时文件成功；删除 active 409；
  `../etc/passwd` 400；缺失文件 404；三个原文件 sha256 前后一致。
- headless Firefox 程序化探针（17 项全过）：拓扑库页签可见；`#specDirPath`
  等于临时库绝对路径；列表与徽标正确；详情含绝对路径与 SHA-256；选中
  grid20 → 载入编辑器得 16/4/28、来源路径正确；上传临时 JSON → custom 出现
  并被选中 → UI 二次确认删除后消失；基线行删除按钮禁用；Resource Timing
  中没有 `/api/topology/apply`，页面无 error/unhandledrejection。
- 编辑器「保存到文件库」探针：来源 sample_3x3 → 保存生成 `custom_sample_3x3-*`，
  `getSourceFile()` 切到新文件，编辑器保持打开，来源提示为绝对路径；清理删除成功。
- **真实「应用至 Mininet」未在验证中执行**（会重建用户正在运行的网络），
  由用户在页面验收：选 grid20 → 应用 → 重建成功、列表 active 变为 grid20；
  若 agent 以 CLI 模式启动，页面显示 409 原因且 active 不变。
- 边界：active 不跨进程持久化，重启 `start_all.py` 仍回到 random20；
  上传/删除接口随 Flask `0.0.0.0` 暴露到局域网，只应在隔离网络使用。
- **用户 2026-11-12 验收通过，T9C 标记 ✅。**

> 原 T10–T15 已拆入下面的 P3 整合任务：T10 → T24；T11 → T27；
> T12 → T28；T13 → T29；T14 → T30；T15 → T31。旧编号仅用于追溯，
> 不再单独验收。

### T22 P3 预置 topology spec + 拓扑库预检

- 新增 `topology_specs/`：
  - `p3_grid4x4.json`：16 交换机、24 条交换机链路 + 4 条主机链路；
    h1→s1、h2→s4、h3→s13、h4→s16；IP/MAC 与 P3 一致；全部 10 Mbps；
  - `p3_dumbbell.json`（8 交换机）：左侧接入 s1（h1/h2）接汇聚 s2/s3；
    右侧接入 s6（h3/h4）接汇聚 s4/s5；主核心 `s2–s4`（短），
    备核心 `s3–s7–s8–s5`（长）；s4/s5 再接 s6；全部 10 Mbps；
    比 P3 原版 4 交换机多一层汇聚，主/备路径差异更明显；
  - `p3_funnel_single_sink.json`：s1–s4、s2–s4、s3–s5、s4–s5、s5–s6；
    h1→s1、h2→s2、h3→s3、h4→s6；全部 10 Mbps；布局三源汇聚到 h4。
- `topology_service` 列表/详情增加 `p3_capable` / `p3_reason`：
  静态预检「h1/h4 且 MAC 为 `...01/...04`、h2/h3 存在、所有链路 bw==10」。
- `library.js` 增加「P3 可用」徽标与详情行；仅静态预检，
  真实可用性以 T26 的 live `p3_ready` 为准。

**实现（2026-11-20）**：

- 三个 spec 文件已生成并 `normalize_spec` 通过；端口按每节点最小空闲
  依次补齐，主机端口 1；链路全部 `bw=10.0`、`delay_ms=2.0`、`loss=0`。
- 8 交换机哑铃与 P3 历史 `dumbbell` 场景（固定 4 交换机）不是同一拓扑；
  T34 的两栏只在本机采集之间按拓扑签名 + trace hash 匹配，不能把实时
  8 台数据与历史 4 台数据混成“同拓扑对比”。
- `topology_spec.py` 新增 `P3_REQUIRED_HOSTS`、`P3_LINK_BW_MBPS`、
  `p3_static_check(spec)`，返回 `{capable, reason}`。
- `_describe_path()` 为所有库内文件补 `p3_capable` / `p3_reason`
  （无效文件默认 `false` / `null`）。
- `library.js` 列表显示「P3 可用」徽标（hover 显示原因），详情新增
  「P3 压测（静态预检）」行；`library.css` 新增 `.spec-badge.p3`。
- 新增 `tests/test_specs_p3.py`：规模、主机 MAC/IP、10 Mbps、grid 主机位置、
  dumbbell 链路、funnel h4 单出口、random20/grid20 拒绝、库信息字段。

**验证**：

- 三个 spec：16/4/28（24 条交换机链路，期望默认流 64）、
  8/4/12（8 条，期望 32）、6/4/9（5 条，期望 24）；
- `p3_static_check` 对三个 spec 为 true；random20/grid20 为 false 且
  原因包含「非 10 Mbps 链路」；
- `TopologyService.list_specs()` 返回 `p3_capable/p3_reason`；坏文件为
  `false/null`；
- 新增 12 项测试 + 原 115 项 = **127 项全绿**；`node --check library.js` 通过。
- 运行中的 Flask 需重启后 `/api/specs` 才会带新字段（用户下次启动即可）。

### T23 流量引擎迁移 + agent 嵌入

- 新建 `backend/p3_traffic/`：`__init__.py`、精简 `config.py`、
  `engine.py`、`process_manager.py`、`control_server.py`；
  全部改为包内相对导入，禁止落到 sdn-viz 根 `config.py`；
  目标 `/usr/bin/python3`（root），仅 stdlib。
- 保留 `LOGS_DIR=/home/lab/project3/results/logs`，兼容现有实验解析。
- 新增 `TrafficEngine.replace_hosts(hosts)`：active>0 返回 409；
  下一次 `prepare()` 重建 lifecycle。`ProcessManager` 避免 atexit 累积。
- `mininet_agent.py` v1.5：
  - 参数 `--ryu-rest`、`--p3-engine-port 8090`、`--p3-hosts h1,h2,h3,h4`、
    `--no-p3`；`--controller-port` 暂时保留默认 6633（T24 由 start_all 传 6653，
    避免在切换前破坏现有 P2 启动）；
  - 建网成功后构造 `p3_hosts()`（`SimpleNamespace(popen=host.popen,
    ip=host.IP())`，只含 supported hosts，IP 未就绪时跳过），启动控制服务；
  - `/health` 增加 `p3_traffic:{running,active_flows,engine_url,ready,reason}`，
    `jobs_active` 统计 P3 active flows；
  - 重建：停引擎流量 → `replace_hosts({})` 等新网 → 换新主机表；
    失败/回滚/退出时清空 host adapter，engine 保持停止；
  - `close()`：engine.stop → control server shutdown → net.stop。

**实现（2026-11-20）**：

- 已复制 `engine.py` / `process_manager.py` / `control_server.py`，
  改为包内相对导入；新增精简 `config.py`（small/large/wide、iperf、
  端口、重试、日志与 trace 目录），`python3` 与 `/usr/bin/python3`
  均可 `py_compile`，AST 检查无 mininet/ryu/traffic 绝对导入。
- `TrafficEngine.replace_hosts()`：running/stopping/active/starting
  任一存在时返回 `engine_busy` 409；空闲时替换 hosts。
- agent 以 `ProcessManager(register_atexit=False)` 启动单实例，
  避免每次重建累积 atexit；`--no-p3` 可关闭。
- 重建钩子已接入：旧网停止前停引擎流并清空 host adapter；
  新网启动/刷新 hosts 后 `replace_hosts(p3_hosts())`；回滚/失败清空。
- 8090 端口被占用、缺 h1..h4、导入失败都只记 `p3_reason`，不拖垮
  agent 的 ping/UDP。

**验证**：

- 新增 `tests/test_p3_traffic.py` 8 项：禁止 import、缩略配置、
  `no_hosts`、`replace_hosts` 空闲/409、host adapter 过滤、
  health 无引擎块、引擎真实 bind 随机端口 + shutdown、失败路径 no-op；
- 原 `test_agent_rebuild` 版本断言更新到 1.5，并检查 `p3_traffic` 块；
- 全套 **135 项测试全绿**；`py_compile` 通过。
- 真实环境（用户启动 `start_all.py` 后）：`curl :9000/health` 应出现
  `p3_traffic`，`curl :8090/status` 返回 `ok:true`；ping/UDP 仍可用。
  当前 `start_all` 还是 P2 控制器，所以只验证引擎嵌入，不发真实 iperf；
  真实 flow 启动在 T24 切换 P3 后验收。

### T24 start_all + Flask P3 适配 + 默认 spec

- `start_all.py`：删除 P2 常量/分支；Ryu 固定为
  `/opt/ryu-venv/bin/ryu-manager --observe-links ryu.app.ofctl_rest
  /home/lab/project3/ryu_app/project3_controller.py`；agent argv 传
  `--controller-port 6653 --ryu-rest http://127.0.0.1:8080
  --p3-engine-port 8090 --p3-hosts h1,h2,h3,h4`；端口检查加 6653/8090；
  健康等待加 P3 `/api/health` 与 agent `p3_traffic`；默认 spec 改为
  `topology_specs/p3_grid4x4.json`（`config.DEFAULT_SPEC_PATH` 同步）。
- `config.py`：`P3_REST`、`P3_ENGINE`、`P3_OFP_PORT`、`P3_SUPPORTED_HOSTS`、
  `P3_TRACES` 白名单、`CAPTURE_DIR`。
- 新建 `backend/p3_client.py`；`app.py` 显式路由（不能走 `/api/*` 兜底）：
  `/api/p3/health|topology`、`/api/algo/status|switch`、
  `/api/traffic/status|start|stop`、`/api/metrics/history|current`、
  `/api/experiments/scenarios[/<id>]`。
- `/api/health` 保留 `ryu.online`/`agent.online`，新增 `p3` 与 `engine`。
- `topology_service` 合并 P3 `/api/topology` 的 utilization/capacity/tx/rx/
  weight/status 与 strategy/max/avg；`mst_edges` 保持空并标注。
- `path_service.FLOW_PRIORITY` 100 → 150，避开 P3 默认流 priority 100。
- 新增 `run_tests.sh`（unittest + node --check）。

**实现（2026-11-20）**：

- `start_all.py` 已删除 P2 常量/分支/`--custom/--topo/--ryu-controller`；
  Ryu 固定启动 P3 控制器；agent 传 6653/8080/8090/h1..h4；
  `--spec` 默认 `p3_grid4x4.json`；端口检查加 8090/6653；
  就绪等待同时检查 P3 `topology.ready` 与 engine；关停顺序 agent → Ryu → Flask。
- `config.py` 新增 `P3_REST/P3_ENGINE/P3_TIMEOUT/P3_OFP_PORT/
  P3_SUPPORTED_HOSTS/P3_TRACES/P3_TRACE_DIR/CAPTURE_DIR`，
  `DEFAULT_SPEC_PATH` 改为 p3_grid4x4。
- 新建 `backend/p3_client.py`，P3 错误原样保留（4xx）、超时 504、
  不可达 502；不伪造数据。
- `app.py` 注册显式 P3 路由（含 `/api/p3/*` 别名），全部先于 `/api/*`
  兜底；`/api/health` 并发探测 P3 health/algo/engine，新增 `p3`、`engine`
  与 `p3_ready`，保留 `ryu.online`/`agent.online`。
- `topology_service` 并行读取 P3 `/api/topology`，按无向端点对合并
  `utilization/capacity_mbps/tx_bps/rx_bps/weight/status`，输出 `p3` meta；
  P3 不可达时字段为 null，不估算。
- `path_service.FLOW_PRIORITY` 100 → 150，避开 P3 默认流 100。
- 新增 `run_tests.sh`。

**验证**：

- 新增 `tests/test_p3_api.py` 7 项：P3 客户端、错误契约、显式路由
  （含 `/api/traffic/*` 不落 agent）、health 聚合、拓扑字段合并、
  start_all agent argv/默认 spec；
- 新增 `tests/test_flow_ingress.py` 2 项：单流强制源只点亮 h1-s1；
  DFS 中间接主机的交换机（s13/h3）不再被误判为源；
- 验收前修复两个用户实测问题：
  1. **ping 动画不再固定 BFS**：`ensurePingPath()` 优先使用
     `S.path.applied.mode`；已下发 DFS 时动画走 DFS，未 apply 时仍用 BFS
     （与控制器实际最短转发一致）。
  2. **源入向边不再猜错**：单流 Ping/UDP 时前端 `/api/flows?src=&dst=`
     直接点亮真实源主机；有活跃有向图但没有入度 0 候选时不再退回
     「距离最远」，避免 DFS 中间经过 s13 时凭空点亮 h3-s13。
- 全套 **144 项测试全绿**；`run_tests.sh` 通过。
- 真实环境需重启 `start_all.py` 后验收：
  - `curl :8000/api/health` 同时显示 `p3`/`engine`，`p3.default_flows_installed`
    应为 64（grid4x4）；
  - `curl :9000/health` 的 `p3_traffic.ready` 与 `curl :8090/status` 正常；
  - `curl :8080/api/health` 控制器为 `project3`；
  - 一条真实 iperf flow 可通过 `/api/traffic/start` 启动/停止；
  - ping/UDP/路径仍可用；rebuild 到 dumbbell 再回 grid4x4。
  > 真实流量与完整就绪门（default flows + warm ping）在 T25/T26 收紧；
  > T24 先验收「P3 启动 + 引擎/路由 + 字段透传」。

### T25 重建生命周期 + P3 就绪门

- 顺序：`engine.stop()` → 等 active=0 → 停 ping/pingall/UDP →
  重建锁内再查 `rebuilding` → `net.stop()` → 建新网 → 刷端口/hosts →
  `replace_hosts()` → 等 P3 `topology.ready` 且 switch 数匹配 →
  等 `default_flows_installed == 4*switches` → 重试 warm ping h1→h4 →
  `p3_ready=true`。
- 失败/回滚：engine 保持停止、`p3_ready=false`、不自动发流。
- 验收：流量运行中 apply 新拓扑，engine 先停、无 iperf/僵尸，
  P3 控制器不崩，重建后可再次启动。

**修复（2026-11-23，dumbbell/funnel 重建后压测不可用）**：

- 原 `_warm_hosts` 只让每台主机 ping h1，P3 控制器在重建后可能只更新
  h1 的目的位置；dumbbell/funnel 的主机接点与 grid 不同，h2/h3 默认目的
  流缺失，`default_flows_installed` 达不到 `4*N`，P3 门失败并回滚。
- 现在改为**所有有序主机对各发 1 个 ICMP 包**（4 台主机 = 12 对），
  确保每台主机都作为目的端触发 ARP/主机发现。
- 首次预热发生在 P3 table-miss 就绪前可能无效；`_wait_for_p3_ready` 在
  `switches==8/8` 但 `default_flows=16/32` 时会每 5s **再次重发全部
  主机对预热**，直到默认流补齐。
- 需要重启 agent 才会加载新逻辑；应用 dumbbell/funnel 后查看 T27 的
  P3 校验原因（switches 和 default_flows 是否达到 4*N）。
- **P3 压测只对“当前拓扑 == 启动基线 topology signature”开放**。原因是
  P3 控制器在运行期动态换到非基线拓扑时，路由图可能没有重建主机节点
  （`/api/route` 报未知 h1），默认流数字对也不代表结果可信。非基线动态
  拓扑只允许 ping/UDP；要压测 dumbbell/funnel，请用
  `start_all.py --spec topology_specs/p3_xxx.json` 以它为基线启动。
  校验项 `baseline` 会明确给出原因。

**实现（2026-11-20）**：

- `_rebuild_worker` 顺序：停 engine 流 → `_wait_p3_active_zero()`（10s，
  未归零则 job failed，不动旧网）→ 停 ping/UDP → 停旧网 →
  建新网/刷 hosts → `replace_hosts()` → `_wait_for_ryu()` →
  **同步** `_warm_hosts()` 触发 ARP/主机发现 → `_wait_for_p3_ready()` →
  `_warm_p3_pair()` 重试 h1→h4 → 写 current spec → done。
- `_wait_for_p3_ready()`：轮询 P3 `/api/health` 的
  `topology.ready`、交换机数，和 `/api/algo/status` 的
  `default_flows_installed == 4*N`；超时 30s，日志每 5s 一条原因。
- 成功但 P3 门未通过：重建仍 `done`（拓扑仍可 ping/UDP），
  `p3_ready=false`，原因写入 health 与 job snapshot；
  失败/回滚保持 engine 停止、hosts 清空、`p3_ready=false`。
- `RebuildJob.snapshot()` 新增 `p3_ready` / `p3_reason`。

**验证**：

- 新增 3 项测试：P3 门成功（ready + switches + flows）、超时原因、
  h1→h4 warm ping 重试；原 agent 重建测试仍全绿；
- 全套 **147 项测试全绿**。
- 真实环境（重启 agent 后）：流量运行中应用新拓扑，日志应出现
  “停止 P3 流量引擎 / active_flows 已归零 / 等待 P3 / 默认流 N/N /
  warm ping 成功”；期间 `pgrep -a iperf` 无残留，控制器 `/api/health`
  保持在线；重建后 `/health.p3_traffic.ready=true`，可再次启动流量。

### T26 P3 压测安全校验

- 统一校验：h1/h4 存在且 MAC 正确；`net.ping([h1,h4])` 0% loss；
  h2/h3 存在；所有链路 bw==10；写 `p3_ready/p3_reason`。
- Flask `/api/health` 与 `GET /api/p3/validate` 暴露同一结果；
  `/api/traffic/start` 未就绪返回 409/503
  `p3_topology_unsupported`。
- 验收：手动拓扑 apply 仍成功；缺 h1/h4、断连、非 10Mbps 明确报错；
  ping/UDP 仍可用，只禁用压测相关按钮。

**实现（2026-11-20）**：

- agent v1.6 新增 `validate_p3(spec)`：检查 h1..h4 存在、h1/h4 MAC、
  全部链路 10 Mbps、`net.ping([h1,h4])` 0% 丢包、P3 `topology.ready`
  + 交换机数、`default_flows_installed == 4*N`；逐项写入 `checks`，
  首个失败作为 `p3_reason`。
- `GET /p3/validate`（agent）与 `GET /api/p3/validate`（Flask）返回
  `p3_ready/reason/checks/expected/installed`；重建结束后自动执行一次。
- `/api/traffic/start` 先调用 agent 校验，失败返回 409
  `{"ok":false,"error":"p3_topology_unsupported","message":reason,
  "checks":{...}}`；手动 apply 与 ping/UDP 不受影响。
- 引擎新增 `set_readiness(callback)`；agent 注册
  `(p3_ready, p3_reason)`，直接调用 P3 控制器/8090 也无法绕过校验
  （返回 `p3_not_ready` 409）。
- `/health.p3_traffic` 区分 `ready`（引擎已嵌入，基础设施）与
  `p3_ready`（安全校验通过），并带 `checks/validated_at`。
- 启动时 `p3_ready=false`（待校验），首次 `/api/p3/validate` 或
  `/api/traffic/start` 会实时校验。
- 拓扑库应用完成后读取 job 的 `p3_ready/p3_reason`：
  可用时终端记「P3 压测校验通过」；不可用时终端和状态条显示
  「拓扑已应用，但 P3 压测不可用：<原因>」，不再只显示“应用成功”。

**验证**：

- 新增 5 项测试：引擎 readiness 回调 409、校验成功（4 交换机/16 默认流）、
  非 10 Mbps / MAC 错误 / ping 丢包分别拒绝、Flask `/api/p3/validate`
  与 start 409 `p3_topology_unsupported`；
- 全套 **151 项测试全绿**。
- 真实环境（重启后）：
  - `curl :8000/api/p3/validate` 在 p3_grid4x4 返回 `p3_ready:true`；
  - 应用 `sample_3x3`（缺 h4）后返回 false，原因“缺少主机 h4”，
    但手动 apply 成功、ping/UDP 正常；`/api/traffic/start` 返回 409；
  - 非 10 Mbps 的 random20 返回 false，原因“存在非 10 Mbps 链路”。

### T27 流量压测控制台（原 T11，2026-11-20 明确参数设计）

- 新侧栏「流量」页签，提供两个可调参数：
  - **单流速率**：输入框或滑杆，`1–10 Mbps`，默认 `5 Mbps`，步长 0.5；
  - **并发流数**：输入框或滑杆，`1–30` 条，默认 `10` 条；
  - 另显示 active flows、运行时长、当前生效参数、最近错误。
- 启动时前端 `POST /api/traffic/start`，后端把参数转成**内联 trace** 交给
  引擎：`{profile:"small", max_concurrent_flows:N, trace:{flows:[...]}}`，
  其中 N 条流 `t=0`、`rate_mbps=单流速率`、`duration_s=86400`，
  源/目的在 h1..h4 之间轮换（至少包含 h1→h4），保证“并发 N 条、
  每条固定速率”的语义。引擎的 `max_concurrent_flows` 只是上限，
  不能精确表达固定并发，所以这里用 trace 而不是随机泊松模式。
- **动态重启**：运行中修改任一参数后，不自动重启，页面显示
  「参数已修改，请点击【重新启动】生效」并启用「重新启动」按钮；
  点击后先 `POST /api/traffic/stop`，轮询 `/api/traffic/status` 到
  `running=false` 且 `active_flows=0`，再按新参数 `start`。
  停止失败/超时显示明确错误，不假装已生效。
- **实时反馈**：start/restart 成功后立即触发一次拓扑刷新与 metrics
  刷新；P3 端口统计周期约 2s，所以拓扑颜色和 ECharts 折线在下一个
  采样点反映新压力。禁止用本地假数据或动画替代。
- 未 `p3_ready` 时参数与按钮禁用并显示原因；不产生本地假流量。
- 停止后轮询到 `running=false, active_flows=0` 再恢复按钮。
- **注意**：`small` profile 是压测档（单流 1–10 Mbps、最多 30 并发），
  在 10 Mbps 链路上多链路 >80% 告警是预期行为；用单流速率/并发数
  或单流 trace 可降低压力。T27 的默认值 5 Mbps × 10 条比随机
  `profile:"small"` 更可控。

**实现（2026-11-20）**：

- 新增侧栏「流量」页签（`#tabTraffic` / `#paneTraffic`），
  源/目取「测试」页签当前选择（默认 h1→h4），状态卡显示 `h1 → h4`；
  `static/js/p3ui.js` + `static/css/p3ui.css`，ECharts 5.5.0 本地
  `static/vendor/echarts.min.js`。
- 参数：单流速率数字框 + 滑杆（1–10，默认 5）、并发数数字框 + 滑杆
  （1–30，默认 10），双向同步；启动时构造内联 trace：
  N 条 `t=0`、固定 `rate_mbps`、`duration_s=60000`，**所有 N 条流使用
  测试页签当前源/目（默认 h1→h4）**，`max_concurrent_flows=N`。
  不再在不同主机对之间轮换，避免 h1→h4 压测时 h2/h3 接入链路也被点亮。
- 状态卡显示策略、活跃流、运行时长、当前生效参数、校验原因、
  最近错误；`/api/p3/validate` 在打开页签/启动后刷新，
  `/api/health` 每 5s 更新 `p3_ready`，`/api/traffic/status` 每 1.5s。
- 运行中改参数：显示「参数已修改，请点击【重新启动】生效」，
  重新启动按钮解锁；点击后 stop → 轮询 active=0 → start。
- start/stop/restart 成功后调用 `__demo.refreshLive()` 立即踢一轮
  拓扑/流表轮询，并刷新 ECharts；图表每 2s 拉
  `/api/metrics/history?limit=60`，隐藏页/非流量页签暂停。
- 未 `p3_ready` 时启动按钮禁用，原因常驻；手动 apply 与 ping/UDP 不受影响。

**验证**：

- `node --check static/js/p3ui.js` 通过；
- 无头 Firefox（当前 active random20，`p3_ready=false`）：
  - 流量页签打开后状态显示「P3 校验未通过：存在非 10 Mbps 链路 25 条」，
    启动按钮 disabled；
  - ECharts canvas 已创建，60 个采样点、策略 spf；
  - 模拟运行中把速率 5→7，提示「参数已修改，请点击【重新启动】生效」，
    重新启动按钮解锁；
- 真实启动/停止/重启与图表随流量变化由用户在 p3 拓扑上验收。

**实测修复（2026-11-20，用户反馈后）**：

- **trace 时长**：`duration_s` 从 86400 改为 **60000**。P3
  `hard_timeout=ceil(duration+5)` 是 OpenFlow uint16（≤65535），
  86405 会导致 `'H' format requires 0 <= number <= 65535`，所有流
  启动失败；60005 安全。
- **防御**：copied engine 的 `MAX_FLOW_DURATION_S=65530` 在
  `_load_trace`/`FlowLifecycle.start` 拒绝超限；Flask
  `/api/traffic/start` 对 `trace.flows[].duration_s > 65530` 返回 400
  `invalid_trace_duration`。
- **图表**：P3 采样字段从错误的 `s.t` 改为 `s.ts`（回退 `t`），
  横轴不再为空；空闲/停止 10s 后显示「等待压测启动 / 空闲 · 无流量」，
  不再拉 `/api/metrics/history`、不滚动；启动时重置窗口；
  tooltip 用 `fmtUtil`（0.006 → `0.006%`，null → `无数据`）。
- **终端**：新增 P3 校验结果、启动参数、活跃流变化、每 10s 运行摘要、
  累计流、引擎错误（去重、过滤上一轮旧错误）、停止明细；
  运行中状态条显示 `活跃 N/target`，0 活跃且有错误时显示「压测异常」。
- **色卡**：`RATE_MAX` 10 Gbps → **10 Mbps**（1.25e6 B/s），
  图例改 `0 / 100 Kbps / 1 Mbps / 5 Mbps / 10 Mbps`，ramp 渐变同步；
  5 Mbps 流量落在紫/玫高色阶。
- 验证：工程状态实测 2 Mbps × 3 条持续产生 13 条链路速率
  （约 2.1 Mbps/流），图表出现 10.31% 峰值，停止后回落；
  无 `'H'` 错误；全套 **153 项测试全绿**。

### T28 算法切换面板（原 T12）

- SPF/MST/Custom 下拉、当前策略徽标、切换结果；失败保留旧策略并写终端。

**实现（2026-11-21）**：

- 流量页签新增「路由策略」卡：`#p3StrategySelect` + `#p3StrategyApply`
  + `#p3StrategyMsg`；状态卡 `#p3Strategy` 显示当前策略徽标。
- `p3ui.js` 读取 `/api/algo/status`，同步下拉与徽标；用户改动标 dirty，
  轮询不会覆盖未提交选择。切换 POST `/api/algo/switch`，成功更新徽标、
  终端记 `ALGO` 日志；失败把下拉恢复为旧策略并显示原因。
- 只影响之后的新流；压测运行中可以切换，已建立流不重排。

**验证**：无头 Firefox（Flask-only + mock algo 接口）：
SPF→Custom 成功后徽标/下拉/终端正确；模拟 400 失败后徽标仍 Custom、
下拉回滚、按钮禁用并显示失败原因。

### T29 利用率四段配色 + 超卖 + 告警（原 T13）

- `tokens.css` 新增两主题 token（见 §4.5）。
- 分段：**`≤0.05%` 空闲灰（P3 空载采样噪声按 0 处理）**、`(0.05,40)` 绿、
  `[40,80)` 黄、`[80,100]` 红、`>100` 紫 + 虚线 + 边标签「超卖」；
  线宽 1.5 / 2.2 / 3.2 / 4.6 / 4.6。
- ≥80 呼吸约 2Hz，仅批量更新受影响边；不用 `shadowBlur`；隐藏页暂停。
- 节点告警优先用 utilization >80；无 utilization 回退速率告警。
- 数据优先级：编辑模式 > ping FX > 静态琥珀路径 > utilization > 速率回退；
  回退时显示「无利用率数据」，不伪造。
- 图例增加「0% 灰」+ 四段 + 超卖说明 + 数据时间戳。

**实现（2026-11-21，用户先要“可切换利用率着色”）**：

- `tokens.css` 新增 `--util-low/mid/high/over`（A/B 两套色）；
  `palette()` 暴露四色。
- 概览图例增加「按流量 / 按利用率」分段按钮（存
  `localStorage.sdnviz.links.colorMode`，默认 rate）；图例相应切换
  速率刻度或四段利用率色块。
- 利用率模式（`styleForEdge`）：
  - `[0,40)` 绿 / `[40,80)` 黄 / `[80,100]` 红 / `>100` 紫 + 虚线 +
    边标签「超卖」；线宽 2.2 / 3.2 / 4.6 / 4.6；
  - utilization 为 null 时 `edgeDim` + 悬停「无数据」，不伪造；
  - 节点图标：util 模式只有 **>100%** 才进入紫色 `over` 态（紫色 ! 徽标）；
  80–100% 只把链路画红，不出现感叹号。rate 模式仍沿用 >80% 红色告警。
- 悬停提示 `#edgeTip`：显示 `链路 id（a ⇄ b）`、利用率（2 位小数，
  >100 标超卖）、容量；**不常驻**，blur/移出画布/切换模式即隐藏。
- 点击链路的 Popover `#epCost` 也显示利用率/容量/超卖，不再写「P3 未接入」。
- 数据优先级保持：编辑模式 > ping FX > 静态琥珀路径 > 利用率 > 速率（rate 模式）。

**验证**：

- 注入 20/60/90/120% 四条链路：颜色分别为
  `#7EB89E/#E2C698/#CC8898/#987EBC`，宽度 2.2/3.2/4.6/4.6；
  120% 边 label =「超卖」、dashes=[7,4]；
- 悬停 120% 链路提示：
  `l:s5-s6（s5 ⇄ s6） / 利用率：120.00% · 超卖 / 容量：10.0 Mbps`；
- 切回按流量：util 图例隐藏、悬停提示隐藏、速率刻度恢复；
- `node --check app.js`、153 项测试全绿。
**实现（2026-11-21 补齐 T29）**：

- ≥80% 边呼吸：`utilPulseOn` 约 600ms 切换，宽度 +0.45；只批量更新样式，
  不用 `shadowBlur`；`prefers-reduced-motion`/展示页时停止。
- 利用率时间戳：util 模式每 5s 读 `/api/metrics/current`，图例下显示
  `利用率数据：HH:MM:SS · 策略 spf`；不可用时明确提示。
- 验证（无头，注入 90% 链路）：边宽在 `5.05/4.6` 间呼吸；
  `#utilStamp` 显示时间与策略；rate 模式停止定时器。

### T30 利用率折线图（原 T14）

- 本地 `static/vendor/echarts.min.js`；轮询 `/api/metrics/history?limit=60`
  （2s），双折线 max/avg，固定窗口；隐藏页暂停；空态/错误明确。

**实现/验证（T27 已落地，T30 一起验收）**：

- 仅运行中/停止后 10s 内刷新；空闲显示「无流量」且不请求。
- 横轴用 `s.ts`，tooltip 小值 3 位精度；启动重置窗口、停止衰减后回空态。
- 无头验证：空闲 0 次 metrics 请求；启动后 60 点非零曲线；停止 10s 后
  回到「空闲 · 无流量」。

### T31 详情 + 流表（原 T15）

- 边弹窗接入 utilization/capacity/tx/rx/weight（weight 为 P3 静态 1.0，
  标注「静态权重」）；`#epCost` 不再硬编码；`#epMst` 说明 MST 由控制器计算。
- 节点详情显示所属链路利用率与策略；流表继续用 `/api/flows/<dpid>`，
  支持手动刷新与错误提示。

**实现（2026-11-21）**：

- `LINK_METRICS` 新增 `tx_bps/rx_bps`，`paintEdgeDetails()` 统一刷新弹窗：
  端点/端口、bw/delay/loss、静态权重、利用率/容量（>100% 标超卖）、
  P3 RX/TX（bps 换算成 B/s 后复用 `fmtRate`）、双向实时速率、状态徽标
  （P3 `status=up/down`；无 P3 数据时标「P3 无数据」）。
- 节点详情新增 `RX / TX`、`链路利用率`、`链路指标` 三行：
  主机展示唯一接入链路的 bw/delay/loss/权重；交换机有多条链路时展示
  「N 条链路 · 最高利用率链路」及其指标；利用率取入射链路最大值，
  含容量与超卖标记。
- 流表改为业务接口 `GET /api/flows/<dpid>`（不再直连 `/stats/flow`），
  点击交换机即加载，`#flowRefresh` 可手动刷新；404/上游错误在表格空态
  显示「流表读取失败：<中文原因>」，按钮恢复可点。
- 边悬停加粗沿用现有 `styleForEdge()`（空闲 1.5 → 4.2；选中同样加粗）。
- 验证：158 项测试全绿；无头 Firefox 实测交换机/主机详情、边弹窗字段、
  手动刷新耗时戳变化、`/api/flows/9999` 错误展示、悬停宽度 1.5→4.2。

### T32 顶层双视图 + 展示页框架 + 离线数据包

- 顶栏新增 `[实时网络与压测] [P3 算法与场景展示]` 两个全局 tab；
  `body[data-app-view]` + `localStorage.sdnviz.appView`，默认 live。
- 展示页覆盖 stage 全屏：隐藏 sidebar/实时控件/inspector/edge popover/
  editor/pingFx；保留顶栏导航与主题按钮；切换动画保持毛玻璃；
  进入前若编辑器打开先确认关闭。
- 切换时暂停实时 topology/flow 轮询，返回时恢复并 `canvasResizeNow()`；
  用 `sideResizeAt` guard 防止 ResizeObserver 自动 fit 重置视角。
- 展示页按子页签：算法原理 / 算法对比 / 局限性分析；拓扑库下拉框
  `#showcaseTopo` 常驻，选拓扑联动三个子页。
- 新增离线数据包 `static/data/p3_showcase/`：
  `index.json`、`specs/{p3_grid4x4,p3_dumbbell,p3_funnel_single_sink}.json`、
  `history/{grid_heavy,grid_light}.json`、`limitation/custom_greedy_trap.json`。
  T33 追加 `specs/random20.json`（异构链路算法示例，非 P3 采集）。
  只打包 P3 grid heavy/light；**不打包 P3 4 台 dumbbell 历史**；8 台
  dumbbell 历史只来自本机采集。页面只 fetch 这些静态 JSON，
  不调用 Ryu/Mininet/P3；Flask 单独运行即可。
- 构建脚本 `tools/build_showcase_data.py` 生成 index/spec/history；
  拓扑 signature 忽略坐标/端口/name，按节点+无向链路端点/带宽/延迟/丢包。
- 验收：仅 Flask 启动也能打开展示页；拓扑下拉列 grid（有历史）、
  8 台 dumbbell（无历史提示）、funnel（局限）；切换 tab 不影响实时页。

**实现（2026-11-21）**：

- 顶栏 `.app-nav` 双按钮 + `body[data-app-view]`，状态存
  `localStorage.sdnviz.appView`；`setAppView()` 在 app.js 中管理
  实时 workspace/展示页显隐、导航 aria、进入展示时 `stopTraffic()`、
  返回时 `startTraffic()+probeHealth()+canvasResizeNow()`；
  `probeHealth` 与 p3ui 轮询在展示页暂停。
- 展示页 `#appShowcase` 全屏在 topbar 下，隐藏 sidebar/实时控件；
  `showcase.css` 提供玻璃卡片、子页签、响应式与入场动画。
- `static/data/p3_showcase/` 已生成：3 个 spec、P3 grid heavy/light
  真实 scenario（sanitize 绝对路径）、summary、index；**不含 4 台
  dumbbell 历史**；拓扑签名 grid 与 spec 完全一致。
- `tools/build_showcase_data.py` 可重复生成；`showcase.js` 只 fetch
  `/static/data/...`，显示拓扑 selector、只读 vis 预览、节点/链路/
  历史数据卡与三个子页占位（T33/T34/T35）。
- 拓扑 selector 选项：grid「历史 2 组」、8 台 dumbbell「暂无本机采集」、
  funnel「暂无历史」；切换会重新加载 spec/画布。

**验证**：

- `node --check` showcase.js/app.js/p3ui.js 通过。
- **仅 Flask、无 Ryu/Mininet/P3**（临时 8001）无头 Firefox：
  - 默认 live；点击展示页后 `body.dataset.appView=showcase`、
    live workspace 隐藏、展示页 `hidden=false`；
  - grid 预览 20 节点/28 链路，说明 16/4/28、历史 2 组；
  - 切 8 台 dumbbell 后 12 节点、8/4/12、历史「暂无本机采集」；
  - 展示页停留 3s，新增 `/api/` 请求数 **0**（完全读本地 JSON）；
  - 对比子页显示「当前拓扑暂无历史采集」（T34 前占位）；
  - 返回实时后 live 恢复、展示页 hidden。
- T33/T34/T35 的动画/图表/局限回放尚未实现，页面明确占位，不伪造。

### T33 算法原理动画 + 知识卡（动态拓扑）

- 按选中拓扑 spec 动态生成演示图（独立只读 vis/SVG，不复用固定示意）。
- 源/目默认 h1→h4，缺失时取前两台主机；无主机则不可演示。
- SPF：Dijkstra 每轮在所有未确定节点中选代价最小者，逐节点/松弛，
  最后琥珀路径；MST：Kruskal 按边权升序建树再走树路径；
  CUSTOM：连续 3 条流剧本——空载选路→占用链路→重算避堵→再占用→再重算，
  体现动态残余带宽选路。
- 播放/暂停/重播、速度 1x/2x/4x；不自动播放、不循环；隐藏页暂停；
  `prefers-reduced-motion` 直接显示最终状态。
- 知识卡常驻：核心概述、复杂度、优点、局限（SPF O(E log V)、
  MST O(E log E)/O(E α(V))、CUSTOM O(K·E log V)）。
- 标注“算法示意动画，结果以控制器/历史数据为准”。

**实现（2026-11-21）**：

- `showcase.js` 从 spec 构建节点/链路邻接表，默认端点 h1→h4；缺失时取前
  两台主机；少于 2 台主机时明确提示不可演示。复用 T32 的只读 vis 画布，
  不新增网络请求之外的依赖。
- **静态代价**不再写死为 1：`w = 延迟(ms) + 100×丢包率 + 10/带宽(Mbps)`。
  节点标签显示累计代价 `d`，边标签显示当前松弛边权 `w`；最终路径逐跳列出
  `w` 与累计代价。SPF 额外用独立 BFS 校验最少跳数，并在等权拓扑下统计
  等长最短路条数（grid 为 20 条），明确说明演示路径只是其中一条。
- **Dijkstra 选择过程可核对**：每一轮都在所有未确定节点中按代价取最小，
  访问步骤记录完整候选队列；一个节点的所有出边合并成**一个松弛批次步骤**
  （不再逐边各占一帧），避免动画看起来像 BFS。当前选中节点用 `▶` 和
  琥珀图标突出，已确定节点用青色；未确定但已有暂定距离显示 `~距离`。
  **Dijkstra 也分对比/提交两阶段**：
  - 松弛/对比帧：当前节点的**全部出边一起变色**（accepted 强调色，
    rejected 橙色虚线），表示这些边正在参与比较；
  - 选节点/提交帧：只有给该节点定距的**前驱边进入最短路树并变青色**，
    其余对比边恢复原样；已确定的最短路树边在后续帧持续保持青色。
  逐帧面板显示「本轮选择（全局最小）」和「候选队列」。ladder 的选中顺序
  实测为 `h1 → t1 → b1 → b2 → b3 → b4 → t2 → h3 → t3 → t4 → h4`；
  t1 对比帧 3 条出边全变色，b1 提交帧只剩 `t1-b1`（以及已有 `h1-t1`）
  为青色，`t1-b4`/`t1-t2` 恢复原色。
- SPF：Dijkstra 按静态代价逐步 visit/relax，最终高亮琥珀路径；
  MST：Kruskal **按边权升序**考察（边权相同才用端点名稳定排序）；
  交换机子图 + 并查集，逐条显示加入/跳过及边权，再沿树 BFS 找树径。
  每个候选边拆成 **compare / commit 两步**：
  - compare：候选边变强调色；若会成环，把当前树径上的边一起染橙色；
  - commit：只有真正加入树的边变青色（label 树），被拒绝的候选边恢复
    原色，不做虚线/变暗处理。
  最终路径外已加入树的边仍保持青色。
  知识卡与结果行明确「MST 优化整棵树，不保证两点最短」，并与 SPF 的
  跳数/代价对比。均匀链路拓扑（P3 三种 spec 全部 10Mbps/2ms/0%）会明确
  提示：所有生成树等价，Kruskal 的决策只剩成环检查。
- **CUSTOM 改为连续 3 条流剧本**（不再是“历史单帧”）：
  1. 网络初始为空，`cost = 静态代价 × bw/残余带宽`，流 1 与 SPF 同路；
  2. 流 1 生效，所经 8 条链路各 +45% 利用率，边上色并标 45%；
  3. 流 2 重新计算 cost，避开已占用边，走另一条路；
  4. 流 2 生效，重复占用边到 90%，新边 45%；
  5. 流 3 再次重算，被迫绕更远，代价升高但不超卖（grid 实测最高 98%）。
  支持「流 1 / 流 2 / 流 3」直接跳转，面板显示当前流、已占用链路数、
  已占用链路利用率/残余、最近决策和当前路径逐跳 `u/R/累计代价`。
- 决策可见性：CUSTOM 的当前考察边用强调色 + `R=` 标签，节点显示累计
  代价 `c`，信息面板显示“最近决策”（✓ 更新 / × 不改进）、已占用链路
  列表与最终逐跳明细；画布左上角图例区分已占用/≥80%/超卖/当前流路径。
  悬停链路显示带宽/延迟/丢包/静态边权/利用率/R/代价；悬停节点显示
  到源节点的已确定距离 `d`、暂定距离 `~d`、当前节点或未确定状态
  （CUSTOM 用代价 `c` 并标当前流）；点击链路显示完整参数与在算法中的
  角色。单步按钮可逐帧检查。对比文字使用「更新 / 不更新」，不再只用
  ✓/× 符号。
- 播放控制：播放/暂停/重播/单步、1x/2x/4x；默认不自动播放、不循环，
  状态显示 `流 k/3 · k/N`；切换子页、退出展示页、浏览器标签隐藏都会暂停；
  `prefers-reduced-motion` 直接落到最终状态。
- 渐进渲染按步骤批量更新 DataSet（节点图标状态/暂定与确定距离标签 +
  边颜色/宽度/边权标签），不使用 shadowBlur；利用率为 0 的链路显示空闲灰，
  非 0 已占用链路才上色（45% 浅橙、≥80% 红、>100% 紫虚线「超卖」），
  当前流路径琥珀色。
- 知识卡随算法切换更新概述/复杂度/优点/局限；CUSTOM 说明 3 条流剧本与
  45% 示意负载；固定标注「算法示意动画，结果以控制器/历史数据为准」。
- **与实时拓扑库共用**：展示页加载时合并内置离线包与
  `GET /api/specs` 的实时库文件，下拉框标记「内置/拓扑库 · 同步库 ·
  生效/基线 · 规模」；选择库文件走 `POST /api/specs/load`（只读，不改
  active）；内置 P3 条目也优先读同名库文件内容（保留打包历史），因此
  编辑器/库里对 bw/delay/loss 的修改能带进算法演示。提供「刷新拓扑库」
  按钮；编辑器保存的 `custom_*.json` 也会出现在列表。
- P3 三个 spec 的链路参数全部是 10 Mbps / 2 ms / 0%，静态边权必然均匀。
  为让 Kruskal 的选边差异可观察，新增 3 个异构演示拓扑到
  `topology_specs/`（`demo_weighted_ring` / `demo_weighted_mesh` /
  `demo_weighted_ladder`，由 `tools/make_demo_topologies.py` 生成），
  并继续保留 `random20`；均无历史/伪造数据。mesh 上 SPF 走
  `h1→s1→s3→s4→h4`（6.53/4 跳），MST 树径走
  `h1→s1→s2→s3→s4→h4`（8.05/5 跳），差异可见。
- **展示页交互**：节点可拖动，位置存
  `localStorage.sdnviz.showcase.positions`（按拓扑 id/库文件区分），
  「重置布局」清除并 fit；点击节点显示 DPID/IP/MAC/接入端口/算法状态，
  点击链路显示端口/bw/delay/loss/静态代价/历史利用率/残余/算法角色；
  悬停链路显示精简参数。数据明确标注「离线展示」，不伪造 Ryu/Mininet
  实时状态。
- 验证：161 项测试全绿；Python 独立复算 SPF 最优代价 24.00/8 跳、等长
  最短路 20 条、MST 15 条树边/整树代价 45.00；grid CUSTOM 三条流路径
  分别为 `h1-s1-s2-s6-s10-s11-s12-s16-h4`（24.00）、
  `h1-s1-s5-s6-s7-s11-s15-s16-h4`（28.91）、
  `h1-s1-s2-s3-s4-s8-s12-s16-h4`（82.91），最终占用 18 条边、最高 98%；
  random20 静态代价 2.10–12.00；weighted mesh 权重 1.01–20.10，
  SPF 6.53、MST 8.05。无头 Firefox 实测 ladder Dijkstra 选中顺序
  `h1 → t1 → b1 → b2 → b3 → b4 → t2 → h3 → t3 → t4 → h4`、
  Dijkstra：t1 对比帧 3 条出边全部变色；b1 提交帧只剩 `t1-b1` 与
  已有 `h1-t1` 为青色，`t1-b4`/`t1-t2` 恢复原色；b1 对比帧
  `b1-b2`/`h3-b1` 变色，b2 提交后只剩 `b1-b2`/`t1-b1`/`h1-t1` 青色。
  悬停节点显示 `已确定 d=3.02` / `待定 ~4.02` / `未确定 ∞`；
  实测 `utilColor(0)` 与 `utilColor(0.002)` 均为空闲灰，
  `utilColor(0.06)` 为绿色（空闲阈值 0.05%）。
  MST 候选 s14–s15 的 compare 步：候选边 accent、树径 s14–s10–s11–s15
  三条边橙色；commit 步：候选边恢复 width 1.6 原色、树径恢复青色；
  已接受边 compare→commit 从 accent 变青色 width 2.8 label 树。
  最终 15 条树边保持青色、8 条路径琥珀；
  ladder CUSTOM 三条流路径分别为 `h1-t1-b4-h4`（5.03）、
  `h1-t1-b1-b2-b3-b4-h4`（7.18）、`h1-t1-t2-t3-t4-b4-h4`（25.22），
  不再三条相同；grid 三条流跳转与占用色（流2路径 8 条琥珀 + 6 条 45%
  已占用）、库文件合并、`/api/specs/load` 不改 active、节点/链路详情、
  悬停提示、拖动持久化/重置、单步/播放/暂停、页签暂停、reduced-motion、
  dumbbell 无历史、窄屏滚动均正常。

### T34 压测运行采集服务 + 拓扑历史对比图表

- T27 增加“负载标签”（重载/轻载/自定义，默认重载）与可选备注；
  启动请求带 `sdnviz:{load_label,note}`，Flask 转发 P3 前剥离该字段。
- 新增 `backend/capture_service.py` + `captures/`：
  - `/api/traffic/start` 成功后自动后台采集；每 2s 采样
    `/api/metrics/current` + `/api/topology` 的逐链路 utilization；
  - 保存 topology 快照/spec、signature、trace 语义 hash、strategy、参数、
    label、samples[{t,ts,max_util,avg_util,active_flows,links}]；
  - `/api/traffic/stop`、拓扑 apply/reset、引擎意外停止时 finalize；
    浏览器关闭不丢；`O_CREAT|O_EXCL`、ID 白名单、路径穿越/大小上限。
  - API：`/api/captures/status`、`/api/captures[/<id>]`、
    `/api/showcase/topologies`、`/api/showcase/datasets?signature=`
    （显式注册，早于 agent fallback）。
- 展示页合并本地 bundled + `source:local` captures；8 台 dumbbell
  未采集时显示“暂无历史数据”，不映射 4 台数据。
- 对比图：本地 grid heavy/light + 本机 captures；ECharts 分组柱状：
  峰值最大/平均利用率、平均跳数；默认 SPF/CUSTOM，MST 可选；
  每个 (负载,策略) 取最新一次，列 run 时间/来源/参数；
  缺失组合显示“未采集”，不补零、不合成；固定标注
  “历史采集数据回放 · 非实时”。

**实现（2026-11-23）**：

- `topology_spec.py` 新增 `topology_signature(spec)`，与离线展示包同一
  算法；`_describe_path` 把 `signature` 返回给 `/api/specs`，因此内置/库文件
  都能匹配本机采集。
- `backend/capture_service.py`：
  - 单实例后台采集线程，默认每 2s 取 `/api/metrics/current` +
    `/api/topology`，保存 `{t,ts,max_util,avg_util,active_flows,links}`；
  - 记录 spec、signature、strategy、label/note、params、trace 语义 hash；
  - `/api/traffic/stop`、拓扑 apply/reset、引擎停止（连续 3 个空样本）时
    finalize；线程独立于浏览器；
  - 文件名 `cap_<时间>-<微秒>.json`，`O_CREAT|O_EXCL|O_NOFOLLOW`，
    ID 白名单、realpath 校验、16 MiB 上限、最多 3600 样本；
  - summary 从真实样本算 `peak_max_util`/`mean_max_util`/`mean_avg_util`；
    `mean_hops`/`mean_switch_hops` 从 `/api/traffic/status` 的活跃流
    `hops`/`switch_path` 汇总（实时路由结果，不是端口统计），
    `hops_source="live_route"`。
- API：`/api/captures/status`、`/api/captures`、`/api/captures/<id>`、
  `/api/showcase/topologies`、`/api/showcase/datasets?signature=`
  （显式路由，早于 agent fallback）。
- T27 面板新增「负载标签（重载/轻载/自定义，默认重载）」和可选备注；
  启动请求带 `sdnviz`，Flask 转发 P3 前剥离。启动/停止终端会打印采集 id、
  标签与样本数。
- 展示页「算法对比」：合并 bundled `summary_grid` 与本机 captures；
  默认 SPF/CUSTOM，MST 可选；利用率图同时画峰值最大/平均，跳数图单独；
  每个 (负载,策略) 取最新本机采集，缺失组合不补零；列出数据来源/时间/
  样本/备注。**bundled 有 4×4 heavy/light 真实 P3 场景**，以及
  `demo_custom_trap` 的算法推演对比（`summary_custom_trap.json`）；
  dumbbell 没有随包历史，必须在本机压测采集后才有数据；funnel 的
  `capabilities.compare=false`，算法对比页明确提示「仅用于局限回放」，
  不再把 funnel 的空载采集画成算法结果。
  受 P3 动态拓扑限制，非基线拓扑不允许压测；要采集 dumbbell/funnel，
  请用 `start_all.py --spec topology_specs/p3_dumbbell.json`（或 funnel）
  作为启动基线，再跑一次压测。
  新采集的 `mean_hops` 来自 P3 活跃流的路由结果（标「实时路由」）；
  旧采集没有该字段时，如果同一 (负载,策略) 有 bundled/算法参考，
  用参考值并标「P3 预置参考」或「算法推演」，没有参考才留空。
  summary 每次带时间戳重新读取，避免旧页面缓存了修复前的 null 指标。
- 采集 summary 增加 `valid`（峰值 active_flows > 0）。没有活跃流的采集
  不进入图表，只在来源列表标「无效采集：没有活跃流」。
- 对比页新增「数据源：预置数据 / 实测采集」：
  - 预置数据按拓扑的 `compare_summary` 读取：grid 用
    `summary_grid.json`（真实 heavy/light），`demo_custom_trap` 用
    `summary_custom_trap.json`（P3 算法推演，明确标非实测），默认选中；
  - 实测采集只读 `/api/showcase/datasets?signature=` 的本机 captures；
  - 两种模式都按拓扑签名过滤，funnel 仍不参与对比；dumbbell/funnel
    没有预置数据时明确提示，不合成。
  - 实测模式优先使用实时路由跳数；旧采集没有跳数时用同拓扑的预置/
    算法参考补齐并标注来源，不把两种来源混为一条无标注的柱。
- 修复 `tools/build_showcase_data.py` 的 summary 提取：此前误从
  `{summary,samples}` 外层取字段，`summary_grid` 全为 null；现从
  `strategy.summary` 读取，grid heavy/light 的真实指标已恢复。
- 验证：169 项测试全绿（新增 capture service/signature/route/summary/无效采集测试）；
  无头 Firefox 实测对比图 6 组 bundled、SPF/CUSTOM 序列、MST 开关、
  本机采集覆盖 bundled、custom 负载类别、缺失跳数留空均正常。
- **2026-11-23 再次修订**：预置数据源与跳数图已从对比页删除；页面只读
  本机实测采集，新增「采集拓扑」选择器与全量刷新。上述 bundled/跳数
  描述仅作为 T34 历史实现记录，不再是当前 UI。

### T35 原始方案：funnel 局限回放 + 一键录制闭环（已被 2026-11-23 修订取代）

- 展示页「局限性回放」页签新增 `🎥 一键录制真实拥堵场景`
  （`#limitRecord`）：点击后按钮禁用并显示「录制中… 请稍候
  （应用 funnel → 等待就绪 → all→h4 → 停止 → 打包）」；成功后立即
  读取返回 JSON、切到局限性回放并**自动开始播放**；失败显示明确原因。
- 后端 `POST /api/demo/record_funnel`（单实例，409 busy）自动执行：
  1. 检查 editor/rebuild/压测冲突，必要时先停现有压测；
  2. 通过 agent 重建并应用 `p3_funnel_single_sink`；
  3. 等待 topology ready、`default_flows_installed==4*N`、h1↔h4 warm ping；
  4. 启动本地高负载 trace `backend/p3_traces/funnel_all_to_h4.json`
     （h1/h2/h3 从 t=0 同时以 6 Mbps 发往 h4，合计 18 Mbps）；
  5. 后台 **0.5s** 采样所有链路 utilization/max/avg/active_flows，
     持续 **15s** 后自动 stop，再采 5s 回落尾部；
  6. 等 `active_flows=0`，生成逐链路样本 JSON；
  7. 写入 `static/data/p3_showcase/limitation/funnel_capture_<时间戳>.json`
     （新文件，不覆盖），原子更新 `index.json` 的 limitation 指针；
  8. 返回 `{ok,url,file,duration_s,samples,summary,min_cut_link}`。
- 可选 `GET /api/demo/record_funnel/status` 返回 stage/elapsed/active_flows，
  前端显示阶段进度；P3 统计实际约 2s，0.5s 轮询只做更频繁读取，标注真实分辨率。
- 文件写入固定目录 + 白名单 basename + 临时文件/`os.replace`，不接受任意路径；
  失败/超时清理临时文件。录制按钮只在真实栈在线时可用；离线仍可回放已保存文件。
- 回放：时间轴/播放暂停/重播；四段利用率着色，h4 接入链路变红/超卖；
  min-cut 说明与当前 max/avg；包含停止后回落尾部。
- 无打包数据时显示“局限回放数据尚未采集”，不伪造。
- 验收：前端点按钮即可完成重建→压测→停止→打包→自动回放，无需终端命令；
  刷新页面/仅 Flask 时仍能离线回放。

**实现（2026-11-23）**：

- 新增 `backend/demo_recorder.py` + 路由：
  - `POST /api/demo/record_funnel`（单实例，busy 409）；
  - `GET /api/demo/record_funnel/status`（stage/elapsed/active_flows/
    error/result）。
  - 流程：停旧压测 → Flask 自调用应用 `p3_funnel_single_sink` 并等
    job done → agent `validate_p3(allow_non_baseline=1)`（仅录制线程，
    普通 T27 仍被基线门保护）→ 直接 `p3_client.traffic_start` 加载
    `backend/p3_traces/funnel_all_to_h4.json`（h1/h2/h3 同时 6 Mbps
    发往 h4，合计 18 Mbps）→ 等 active>0 →
    0.5s 采样 15s → stop → 再采 5s 回落 → 等 active=0 →
    写 `static/data/p3_showcase/limitation/funnel_capture_<时间戳>.json`
    （新文件，临时文件 + `os.replace`）→ 更新 `index.json` funnel
    `limitation` 指针。失败不写文件/不改索引，并关闭流量。
  - 录制后调用普通 `validate_p3` 复位，避免非基线 p3_ready 残留。
- 前端「局限性回放」页签：
  - 顶部「🎥 一键录制真实拥堵场景」+ 分阶段状态文字；
  - 录制成功自动读取返回 URL 并自动播放；
  - 独立只读 vis 画布（用回放文件里的 spec 重建，不依赖当前实时网络）；
  - 时间轴/播放/暂停/重播，显示 t/max/avg/活跃流/瓶颈链路；
  - 四段利用率着色、h4 接入链路红色/超卖与 min-cut 说明；
  - 页面刷新或仅 Flask 时直接离线回放。
- 预置离线回放：`tools/build_limitation_data.py` 从真实 P3
  `results/scenarios/heavy_4x4.json` 的 CUSTOM 逐链路样本生成
  `limitation/grid_heavy_custom.json`，在 grid 拓扑上默认展示；这是真实
  P3 历史数据，标注「历史回放 · 非实时」，不是合成数据。
- 验证：173 项测试全绿（新增 demo_recorder 全流程 mock、busy/status
  路由、预置 limitation 形状测试）；无头 Firefox 实测预置回放：
  73 帧、20 节点/28 链路、瓶颈 h4–s16 峰值 100.14%、播放时间轴推进。

**修复（2026-11-23，录制场景流量过小 / h1 无流）**：

- 原因：录制原来复用 P3 的 `trace_single_sink_20261114_light.json`。
  该 trace 在录制的前 15s 内只有 h2/h3（约 5 Mbps，瓶颈仅约 50%、
  只短暂黄色），h1 的第一条流从 **17.259s** 才开始，录制窗口结束前
  h1 根本没有流量。
- 现在录制使用本地 `backend/p3_traces/funnel_all_to_h4.json`：
  h1/h2/h3 在 `t=0` 同时各发 6 Mbps（合计 18 Mbps），持续 45s，
  15s 录制窗口内三台主机都持续有流，h4 接入链路打满 10 Mbps。
- P3 端口统计是 EWMA（α=0.5、2s 周期），刚启动时利用率会从 0 爬升。
  录制新增 `waiting_congestion` 阶段：先等 `max_util >= 80%` 连续确认
  两次（最多 20s），再开始 15s 采样；等不到就返回 504
  `congestion_not_reached` 并取消录制，不保存低负载回放。
- `DemoRecorder.start()` 增加 trace 预检：必须全部发往 h4、开场 1s 内
  覆盖所有源主机、合计 ≥12 Mbps、且每台源主机的流覆盖
  「预热 20s + 录制 15s」；不满足返回 400 `trace_not_congesting`，
  不再录出“瓶颈只闪一下”的误导回放。
- `_wait_flows_started` 从“有任意活跃流”改为“h1/h2/h3 三条流都在
  `flows` 里”，避免 h1 路由失败时仍录出只有 h2/h3 的场景。
- 实测新 trace（当前 funnel 网络、SPF）：3 条流 h1/h2/h3 全部活跃，
  预热 6.1s 后 max_util 84.8%，随后 15s 采样 30 帧，
  max_util 84.8%–99.9%、均值 96.5%，瓶颈稳定在红色区间。
- 旧的低负载录制 `funnel_capture_20261123-221707-095456.json`
  已从 `index.json` 解除引用（文件保留），funnel 页在重新录制前
  显示“暂无回放数据”，不再展示只有 h2/h3、瓶颈一闪黄的错误场景。

**修订（2026-11-23）：局限性回放 → 局限性分析（CUSTOM 贪心陷阱）**

- 页签/标题改为 **「局限性分析」**；顶部徽标改为 `离线展示 · 非实时`，
  页内 kicker 明确 `P3 算法推演 · 非实测`。
- 新场景 `topology_specs/demo_custom_trap.json`：6 交换机/4 主机/10 链路，
  全部 10 Mbps。X=`s1-s2-s6` 短路，Y=`s1-s3-s4-s5-s6` 绕路；
  h1-s1、h2-s4、h3-s6、h4-s5。流剧本 F0 h1→h3 4 Mbps、F1 h1→h3 5 Mbps、
  F2 h2→h4 6 Mbps。
- 数据由 `tools/build_custom_limitation_data.py` 调用 P3 真实
  `residual.py` / `spf.py` / `mst.py` 离线逐流推演，写入
  `limitation/custom_greedy_trap.json`，不是 iperf/端口实测。
- 结果：SPF/MST F1 留在 X，峰值 90%、0 超卖；CUSTOM 把 F1 改到 Y
  （内部 50%，两端 90%），F2 到达时 `s4-s5` 的 `5+6=11/10=110%`，
  1 条流超卖，F1 由 2 跳变 4 跳。
- 前端：场景选择器 `#limitScenario`（独立于顶部全局拓扑下拉）、
  SPF/MST/CUSTOM 切换、初始/F0/F1/F2 逐流步进、播放/重播；
  侧栏知识卡（标题/摘要/事实/对比表/结论）说明「逐流贪心 + 不重路由 +
  无未来预留」；当前流路径琥珀色加粗，超卖链路紫色虚线。
- 算法对比页（2026-11-23 再次简化）：删除「预置数据 / 实测采集」切换
  与平均跳数图，页面改为**只读本机实测采集的利用率对比**；新增
  「采集拓扑」下拉（从 `/api/showcase/datasets` 全量分组，默认跟随最新
  采集，也可固定某拓扑），「刷新采集」重新拉取全量，解决“新采集不出现”。
  预置数据不再由页面读取，`compare_summary` 指针已从 index 移除；
  `summary_grid.json`/`summary_custom_trap.json` 文件保留但不再引用。
  利用率图的两组柱：`peak_max_util`（全采集/全链路最大峰值）与
  `mean_active_link_peak_util`（先求每条链路在整次采集中的峰值，
  只保留峰值 >0.05% 的活跃链路，再对活跃链路峰值求平均；
  `active_links` 记录分母）。旧字段 `mean_avg_util` 是“每个样本的全链路
  平均，再对时间求平均”，`mean_link_peak_util` 是含空闲链路的峰值平均，
  两者都保留作参考，但不再用于对比柱。
- 展示页移除「一键录制」按钮与前端轮询；后端
  `backend/demo_recorder.py`、`/api/demo/record_funnel*`、
  `backend/p3_traces/funnel_all_to_h4.json` 及测试保留为数据维护能力。
- `index.json`：新增 demo 条目与 `limitation_default`；移除 grid 的
  limitation 指针（grid history/compare 不变），旧
  `grid_heavy_custom.json` 文件保留但不被引用。`build_showcase_data.py`
  已同步；`build_limitation_data.py` 改为只写旧文件、不再改 index。
- 验证：186 项测试全绿；无头 Firefox 文本探针确认
  `局限性分析`、场景 `demo_custom_trap`、10 节点/10 链路、F2 默认
  CUSTOM 显示 `110.00%` / `1 条流 · s4–s5 110.00%`，切 SPF 显示
  `90.00%` / `0 条流`，知识卡与对比表内容正确；未保存截图。

### 4.5 利用率配色 token（T29）

| 利用率 | 主题 A | 主题 B | 线宽 | 标记 |
|---|---|---|---|---|
| `[0, 40)` | `#7EB89E` | `#96B888` | 2.2 | — |
| `[40, 80)` | `#E2C698` | `#E8C88C` | 3.2 | — |
| `[80, 100]` | `#CC8898` | `#D88C84` | 4.6 | 呼吸 |
| `> 100` | `#987EBC` | `#A490BC` | 4.6 | 虚线 + 「超卖」 |

- token 名：`--util-low` / `--util-mid` / `--util-high` / `--util-over`；
  浅色与深色模式使用同一组色，靠线宽/呼吸/标签区分；若深色对比不足，
  后续只加同色相提亮变体，不改 hue。
- 单位固定为百分比；P3 `/api/route` 的 `max_utilization` 是 0–1 小数，
  只在路由结果展示时 ×100，不与 topology/metrics 的百分比混用。
- 无 utilization（`null`）时回退现有速率色阶，并在图例/状态标注
  「无利用率数据」，不估算。

### T16 路径卡保留与修正（含 T16R 去箭头修订）

**实现（2026-11-12，2026-11-20 修订）**：

- 保留 BFS/DFS、计算/应用/清除、双向。
- `tokens.css` 新增 `--path-amber`：浅色 `#E3A455`、深色 `#F0B76A`；
  `palette()` 暴露 `amber`。
- 计算/应用后进入静态路径态（`S.ping.active`，与 ping 动画 `S.ping.fx` 互斥）：
  - 路径物理链路琥珀色、宽 4.6，其余链路 `edgeDim`、宽 1（路径外压暗）；
    拓扑上不显示流量颜色/数字；
  - 路径节点图标进入 `path` 态（琥珀描边/光环，尺寸 ×1.15），非路径节点
    opacity 0.62；悬停/选中/拖动仍可临时提亮。
- **T16R（用户 2026-11-20）**：静态路径**不再显示任何 `ov:` 去/回程方向箭头**。
  `setPathState()` 不再填写 `S.ping.visible`，`ov:` 边保持 hidden；
  「同时下发反向路径」复选框只影响 `/api/path/apply|clear` 的请求体。
- `clearPath()` 成功后 `hidePathOverlay()` + `recompute(true)`，琥珀层与
  节点强调一起消失，流量着色恢复。
- 重复计算/应用只重置 `shown/pathLinks`，不叠加边，边总数不变。

**验证（无截图，程序化探针）**：

- `node --check` 通过；单测全绿。
- 无头 Firefox + 真实 Ryu（random20，h1→h4，路径 6 节点 / 5 链路）：
  - 计算后 5 条路径边全为 `#E3A455`、宽 4.6、`hidden=false`；20 条非路径边
    `edgeDim`、宽 1；所有边 label 为空；
  - **`ov:` 可见边 = 0**；切换双向复选框也不出现箭头；
  - 路径节点全部 opacity 1 且图标等于 `iconDataUri(group,"path")`；
    非路径节点全部 opacity 0.62 且为 normal 图标；
  - 深色主题下琥珀变 `#F0B76A`，非路径 `edgeDim` 同步切深色；
  - `clearPath()` 后 `active=false`、路径归零、`ov:` 可见 0、
    边宽恢复 1.5、节点尺寸恢复；
  - `applyPath()` 同样出现琥珀层；连续应用两次边总数不变，未叠色。
- 真实浏览器人工验收项：计算/应用即出现琥珀色整路径，节点琥珀描边、
  路径外压暗；**没有方向箭头**；清除后完全消失。用户验收后 T16 标 ✅。

### T17 路径琥珀色与清除（已并入 T16）

- `--path-amber`、琥珀色整路径、节点描边/路径外压暗、`clearPath()` 复位
  均已实现；不再单独验收。

### T18 去/回程箭头颜色（已废弃）

- 原计划要求「去程蓝、回程绿」箭头；用户 2026-11-20 决定**删除静态路径的
  方向箭头**，只保留琥珀色。T18 不再实现，相关代码路径保持 hidden。

### T19 拓扑文件库（已前移）

内容与验收见 **T9C**；该任务已前移到 T10 之前，编号保留在表中仅用于追溯。

### T20 文档收尾 + 全量回归

- 更新 `CLAUDE.md`：P3 控制器/端口（6653/8080/8090/9000/8000）、
  `backend/p3_traffic` 位置、P3 就绪与安全契约、命名空间路由、
  四段利用率、capture/replay 存储、旧页面停用、任务状态。
- 更新 `PLAN.md` 架构/API/任务表/风险；本文件标记归档。
- 旧页面 `mininet-topo.html` / `mininet-topo-v2.html` / `serve.py`
  加停用说明（保留文件，仅历史参考）。
- 跑 `./run_tests.sh`；按 §7 真实环境清单逐项验收 integration prompt §10；
  回归「不破坏清单」。
- 验收：文档与代码一致；测试全绿；新旧功能逐项可用。

### T21 Ping 演示动画 + 流量高亮稳定性（2026-11-09 提出，2026-11-12 重定义）

**用户 2026-11-12 的新要求（本任务验收标准）**：

1. ping 时不要用箭头表示方向；改为在链路上定向移动的**光点**，模拟数据传递；
2. ping 结束时，拓扑图上的所有光点与其他变化消失，回归初始状态。
3. 光点必须**沿链路曲线**跑（不能按节点中心直线插值，否则会「到处乱飞」）；
4. 同一时刻只有**一个主光点**（可带短拖尾），不要每条链路各一个；
5. 光点颜色跟随当前主题，ping 期间**不显示流量颜色/数字**，
   并用一种明显方式把 ping 路径与其他链路区分开（主题色加粗 + 其他链路淡化）。

原反馈「ping 时只有部分链路亮、颜色不稳定」仍作为背景，但不是本任务的主验收项。

**实现**：

- 删除 ping 路径对 `ov:` 箭头的使用：`startPingOnce` / `startContinuousPing`
  只调用 `startPingFx(result)`，不再 `showStaticPath(result)`；因此 ping 期间
  `S.ping.active === false`，所有 `ov:` 边保持 `hidden:true`，不会出现箭头。
  ping 动画期间如果用户点「计算/应用路径」，`setPathState()` 只记录
  `S.path.last` 并返回，不点亮箭头。
- 覆盖层 `<canvas id="pingFx">`（`static/index.html`，`stage.css` 绝对定位、
  `pointer-events:none`）只画**一个主光点 + 最多 3 段短拖尾**：
  - 几何每帧重新采样 `network.body.edges[id].edgeType.getPoint(t, via)`
    （`continuous` 边就是实际绘制的二次贝塞尔），再 `network.canvasToDOM()`
    转成覆盖层坐标；物理链路方向与 ping 方向相反时用 `1-t` 翻转。
    各链路折线按 ping 顺序拼接，链路之间穿过中间节点中心，避免瞬移。
  - 全路径按 DOM 弧长定位光点，速度 `FX_SPEED = 0.28 px/ms`（总时长最短
    900ms），到终点后停顿 220ms 再循环；两端按距离淡入淡出；拖尾取光点
    后方 8/16/28px 的同一路径点。
  - 坐标不做缓存，所以拖动、缩放、平移后光点仍贴线；`edgeType` 缺失时
    回退到端点/节点中心直线，不抛错。光晕是预渲染径向渐变精灵
    `drawImage`（按主题色缓存，DPR/颜色变化才重建），**不用 `shadowBlur`**。
  - 30fps 节流（`FX_FRAME_MS = 33`），只在有 fx 时跑 rAF；切后台不画，
    帧间隔 >250ms 时把多出的时间从相位扣除，避免光点瞬移。
  - `REDUCE_MOTION` 下不循环移动，只在目的端停一个静态主题色点，路径强调保留。
- ping 演示配色固定为：**主题 A 链路 `#3F8FA0` / 光点 `#2F9FB5`；
  主题 B 链路 `#4F7FC4` / 光点 `#3D8CE0`**（`pingFxColors()`，不随深浅色变化；
  比初版 `#D8E6EA/#9DBFC3`、`#C7D5E8` 更深、更饱和、更显眼）。
  光点精灵中心为混白 55% 的亮色，向外依次过渡到本体色（62%）、淡辉光（20%）
  直至透明，**不画纯色实心核心**；`resetIcons()` 同时清空精灵缓存，
  切换 A/B 主题后下一次绘制立即用新颜色。
- ping 动画期间（`S.ping.fx` 存在）拓扑样式整体切换：
  - `computeAlarmNodes()` 返回空、`recompute()` 不计算速率标签；
  - `styleForEdge()` 不使用 `S.rates` 的颜色/宽度/数字：路径链路
    `P.fwd`、宽 3.4，其余链路 `P.edgeDim`、宽 1；悬停/选中/拖动仍保留
    提亮反馈，但不显示速率数字、不加箭头；
  - `styleForNode()` 路径节点保持正常/主题色选中态，非路径节点 opacity 0.68；
  - 底部状态与侧栏统计面板不受影响，继续显示真实数值。
- 结束/停止/失败/切换拓扑/进入编辑器都走 `stopPingFx(true)`：取消 rAF、
  清空并隐藏画布、取消 `ov:` 路径叠加、清空路径状态，并清掉流量 hold 与
  `S.ratesByLink/S.nodeRates/S.rates`，让拓扑立即回到空闲初始态。
- 原有稳定性措施保留：流表增量 `HOLD_MS = 2500` 线性衰减（只延长已观测到
  的边），任务期 `POLL_FAST_MS = 300`。
- 用运行令牌 `T.pingRunToken` 防止过期的路径/启动响应在停止后重新点亮光点。

**验证（无截图，程序化探针）**：

- `node --check` 全部 JS 通过；`unittest` 115 项全绿。
- 无头 Firefox + 真实运行中的 Ryu/Mininet（random20，h1→h4）：
  - 持续 ping 期间 `ping.fx` 存在、`principalCount = 1`、`trailCount ≤ 3`、
    `fallbacks = 0`、5 条路径链路 `spanCount = 5`；
  - 曲线贴合：独立用 `edgeType.getPoint()` 稠密采样路径曲线，选弦→曲线
    偏差最大的链路（实测 23.2px），光点到曲线距离 1.4–5.2px、到直线弦
    20.7px，证明光点走的是曲线而不是弦；
  - 覆盖层 181 个非透明采样像素中仅 3 个距曲线 >14px（精灵/抗锯齿边缘），
    缩放 1.2× + 平移 (+40,+25) 后 0 个超出、最大距离 13.4px；
  - 所有物理边 `label` 为空、无速率色：路径边主题 A `#3F8FA0` / 主题 B
    `#4F7FC4`、宽 3.4，非路径边 `edgeDim` 宽 1；`nodeAlarm` 为空、
    `ov:` 可见边 0；
  - 主题：A 下路径边 5 条全为 `#3F8FA0`、光点 `themeColor = #2F9FB5`；
    切 B 后路径边变 `#4F7FC4`、光点变 `#3D8CE0`，精灵重建恰好 1 次；
    光点像素从中心到 6px、12px、18px alpha 依次衰减，确认是渐变辉光
    而非纯色实心；
  - 停止后 300ms 内 `fx=null`、覆盖层不可见、画布 alpha 像素 0、
    `pathLinks/pathNodes` 为空、`rates` 为空、无可见 `ov:`；
  - 先「计算路径」产生箭头叠加，再启动 ping：箭头立即消失；ping 结束后
    路径叠加不恢复；
  - `edgeType = null` 时 `fallbacks > 0` 且光点位置有限、不抛错；
  - 单次 ping（2 包 × 0.3s）同样出现主光点（`paintedFrames ≥ 3`），结束后
    `fx` 自动清空。
- 真实浏览器人工验收项：ping 时只有一个主题色光点贴着链路曲线从源移动到
  目的（带短拖尾），无箭头；ping 期间无流量颜色/数字，路径主题色加粗、
  其他链路淡化；结束后拓扑恢复空闲，无残留颜色/数字/光点。

## 4.9 阶段回滚与不破坏清单

**回滚点**：每阶段改动前把相关文件备份到
`.backup/<phase>-<date>/`（本目录不是 git 仓库）；文档写明恢复哪些文件即可
退回上一阶段。阶段 A 的备份必须包含 `start_all.py`、`mininet_agent.py`、
`app.py`、`config.py`、`backend/`、`static/js/app.js`。

**每阶段必须回归的已验收功能**：

- 编辑器手绘/模板/AI 草稿、校验、draft 恢复；
- 拓扑库列表/详情/上传/复制/下载/删除保护/active-baseline/apply 结算；
- 拓扑重建与失败回滚、`--no-cli` 限制；
- 单次/持续 Ping、PingAll、UDP；job 上限/淘汰/90s reaper；
- BFS/DFS 计算/应用/清除、静态琥珀路径（T16R 后无方向箭头）；
- T21 单光点 ping 动画与完整复位；
- 拖拽/缩放/布局记忆/主题切换/告警图标/终端；
- 宿主机访问、防缓存、sudo askpass/日志、错误 envelope。

### 4.10 主机测试流量范围与载荷单位（2026-11-20，待验收）

- 在 `#paneTest` 的流速输入框下方加常驻范围提示：
  「载荷 8–65000 B（0.008–63.477 KB） · 包数 1–100（PingAll ≤20） ·
  间隔 0.2–10 s · 时长 1–60 s（PingAll/UDP）」。
- 载荷单位从固定 `B` 文本改为 `#testSizeUnit` 下拉：`B` / `KB`；
  `1 KB = 1024 B`。切换单位时只换算显示，实际字节数不变；
  输入框的 `min/max/step` 随单位切换（B：8/65000/1；KB：0.008/63.477/0.001），
  单位选择存 `localStorage.sdnviz.test.sizeUnit`。
- `readTestInputs()` 统一换算成字节写入 `S.test.size`，再按当前单位回显；
  超出范围按字节夹取（如 KB 输入 100 → 63.477 KB = 65000 B）。
- 验证（无头 Firefox）：初始 B/56；切 KB 显示 0.055、`size` 仍 56；
  输入 2 KB → `size=2048`；切回 B 显示 2048；KB 输入 100 → 63.477 / 65000；
  范围提示文本存在。运行中的 Ping/UDP 不会因单纯切换单位而重启。

## 5. 本轮明确移除 / 不做

- **不做** P3 算法本身（Ryu 负责 SPF/MST/Custom 与流表/利用率）；
  前端只发指令、展示；复制进 sdn-viz 的只有流量引擎。
- **不做** Mock 回退；P3/Ryu/engine 接口缺失时明确报错。
- **退役** P2 `topo_discovery.py`；旧页面 `mininet-topo.html` /
  `mininet-topo-v2.html` / `serve.py` 标记停用，新工作台为唯一支持入口。
- **删除** 静态路径的去/回程方向箭头（T16R）；保留琥珀色路径。
- **保留** T21 单光点 ping 演示；单次/持续 Ping、PingAll、UDP、BFS/DFS。
- **保留** 编辑器、AI 生成、拓扑库、拖拽布局、主题、宿主机访问。
- **保留** 流体背景、毛玻璃、微交互、视差；不以删视觉换性能。
- **不修改** `/home/lab/project2`、P3 控制器算法与拓扑类。
- DeepSeek key 只从环境变量读取，不进前端/日志/响应。

## 6. 风险与对策

| 风险 | 对策 |
|---|---|
| `/api/health`、`/api/topology` 路径冲突 | Flask 只用自有聚合路由；P3 走 `/api/p3/*` 命名空间与 `p3_client` 内部读取 |
| `/api/*` 兜底把 traffic 发到 agent 9000 | 所有 P3 路由在 app.py 显式注册，先于 fallback |
| path/apply priority 100 与 P3 默认流冲突 | path_service 改 priority 150，cookie 保持 0xD20D；回归路径测试 |
| `/api/route` 的 max_utilization 是 0–1 小数 | 只在路由结果展示时 ×100；topology/metrics 的百分比分开处理 |
| P3 `weight` 静态 1.0、`mst_edges` 恒空 | UI 标注「静态权重」「MST 由控制器计算」，不伪造边列表 |
| 引擎 import/atexit/replace_hosts | 包内相对导入、slim config、单 ProcessManager、replace_hosts 409 |
| rebuild 与 engine/job 竞态 | 固定顺序 engine.stop→active=0→stop jobs→recheck→net.stop；失败保持停止 |
| trace 任意路径 | `P3_TRACES` 白名单 + 库内 basename；采集/回放只读 |
| P3 代理 2s 超时导致 stop 503 | stop 后轮询 status 到 running=false/active=0 再恢复按钮 |
| 呼吸动画 + 毛玻璃叠加 | 呼吸只作用于 ≥80% 边，约 2Hz 批量更新；不用 canvas shadowBlur |
| ECharts 下载失败 | 本地 vendor；失败立即报告，不静默改用 CDN 或假图 |
| 左侧栏过长 | 只加「流量」「实验」两个顶级页签；实验内再分子页签 |
| 旧页面依赖 P2 `/topology` | 文档标记停用；不为旧页面加兼容层 |
| 拓扑文件/captures 越存越多 | 时间戳命名；不自动删除；文档说明清理方式 |

## 7. 验证

```bash
cd /home/lab/sdn-viz
./run_tests.sh
# 等价于：
PYTHONPATH=/usr/lib/python3/dist-packages .venv/bin/python -m unittest discover -s tests
for f in static/js/*.js; do node --check "$f"; done
```

真实环境（用户启动 `start_all.py`）：

1. 默认 grid4x4 → 宿主机浏览器打开 `http://<IP>:8000`；
2. `/api/health` 同时显示 P3 控制器、agent、engine；4 主机、
   `default_flows_installed == 64`；
3. 左侧栏启动/停止随机流量，活跃流数变化；停止后归零；
4. 切换 SPF/MST/Custom，徽标与后端一致；
5. 利用率四段配色、>100% 紫色虚线与「超卖」可见；折线图持续更新；
6. 点击交换机看到流表；点击边看到利用率/容量/权重等完整指标；
7. 重建：流量运行中 apply 新拓扑，engine 先停、无 iperf/僵尸，
   重建后可再次启动；
8. 手动拓扑含 h1/h4 且连通、10Mbps → 压测可用；缺主机/断连/非 10Mbps
   → 明确错误但 ping/UDP 仍可用；
9. 局限场景：h4 接入链路变红/超卖，stop 后回落；
10. 对比回放：一栏实时、两栏历史均有「历史回放，非实时」标签；
    本机采集可保存并参与两栏匹配；
11. 旧功能：单次/持续 Ping、PingAll、UDP、路径计算/应用/清除
    （无方向箭头）、拓扑库、编辑器/AI、拖拽布局全部可用；
12. Ryu/P3/engine 离线时页面明确报错，不出现假数据。
