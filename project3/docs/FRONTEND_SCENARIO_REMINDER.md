# M10 前端场景回放动画：需求与提示词底稿

> 用途：M10 阶段交给 sdn-viz agent 的提示词底稿。P3 不直接修改
> `/home/lab/sdn-viz`；任何前端改动需用户单独同意并转交另一个 agent。
> 记录日期：2026-11-19。

## 为什么需要两种场景

同一套路由算法在不同负载/拓扑下的结论相反，前端不能只展示一条
“通用利用率曲线”：

| 场景 | 拓扑 | trace | SPF 峰值 | CUSTOM 峰值 | 结论 |
|---|---|---|---:|---:|---|
| 重载 | 4×4 网格 | `trace_20261114.json`，30 流，1–10Mbps | 100.29% | 100.87% | 端点接入链路先饱和，C 无法削峰 |
| 轻载 | 4×4 网格 | `trace_20261114_light.json`，12 流，1–4Mbps | 73.44%（MST 73.32%） | 73.41% | 仍受端点限制，C 只小幅降均值 |
| 哑铃（8 交换机） | s1..s8 双核心 | `trace_dumbbell_20261114.json`，5 流×2Mbps/20s | **99.97%**（MST 99.97%） | **64.61%** | C 把 5 条流分到两条不相交路径，**-35.35pp** |

哑铃（8 交换机）：左 h1/h2→s1，右 h3/h4→s6；主路径
s1-s2-s4-s6，备路径 s1-s3-s7-s8-s5-s6。实测均值 max 70.31%→41.38%，
平均跳数 3.0→3.8，决策 p95 0.206ms→3.648ms；MST 峰值 99.97%，
与 SPF 接近。

**MST 口径**：重载、轻载、哑铃三套场景均已补跑 MST。哑铃 MST
99.74%（与 SPF 接近）；轻载 MST 73.32%、SPF 73.44%、CUSTOM 73.41%。
前端可以直接展示三策略，不需要“未测”兜底；仍不得生成任何假数据。

## P3 需要提供的数据（M10-05）

现有 M7 CSV 只有全局 `max_util/avg_util`，逐链路动画需要新增采样：

- `benchmarks/experiment_compare.py --capture-links`：每秒同时请求
  `/api/topology`，记录每条链路 `id` 和 `utilization`；
- 输出 `results/scenarios/m7_<scenario>_<strategy>.json`：

```json
{
  "ok": true,
  "scenario": "dumbbell",
  "name": "哑铃双核心",
  "topology": "dumbbell",
  "profile": "small",
  "trace_hash": "322c166d...",
  "summary": {"peak_max_util": 64.61, "...": "..."},
  "nodes": [{"id": "s1", "name": "s1"}, {"id": "h1", "type": "host"}],
  "links": [{"id": "s1-s3", "src": "s1", "dst": "s3",
             "capacity_mbps": 10}],
  "samples": [
    {"t": 0.0, "max_util": 20.0, "avg_util": 5.0,
     "links": {"s1-s3": 20.0, "s1-s2": 0.0, "s2-s4": 0.0}}
  ]
}
```

- 新增只读 API：
  - `GET /api/experiments/scenarios`：列出场景、策略、trace hash、
    峰值、样本数、`mst_available`；
  - `GET /api/experiments/scenarios/<id>`：返回上面的完整数据。
- 无数据返回 404/503，统一 `{ok:false,error,message}`，不做 Mock。

## sdn-viz 交互要求（M10-06 提示词）

1. **场景选择器**：重载 4×4 / 轻载 4×4 / 哑铃双核心。默认哑铃，
   因为差异最明显。
2. **算法对比**：独立“实验回放”标签页；支持 1 栏/2 栏切换，
   每栏有独立策略下拉（SPF/MST/CUSTOM）；2 栏默认 SPF + CUSTOM。
   每栏拓扑下方显示该策略的峰值/均值/跳数/耗时/overcommit/丢包吞吐。
3. **逐链路回放**：两栏共享时间轴，加载后手动播放；默认哑铃 2x、
   重载/轻载 4x；末尾停住并可重播；链路按 `0–40% / 40–80% / 80–100%`
   三段配色，>100% 紫色/虚线标“超卖”；主机和接入链路也参与变色；
   利用率数值悬停显示。
4. **差异标注**：
   - 重载：两栏策略拓扑颜色几乎相同，峰值都接近 100%，
     明确提示“端点接入链路瓶颈”；
   - 哑铃：SPF/MST 主核心 `s1-s3` 红色，CUSTOM 时主核心颜色下降、
     备核心 `s1-s2-s4-s3` 出现流量；右侧峰值卡片显示
     SPF 99.97% / MST 99.97% / CUSTOM 64.61%，标注 -35.35pp。
5. **指标面板**：每栏拓扑下方固定显示整场峰值、均值 max、均值 avg、
   平均跳数、决策 p95、overcommit；另用小字显示当前帧 t/max_util/avg_util；
   iperf 吞吐/丢包显示“N/M 条流有报告”。
6. **离线/空态**：P3 或场景数据不可用时显示明确错误和重试，
   不生成假拓扑/假曲线。

## 验收

- 场景切换后动画能复现两种相反结论，而不是同一条曲线换标题；
- 哑铃动画中能看到 CUSTOM 把一条流分到备核心；
- 重载/轻载/哑铃三套场景的 SPF/MST/CUSTOM 曲线都能正确切换显示；
- 截图、API JSON、`docs/FRONTEND_INTEGRATION.md` 留档；
- 不修改 `/home/lab/project3`，sdn-viz 改动由用户同意的另一个 agent 执行。
