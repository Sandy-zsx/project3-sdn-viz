# UI 深度交互重构 · 代码结构说明

> 对应需求：6 点 UI/交互修复
> 状态：**已确认并实现**（`ui-demo.html` 已按本文改造；真实 Ryu 数据接入见 §0.1）
> 目标文件：`ui-demo.html`（单文件、无构建；结构与后续 `index.html` 保持一致）

---

## 0.1 最终实现与本文设计的差异（以本节为准）

确认后的四条要求已经落到代码里，和下面早期设计稿不一致的地方以此为准：

1. **Ping 不用虚线流动**。去程/回程改为**实线有向弧 + 一个沿弧线滚动的发光圆点**：
   每 480ms 推进一跳，圆点用与 vis `curvedCW` 相同的 via 点做二次贝塞尔插值，
   因此贴着弧线走；到目的主机闪一次脉冲，停 500ms 后原路返回（绿色）。
   进入 Ping 模式自动播放 h1→h4，终端里可切换源/目的（切换后自动重播），
   旁边有 ↻ 重播按钮。整条时间线由一个 `requestAnimationFrame` 单时钟驱动，
   没有 setTimeout 链，切换模式/重播时会正确取消上一轮。
2. **3D 倾斜只给浮动卡片**：`#nodeInspector` 与 `#edgePopover` 各 3.5°，
   转发终端 2°（终端只轻微倾斜，保证日志仍然好读）；
   侧边栏与主面板不倾斜（避免倾斜后露出页面边缘、破坏滑轨对齐）。
3. **曲率用 `roundness: 0.42`**：基础链路 `continuous`；Ping 覆盖边用
   `curvedCW 0.22`，正反两个方向自然分居两侧。
4. **流表直接读真实接口**：`GET /stats/flow/{dpid}`（经 `serve.py` 转发到 Ryu），
   响应按 `{"<dpid>": [ ... ]}` 解析；失败时降级为本地 mock，检查器底部有
   「自动 / 模拟」切换，刷新按钮 ↻ 可原地重拉。顶栏状态点由 `/stats/switches`
   探测结果更新（`Ryu 实时` / `模拟数据`）。

其余实现细节（渲染管线、签名缓存、MST、复合权重、响应式）与下文一致。

## 0.2 浮动卡片可拖动（个性化位置）

三块浮动卡片都可以拖动标题栏自由摆放，位置按用户习惯记忆：

| 卡片 | 拖动把手 | 默认锚点 |
|---|---|---|
| 节点检查器 `#nodeInspector` | `.insp-head` | 舞台右上（`top/right:16px`） |
| 链路信息 `#edgePopover` | `.ep-head` | 跟随点击的边自动摆放 |
| 转发终端 `#terminal` | `.term-head` | 舞台左下（`left/bottom:18px`） |
| 拓扑编辑器 `#editorPanel` | `#editorPanelHead` | 舞台右上（`top/right:16px`，宽 320） |

实现要点：

- **Pointer Events + `setPointerCapture`**：拖动只改 `left/top`，同时在拖动期间
  把 `right/bottom` 置为 `auto`；不改 `transform`，所以与既有的 3D 倾斜互不冲突。
  拖动开始时给卡片加 `.is-dragging`，`bindTilt` 看到这个类直接跳过；
  结束后用 220ms 的 `__tiltSuppress` 压掉浏览器补发的那一次 `pointermove`，
  避免卡片停在拖拽末尾的倾角上。
- **边界约束**：以 `#stage` 的 `clientWidth/clientHeight` 为界，四周留 8px；
  卡片高度超过舞台时贴左上角，不会拖出可视区。
- **位置记忆**：`localStorage.sdnviz.demo.panels`
  形如 `{"inspector":{"left":500,"top":126}, "terminal":{...}, "edge":{...}}`，
  坐标以舞台左上角为原点。页面重载、关闭再打开、切换 Ping/实时模式都会沿用。
  `#edgePopover` 一旦被拖动过，之后打开别的链路也保持在用户放的位置。
- **复位**：双击任一标题栏空白处恢复该卡片的默认锚点并删除其存储项；
  `__demo.resetPanels()` 可一次复位全部（自动化验证用）。
- **移动端（≤720px）**：检查器是底部抽屉、终端是全宽条，拖动禁用；
  进入窄屏时清掉内联 `left/top/right/bottom`，交还给媒体查询，
  回到宽屏后重新应用记忆位置。
  **编辑器面板是例外**：它自己的断点是 **860px**（`mqEditorMobile` / `panelMobile`），
  不要复用 720px；≤860px 变贴底抽屉。另外面板打开前带 `hidden`（`display:none`），
  量不到尺寸，`applyStoredPanels()` 必须跳过隐藏面板，等 `openEditor()` 显示后再
  调 `applyPanelPosition("editor")`。编辑器的页签/折叠状态另存
  `localStorage.sdnviz.editor.chrome`。
- **长高处理**：拖动过的终端在 Ping 日志变长时，`addTerm()` 会在下一帧调用
  `ensurePanelInView()`，把卡片向上收到舞台内，保证最新一行不被裁掉；
  未拖动时仍由 CSS 的 `bottom` 锚定，自下而上生长。

---

## 0. 一句话方案

保留现有的主题系统、流体背景、毛玻璃、虚线接管和批量更新；把当前**分散的绘制函数**
收敛成一条「状态 → 样式 → 批量提交」的渲染管线，并在此基础上加三块新东西：

1. **微交互层**：鼠标光晕（transform 驱动）、浮层 3D 倾斜、边悬停；
2. **检查器层**：交换机详情内嵌流表表格、边属性 Popover；
3. **Ping 播放器**：`requestAnimationFrame` 时间线 + DOM 包标记 + 逐跳显示 vis 边。

Ping 不再用「一串 setTimeout 同时点亮双向虚线」，而是**单时钟、逐跳推进**。

---

## 1. 现状与改造边界

### 保留（已在本项目验证过，不重写）

| 模块 | 位置 | 原因 |
|---|---|---|
| 主题 A/B、深色、`prefers-reduced-motion` | `ui-demo.html` CSS tokens / `applyTheme()` | 视觉基线已确认 |
| 流体背景 `.mesh` 三个 blob | CSS `@keyframes drift-*` | 只外包一层视差，不改动画 |
| 毛玻璃 `.glass` | CSS | 统一加 `--tilt` 变量即可 |
| `_drawDashedLine` 接管 | `installDashHook()` | 虚线流动的唯一可行方式 |
| DataSet 批量更新 + 签名比对思路 | 来自 `CLAUDE.md` 坑点 13 | 防止 hover 把页面拖卡 |
| `ResizeObserver` 重 fit | `initGraph()` | 窄屏主机不被裁 |

### 重构（本次重点）

| 现状 | 问题 | 改为 |
|---|---|---|
| `paintNodes` / `paintTraffic` / `dimBaseEdges` / `paintOverlays` 各自直接 update | 新增 hover 聚焦后会互相覆盖 | 单一 `recompute()` 管线，按优先级合成 |
| `.node-card` 只有 3 个数字 | 放不下流表 | 右侧检查器 `#nodeInspector`，节点摘要 + 流表 |
| `TERM_STEPS` 独立 `setTimeout` | 日志与画面各跑各的，无法逐跳同步 | Ping 时间线统一发事件，日志与边在同帧触发 |
| Ping 进入即双向全亮 | 不符合时序要求 | 去程逐跳 → 到达闪烁 → 停顿 500ms → 回程逐跳 |
| 流量只有「灰 / 主题青」两档 | 丢失流量语义 | 灰 → 淡青 → 蓝 → 橙 → 红紫 连续色带 + 线宽 1→5 |

---

## 2. 单文件内的新分区

```text
ui-demo.html
├─ <style>
│  ├─ 00-tokens        :root / [data-theme] / [data-dark] / 流量色带变量
│  ├─ 10-mesh          .mesh、.blob-wrap（新增视差层）、.pointer-glow（新增）
│  ├─ 20-glass         .glass、.tilt、hover 上浮
│  ├─ 30-shell         topbar / sidebar / stage / mode-switch
│  ├─ 40-inspector     #nodeInspector（含 .flow-table）、#edgePopover
│  ├─ 50-ping          .ping-dot、.node-pulse、terminal、重播按钮
│  └─ 60-responsive    ≤980 / ≤720、reduced-motion
├─ <body>
│  ├─ .pointer-glow                    鼠标光晕（fixed，独立合成层）
│  ├─ .mesh > .blob-wrap×3 > .blob×3   背景（wrap 负责视差，blob 负责漂移）
│  ├─ header                           模式切换 + 主题/深色
│  ├─ main
│  │  ├─ aside.sidebar                 概览 / 吞吐 / 图例（新增色带图例）
│  │  └─ section.stage
│  │     ├─ #topology                  vis 画布（背景透明）
│  │     ├─ #nodeInspector             交换机详情 + 流表（右侧停靠）
│  │     ├─ #edgePopover               边属性卡（跟随点击点）
│  │     ├─ #pingLayer                 .ping-dot / .node-pulse（DOM 覆盖层）
│  │     └─ #terminal                  时序日志
└─ <script>
   ├─ 01-utils         rAF 节流、lerp、颜色插值、clamp、dom()
   ├─ 02-state         S：唯一的可视状态对象
   ├─ 03-data          NODES / LINKS / LINK_METRICS / FLOWS（mock，可替换为 fetch）
   ├─ 04-theme         applyTheme / palette / rateRamp
   ├─ 05-graph         buildElements / initGraph / installDashHook / dashLoop
   ├─ 06-render        recompute() / styleForNode() / styleForEdge() / commit()
   ├─ 07-traffic       tickTraffic / startTraffic / stopTraffic
   ├─ 08-ping          buildTimeline / PingPlayer / revealHop / spawnDot / pulseNode
   ├─ 09-inspector     showNode / renderFlowTable / refreshFlows / showEdge / hideAll
   ├─ 10-micro         initPointerGlow / bindTilt / hoverFocus
   ├─ 11-boot          事件绑定、debug 出口
   └─ __demo           自动化验证出口（扩展）
```

---

## 3. 状态模型与渲染管线

### 3.1 唯一状态对象

```js
var S = {
  mode: "traffic",            // traffic | ping
  theme: "a", dark: false,
  rates: [],                  // 16 条物理链路的 Mbps（Ping 模式下冻结）
  trafficFrozen: false,

  hoverNode: null,            // 鼠标悬停节点
  hoverEdge: null,            // 鼠标悬停边
  focusNode: null,            // 点击选中的节点（持续聚焦）
  selectedEdge: null,         // 点击选中的边

  ping: {
    active: false,
    phase: "idle",            // idle | fwd | hold | ret | done
    visibleFwd: 0,            // 已点亮的去程跳数
    visibleRet: 0,            // 已点亮的回程跳数
    dotFrom: null, dotTo: null, dotT: 0, dotDir: "fwd",
    t: 0, total: 0
  }
};
```

### 3.2 样式合成优先级

节点：

```text
主题基础色 → Ping 模式（路径内发光 / 路径外压暗）→ 悬停/选中聚焦（非邻居 opacity 0.18）→ 普通
```

边：

```text
主题基础色 → Ping 模式（未点亮=隐藏；已点亮=青/绿虚线）→ 聚焦（非邻居低透明）
→ 流量模式颜色映射（灰→青→蓝→橙→红紫）→ 悬停（加宽 + 高亮 + 指针）
```

优先级固定写在 `styleForNode()` / `styleForEdge()` 里，**任何交互都只改 `S`，不直接改样式**。
这样 hover、轮询、Ping 三套逻辑不会互相覆盖。

### 3.3 批量提交 + 签名缓存

```js
var sigNodes = new Map(), sigEdges = new Map();

function recompute(force) {
  var nBatch = [], eBatch = [];

  NODES.forEach(function (n) {
    var st = styleForNode(n);          // 完整样式对象
    var sig = JSON.stringify(st);
    if (force || sigNodes.get(n.id) !== sig) {
      sigNodes.set(n.id, sig);
      nBatch.push(Object.assign({ id: n.id }, st));
    }
  });
  // 边同理
  if (nBatch.length) nodes.update(nBatch);   // 一次 DataSet update = 一次重绘
  if (eBatch.length) edges.update(eBatch);
}
```

`hoverNode` / `hoverEdge` 的回调先写 `S`，再 `requestAnimationFrame(recompute)`，
一帧最多一次重绘；id 没变时 `recompute` 直接返回。这样即使鼠标快速划过整张图，
也不会出现「每移过一条边就整图重绘几次」的卡顿（对应 `CLAUDE.md` 坑点 13）。

---

## 4. 六点逐项设计

### 4.1 鼠标跟随光晕

**结构**：`body` 下固定一个 `.pointer-glow`，尺寸 720×720，独立合成层。

```css
.pointer-glow {
  position: fixed; left: 0; top: 0; width: 720px; height: 720px;
  pointer-events: none; z-index: 0; opacity: .55;
  background: radial-gradient(circle,
    color-mix(in srgb, var(--secondary) 24%, transparent) 0%,
    color-mix(in srgb, var(--primary) 12%, transparent) 34%,
    transparent 64%);
  transform: translate3d(-50%, -50%, 0);
  will-change: transform;
}
```

**JS**：`pointermove` 只更新 transform，不碰 `background`，避免每次移动重画渐变；
rAF 节流，一帧一次。

```js
var mx = 0, my = 0, glowRaf = null;
window.addEventListener("pointermove", function (e) {
  mx = e.clientX; my = e.clientY;
  if (glowRaf) return;
  glowRaf = requestAnimationFrame(function () {
    glowRaf = null;
    glow.style.transform = "translate3d(" + (mx - 360) + "px," + (my - 360) + "px,0)";
    // 背景视差：只动 wrap，不动 blob 自身的 drift 动画
    mesh.style.setProperty("--px", ((mx / innerWidth) - .5).toFixed(3));
    mesh.style.setProperty("--py", ((my / innerHeight) - .5).toFixed(3));
  });
});
```

**背景扰动**：给每个 blob 外包 `.blob-wrap`，`transform: translate3d(calc(var(--px)*18px), calc(var(--py)*18px), 0)`，
内层 `.blob` 保留原来的 `drift-a/b/c`。两层 transform 不冲突。

**降级**：`(pointer: coarse)`、`prefers-reduced-motion`、`document.hidden` 时隐藏光晕、关闭视差。

---

### 4.2 浮层 3D 倾斜

只作用于**浮动卡片**（节点检查器、边 Popover、终端），不作用于侧栏和顶栏：
侧栏是整块布局的一部分，倾斜会露出页面边缘；顶栏倾斜会破坏模式开关的滑轨对齐。

```js
function bindTilt(el, maxDeg) {          // maxDeg 默认 3.5
  var raf = null, lx = 0, ly = 0;
  el.addEventListener("pointermove", function (e) {
    var r = el.getBoundingClientRect();
    lx = (e.clientX - r.left) / r.width - .5;
    ly = (e.clientY - r.top) / r.height - .5;
    if (raf) return;
    raf = requestAnimationFrame(function () {
      raf = null;
      el.style.transform =
        "perspective(900px) rotateX(" + (-ly * maxDeg).toFixed(2) + "deg)" +
        " rotateY(" + (lx * maxDeg).toFixed(2) + "deg) translateY(-2px)";
    });
  });
  el.addEventListener("pointerleave", function () {
    el.style.transform = "";
  });
}
```

- `transform-style` 不需要 `preserve-3d`，卡片内部不做 3D 分层；
- 进入时加 `will-change: transform`，离开时移除，避免长期占用合成层；
- 触屏、reduced-motion 不绑定；
- 倾斜半径 3.5°，超过 6° 会让毛玻璃文字发虚。

---

### 4.3 连线悬停反馈

vis 自带 `hoverWidth`，但**不会自动把光标改成手型**，需要显式监听：

```js
network.on("hoverEdge", function (p) {
  S.hoverEdge = p.edge;
  stage.style.cursor = "pointer";
  scheduleRecompute();
});
network.on("blurEdge", function () {
  if (S.hoverEdge) { S.hoverEdge = null; stage.style.cursor = ""; scheduleRecompute(); }
});
```

样式：

```js
// styleForEdge 内
if (link.id === S.hoverEdge) {
  width += 2;
  color = isDark ? "rgba(182,169,200,.95)" : "rgba(120,105,150,.9)";
  shadow = { enabled: true, color: "rgba(160,155,195,.45)", size: 10, x: 0, y: 0 };
}
```

- 只给**当前悬停的一条边**开 `shadowBlur`，且它不参与 dash 动画，单条成本可接受；
  若实测软件渲染下掉帧，退回「加宽 + 提亮 + 外圈第二层浅色描边」。
- 基础宽度从 1 提到 1.5，既改善视觉也让点击命中更容易。

---

### 4.4 空间感、曲率、聚焦

**节点投影**：

```js
shadow: { enabled: true, color: isDark ? "rgba(0,0,0,.45)" : "rgba(70,72,90,.16)",
          size: 16, x: 0, y: 7 }
```

节点阴影是 vis 的 `shadowBlur`。它在**静态画布**上没有额外成本，但 Ping 模式下
`dashLoop` 以 30fps 整图重绘，节点阴影会每帧重新模糊。因此：

- 节点阴影 `size` 控制在 12–16，不使用 30+ 的大范围柔光；
- 路径光晕用 DOM `.node-pulse`（CSS 动画，独立合成层）实现，不靠 `shadow.size` 做呼吸；
- Ping 模式只给路径节点保留光晕，非路径节点关闭阴影并压暗。

**边曲率**：基础物理链路统一改为

```js
smooth: { enabled: true, type: "continuous", roundness: 0.5 }
```

- `continuous` 会让所有边按共同方向轻微弯曲，交叉处不再粘成一条；
- Ping 叠加弧仍用 `curvedCW 0.22`，与基础边走不同侧；
- Ping 模式下**路径上的基础边隐藏**，只留叠加弧，避免「一条曲边 + 一条弧」双线；
- 非路径基础边压到 `rgba(...,.05)`，作为背景网保留。

**聚焦**：鼠标悬停或点击节点时，邻居高亮、其余变暗：

```js
function focusSet(id) {                       // 邻接表预计算
  var set = {}; set[id] = true;
  ADJ[id].forEach(function (nb) { set[nb] = true; });
  return set;
}
// 节点：非集合 opacity 0.18；集合 opacity 1，边框提亮
// 边：非集合 color 透明度降到 0.06；集合保持正常/加亮
```

使用 vis 节点原生 `opacity` 属性（9.1.9 支持并做 0–1 校验）；边没有可靠的
`opacity` 选项，改为在颜色字符串里带 alpha，视觉效果一致。

优先级：`Ping 模式 > 点击选中 > 悬停 > 普通`。Ping 播放中禁用鼠标聚焦，避免
两种「压暗」叠加导致整图发灰。

---

### 4.5 节点详情：完整流表

从「跟随节点的小卡」改为**右侧停靠检查器**（宽 380px，`position:absolute; right:16px; top:16px`），
原因：流表至少 5 列，小卡放不下；停靠后也不会挡住被点的节点。≤720px 时变为底部抽屉。

结构：

```html
<aside id="nodeInspector" class="glass tilt">
  <header>
    <span class="insp-kind">交换机</span>
    <strong id="inspName">s1</strong>
    <button id="flowRefresh" title="刷新流表">↻</button>
    <button id="inspClose">×</button>
  </header>
  <dl class="insp-summary">
    <div><dt>DPID</dt><dd id="inspDpid">1</dd></div>
    <div><dt>端口 / 度</dt><dd id="inspPorts">5 / 4</dd></div>
    <div><dt>实时速率</dt><dd id="inspRate">—</dd></div>
  </dl>
  <table class="flow-table">
    <thead>
      <tr><th>Pri</th><th>Match</th><th>Actions</th><th>Pkt</th><th>Bytes</th></tr>
    </thead>
    <tbody id="flowRows"></tbody>
  </table>
  <footer><span id="flowMeta">6 条 · 12:04:31</span></footer>
</aside>
```

行为：

- 点击交换机 → `showNode(id)` 打开检查器并立即 `refreshFlows(id)`；
- `refreshFlows` 走统一数据层 `getFlows(dpid)`：
  - Demo：`FLOWS[dpid]` mock，刷新时给 packets/bytes 加一点增量，制造「实时」感；
  - 真实页面：`GET /api/flows/{dpid}`（Flask 聚合 `ofctl_rest /stats/flow/{dpid}`）。
- 刷新按钮保留表格滚动位置，只替换 `tbody`；按钮加 300ms 旋转反馈；
- 流表行按 `priority` 降序，`Match` 用 `in_port=1, eth_dst=...` 单行省略 + `title` 完整值；
- 数字列右对齐、等宽字体；`Bytes` 用 `1.2 MB` 自适应单位；
- Popover/检查器互斥：选中边时关闭节点检查器，反之亦然；`Esc` 全部关闭。

主机节点仍用同一检查器，但隐藏流表区，显示 MAC/IP/接入端口。

---

### 4.6 Ping 演示：真正的逐跳时序（重点）

#### 技术选型

| 方案 | 结论 | 原因 |
|---|---|---|
| CSS 动画 | 只用于**包标记的呼吸/脉冲** | CSS 无法驱动 vis 画布里的单条边显隐；canvas 内容不受 DOM 动画控制 |
| 一串 `setTimeout` | 不用 | 日志与画面两个定时器队列，容易错位；无法暂停/重置；标签页节流后顺序会漂 |
| `setInterval` 逐跳 update | 不用 | 与 dash 的 rAF 抢节奏，且停不下来时容易残留定时器 |
| **rAF 单时钟时间线**（采用） | 用 | 一个时钟同时驱动「边显隐 / 包标记插值 / 日志输出」，天然支持暂停、重播、切模式即取消；离散更新只在跳边界发生 |

核心原则：**画面和日志由同一个事件触发**，不再各写一套时间表。

#### 时间线模型

```js
var HOP = 420;        // 每跳
var FLASH = 260;      // 到达闪烁
var HOLD = 500;       // 需求要求的 0.5s 停顿

function buildTimeline() {
  var ev = [], t = 0;

  // 去程：h1 → s1 → s2 → s3 → s6 → s9 → h4
  PATH.forEach(function (p, i) {
    ev.push({ at: t, kind: "hop", dir: "fwd", i: i,
              from: p[0], to: p[1], step: i + 1, total: PATH.length });
    t += HOP;
  });
  ev.push({ at: t, kind: "flash", node: "h4" });
  t += FLASH;
  t += HOLD;

  // 回程：沿原路反向
  for (var i = PATH.length - 1; i >= 0; i--) {
    ev.push({ at: t, kind: "hop", dir: "ret", i: i,
              from: PATH[i][1], to: PATH[i][0], step: PATH.length - i,
              total: PATH.length });
    t += HOP;
  }
  ev.push({ at: t, kind: "done" });
  return { events: ev, total: t + 600 };
}
```

#### 播放器

```js
var P = { raf: null, t0: 0, elapsed: 0, paused: false, idx: 0, tl: null };

function startPing() {
  stopPing();                       // 取消旧 rAF、清日志、收弧
  enterPingVisuals();              // 冻结流量、压暗非路径
  P.tl = buildTimeline();
  P.t0 = performance.now();
  P.idx = 0; P.paused = false;
  P.raf = requestAnimationFrame(tick);
}

function tick(now) {
  if (!P.paused) P.elapsed = now - P.t0;

  while (P.idx < P.tl.events.length && P.tl.events[P.idx].at <= P.elapsed) {
    fire(P.tl.events[P.idx++]);
  }
  updateDot();                     // 只改一次 transform
  if (P.elapsed < P.tl.total && !P.paused) P.raf = requestAnimationFrame(tick);
  else if (!P.paused) P.raf = null;
}
```

#### 每个 hop 事件做什么

```js
function fire(ev) {
  if (ev.kind === "hop") {
    // 1) 点亮这一跳的叠加边（去程青 / 回程绿）
    revealEdge(ev.dir, ev.i);
    // 2) 日志与画面同帧发生
    logHop(ev);
    // 3) 包标记从 from 移向 to
    P.dot = { from: ev.from, to: ev.to, dir: ev.dir, start: ev.at, dur: HOP };
    // 4) 到达节点脉冲（终点更亮）
    pulseNode(ev.to, ev.dir === "fwd" && ev.i === PATH.length - 1 ? "dest" : "via");
  } else if (ev.kind === "flash") {
    flashNode(ev.node);             // 目标主机闪一下
    addTerm("DEL", "ok", "h4 收到 ICMP Echo Request · 即将回送 Reply");
  } else if (ev.kind === "done") {
    addTerm("OK", "ok", "往返完成 · 去程 6 跳 / 回程 6 跳");
    P.phase = "done";
  }
}
```

关键点：`revealEdge` 只 `hidden:false` **当前这一条**，上一跳保留，下一跳仍隐藏。
所以任意时刻画面上最多只多出一跳，方向、顺序都肉眼可辨。

#### 包标记（DOM，不动 canvas）

```html
<i class="ping-dot" id="pingDot" aria-hidden="true"></i>
```

```js
function updateDot() {
  var d = P.dot;
  if (!d) { dot.hidden = true; return; }
  var t = clamp((P.elapsed - d.start) / d.dur, 0, 1);
  var pos = network.getPositions([d.from, d.to]);
  var a = network.canvasToDOM(pos[d.from]);
  var b = network.canvasToDOM(pos[d.to]);
  var x = a.x + (b.x - a.x) * easeInOut(t);
  var y = a.y + (b.y - a.y) * easeInOut(t);
  dot.hidden = false;
  dot.className = "ping-dot " + d.dir;
  dot.style.transform = "translate3d(" + x + "px," + y + "px,0)";
}
```

- 每帧只改一个 DOM 元素的 transform，不触发 vis 重绘；
- 画布缩放/拖动时 `canvasToDOM` 每帧重算，包标记自动跟随；
- `prefers-reduced-motion`：包标记不插值，直接在跳边界瞬移；边仍逐跳显示。

#### 时序表（实际观感）

| 时间 | 画面 | 终端 |
|---|---|---|
| 0ms | 去程第 1 跳边出现，包标记 h1→s1 | `[1/6] h1 → s1 · ICMP Echo Request` |
| 420ms | 第 2 跳出现 | `[2/6] s1 → s2 · 查表命中 eth2` |
| … | … | … |
| 2520ms | 第 6 跳到达 h4，h4 脉冲 | `h4 收到 Request` |
| 2780ms | 目标闪烁结束 | — |
| 3280ms | 回程第 1 跳出现（绿色、反向箭头） | `[1/6] h4 → s9 · Echo Reply` |
| 5800ms | 回程第 6 跳回到 h1 | `往返完成 · 12 跳` |
| 6400ms | 保持终态 | `等待重播` |

去程与回程**不可能同时出现**：回程边在 `ret` 阶段才 `hidden:false`，且去程边在
进入回程时不隐藏（保留完整路径），但颜色/箭头方向不同，仍可区分；如果希望更干净，
可在回程开始时把去程边降为 0.35 透明度。

#### 互斥与恢复

```js
function enterPing() {
  S.mode = "ping";
  S.trafficFrozen = true;
  stopTraffic();                    // 彻底停掉 2s 轮询
  resetTrafficLook();               // 所有基础边回中性灰、宽 1、无标签
  paintFrozenBadge(true);           // 侧栏「已冻结」，数字降透明
  hideAllInspectors();
  startPing();
}

function exitPing() {
  stopPing();                       // 取消 rAF、移除包标记/脉冲
  hideAllOverlayEdges();            // 12 条叠加弧全部 hidden
  S.trafficFrozen = false;
  paintFrozenBadge(false);
  paintTraffic(S.rates);            // 恢复冻结前的数据
  startTraffic();
}
```

- 切换主题/深色：只重算颜色，不打断时间线；
- 点击节点：不打断播放（检查器浮层可同时看）；
- 切回流量模式：`stopPing()` 必须在同一帧里取消 rAF 并清 DOM 标记，避免残留；
- 重播：终端标题栏加「↻ 重播」，调用 `startPing()`；不再自动循环。

#### 为什么不用「逐帧改边进度」

理论上可以裁剪贝塞尔曲线做出「线在生长」的效果，但要接管 vis 的
`_bezierCurve` + `clip`，且每条边每帧重算，和现有 dash 动画叠加后风险高。
**逐跳显隐 + 包标记插值**已经能准确表达时序，且每跳只有一次 DataSet 更新。

---

### 4.7 实时流量颜色映射

固定色带（与主题解耦，保证语义稳定）：

```js
var RATE_STOPS = [
  { r: 0,    color: "#8A9099" },  // 空闲灰
  { r: 0.5,  color: "#A9DDE8" },  // 淡青
  { r: 2,    color: "#6FC4DE" },  // 青
  { r: 8,    color: "#4E9FD1" },  // 蓝
  { r: 25,   color: "#E0A15C" },  // 橙
  { r: 60,   color: "#C15C93" },  // 红紫
  { r: 120,  color: "#B04A7E" }
];
```

- 在对数域插值：`i = log(r)`，避免低速段全挤在第一个色阶；
- 线宽：`1 + min(4, log10(1 + r) * 1.8)`，即 1→5；
- `0` 严格映射为灰，且不计入「活跃链路」；
- 低流量仍保留淡青（不当作空闲），延续现有「低速段也有颜色」的经验；
- 高流量不叠加 `shadowBlur`，只用颜色 + 宽度；
- 侧栏图例改成一条横向渐变色带，标 `0 / 2 / 8 / 25 / 60+ Mbps`；
- **Ping 模式完全绕过此函数**，基础边固定中性色，颜色只由路径青/绿决定。

截图验收时看三档：`0.3 / 6 / 50 Mbps` 应分别呈现淡青、蓝、橙紫，且宽度递增。

---

### 4.8 边（Edge）信息弹窗

**点击命中**：细边不好点，除了 `params.edges`，再加一层 `getEdgeAt` 兜底：

```js
network.on("click", function (p) {
  if (p.nodes.length) return showNode(p.nodes[0]);
  if (p.edges.length) return showEdge(p.edges[0], p.pointer.DOM);
  var id = network.getEdgeAt(p.pointer.DOM);   // 容差命中
  if (id) showEdge(id, p.pointer.DOM);
  else hideAll();
});
```

**内容**：

```text
s1-eth2  ⇄  s2-eth1          [MST] [正常]
带宽        100 Mbps
延迟        2.0 ms
丢包率      0.001 %
复合权重    0.182          ← α(1-B)+βD+γL，与 P3 一致
实时        3.4 Mbps ↓ / 2.9 Mbps ↑
```

- 端点与端口：Demo 用 `LINK_METRICS[id].portA/portB`；真实页面由 `/api/topology` 提供；
- 复合权重：复用 P3 公式，全局 max 归一化，`α=0.45 / β=0.15 / γ=0.40`；
- MST：Demo 内用 20 行 Kruskal 对交换机图算一次，结果写入 `link.mst`；
  真实页面直接读 `/api/topology.mst_edges`；
- 故障：`link.failed` 时整卡加红色左边框 + `[故障]` 徽标，图上该边红色描边；
- 位置：以 `pointer.DOM` 为锚点，右/下越界时翻到左侧/上方，边距 14px；
- 关闭：空白点击、`Esc`、关闭按钮；与节点检查器互斥；
- 悬停：见 4.3；另外把该边两端节点轻微提亮，帮助定位。

**数据层**（为后续接后端预留同一形状）：

```js
function getLinkInfo(id) {
  // demo: LINK_METRICS[id]
  // 真实: fetch("/api/topology").then(normalize)
  return {
    a: "s1", b: "s2", portA: "s1-eth2", portB: "s2-eth1",
    bw: 100, delay: 2.0, loss: 0.001, weight: 0.182,
    mst: true, failed: false,
    rx: 3.4, tx: 2.9
  };
}
```

---

## 5. 与后端对接的落点（本次不做，结构先留好）

| 数据 | Demo 来源 | 未来来源 |
|---|---|---|
| 拓扑 / 权重 | `LINK_METRICS` 常量 | `GET /api/topology` |
| 流表 | `FLOWS[dpid]` mock | `GET /api/flows/{dpid}`（Flask 聚合 ofctl_rest） |
| MST 成员 | 前端 Kruskal 预计算 | `/api/topology.mst_edges` 或 `/api/mst/compute` |
| 流量 | `tickTraffic()` 随机游走 | `GET /api/traffic`（2s） |
| Ping 时序 | 固定 `PATH` | `POST /api/ping` 返回路径后按同一时间线播放 |

所有 mock 都收在 `03-data` 分区，替换时不动渲染与交互层。

---

## 6. 性能预算

| 场景 | 上限 | 手段 |
|---|---|---|
| 空闲 | 0 次重绘 | 签名缓存；无 rAF 循环 |
| 流量轮询 | 每 2s ≤1 次批量 update | 一次 `edges.update([...])` |
| 鼠标移动 | 每帧只改 1 个 DOM transform | 光晕独立层，不碰 canvas |
| 悬停边/节点 | 每帧 ≤1 次 recompute | rAF 合并 + 只在 id 变化时提交 |
| Ping 播放 | 30fps 画布 + 1 个 DOM 包标记 | 虚线只接管已点亮边；节点光晕用 CSS |
| 流表打开 | 仅手动刷新或 ≤2s/次 | 表格增量替换，不重建弹窗 |

禁止项：动画边/节点上使用大范围 `shadowBlur`；每帧调用 `DataSet.update`；
在 `ctxRenderer` 里做模糊或读 DOM。

---

## 7. 验证清单（实现后跑无头 Firefox）

1. 鼠标移动后 `.pointer-glow` 的 transform 跟随，blob wrap 的 `--px/--py` 变化；
2. 悬停检查器时 transform 含 `rotateX/rotateY`，移出后清空；
3. 悬停边：`stage.style.cursor === "pointer"`，边宽 +2；
4. 所有基础边 `network.body.edges[id].options.smooth.type === "continuous"`；
5. 悬停节点：非邻居 `body.nodes[id].options.opacity ≈ 0.18`；
6. 点交换机：检查器出现，`#flowRows tr` ≥ 3，列头为 Pri/Match/Actions/Pkt/Bytes；
   点刷新后 Bytes 增大且表格滚动位置不变；
7. Ping：`t=0.2s` 时只有 1 条去程边可见；`t=1.5s` 时 3–4 条；回程开始前
   去程已全部点亮、回程 0 条；回程开始后出现绿色箭头；日志条数与点亮跳数一致；
8. Ping 期间 `#thrValue` 不再变化，切回流量后恢复轮询；
9. 流量三档速率对应颜色不同，宽度在 1–5 之间；
10. 点边弹窗字段齐全，MST 徽标与预计算一致；点空白关闭；
11. 移动端 ≤720px：检查器变底部抽屉，弹窗不越界；
12. `prefers-reduced-motion`：无光晕、无倾斜、包标记瞬移、虚线不滚动。

---

## 8. 需要你确认的点

1. **Ping 自动播放**：进入 Ping 模式后自动播一次，还是必须点「开始演示」？
   我建议**自动播一次 + 终端提供「↻ 重播」**，不循环。
2. **3D 倾斜范围**：只给浮动卡片（检查器 / 边弹窗 / 终端），还是连侧栏也倾斜？
   我建议只给浮动卡片，侧栏保持稳定。
3. **曲率强度**：需求写 `roundness: 0.5`，在 3×3 网格上可能偏弯；
   我建议默认 0.42，肉眼更干净。若你坚持 0.5 也可以。
4. **流表数据**：Demo 用 mock 表（含递增计数）即可，还是你现在就想接真实
   `ofctl_rest`？（接真实需要同时起 Ryu，Demo 就不再是纯静态。）

确认后我再改 `ui-demo.html`，并按第 7 节逐项验证。
