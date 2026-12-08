# sdn-viz 提示词（第一版）：M10 场景回放动画

> 交付对象：负责修改 `/home/lab/sdn-viz` 的 agent。
> 目标：在现有 sdn-viz 中增加“场景回放”能力，用 P3 的真实实验数据
> 分别演示重载 4×4、轻载 4×4、哑铃双核心三种场景下 SPF/MST/CUSTOM 的
> 链路级差异。**不要修改 `/home/lab/project2` 或 `/home/lab/project3`。**

## 1. 先读这些文件

- `/home/lab/sdn-viz/TEMP_PLAN.md` 的 T10–T14；
- `/home/lab/sdn-viz/app.py`（Flask 路由，当前未显式处理的 `/api/*`
  会代理到 Mininet agent 9000）；
- `/home/lab/sdn-viz/backend/ryu_client.py`；
- `/home/lab/sdn-viz/static/index.html`、`static/js/app.js`；
- `/home/lab/project3/docs/FRONTEND_SCENARIO_REMINDER.md`（数据故事）。

## 2. P3 数据接口

P3 Ryu 监听 `127.0.0.1:8080`，场景数据只读：

```text
GET /api/experiments/scenarios
GET /api/experiments/scenarios/<id>
```

列表：

```json
{
  "ok": true,
  "scenarios": [{
    "id": "heavy_4x4",
    "name": "重载 4×4",
    "topology": "grid",
    "profile": "small",
    "trace_hash": "9797e160...",
    "duration_s": 64.08,
    "strategies": ["custom", "mst", "spf"],
    "summary": {"spf": {"peak_max_util": 100.3}, "mst": {}, "custom": {}}
  }]
}
```

详情：

```json
{
  "ok": true,
  "id": "dumbbell_8",
  "name": "哑铃双核心（8 交换机）",
  "topology": "dumbbell",
  "trace_hash": "322c166d...",
  "duration_s": 20.0,
  "nodes": [{"id": "s1", "name": "s1", "type": "switch"},
            {"id": "h1", "name": "h1", "type": "host"}],
  "links": [{"id": "s1-s2", "src": "s1", "dst": "s2",
             "type": "switch", "capacity_mbps": 10}],
  "strategies": {
    "spf": {
      "summary": {"peak_max_util": 99.97, "mean_max_util": 70.31,
                  "mean_hops": 1.0, "compute_p95_ms": 1.147},
      "samples": [{
        "t": 0.0, "max_util": 20.0, "avg_util": 5.0,
        "active_flows": 1,
        "links": {"s1-s3": 20.0, "s1-s2": 0.0, "s2-s4": 0.0}
      }]
    }
  }
}
```

数据状态：

- `heavy_4x4`、`light_4x4`、`dumbbell_8` 均已生成并可通过 API 读取；
  当前哑铃是 **8 交换机**（12 节点/12 链路），每策略 30 个逐秒采样；
  旧 `dumbbell` 是 4 交换机历史基线，不再作为当前展示数据。
- 前端不得生成假数据；接口 404/503 时显示明确错误。

## 3. 后端改动

1. `backend/ryu_client.py` 增加：
   - `get_experiment_scenarios()` → `GET /api/experiments/scenarios`
   - `get_experiment_scenario(scenario_id)` →
     `GET /api/experiments/scenarios/<id>`
2. `app.py` 增加明确路由（**不要**让它们落到 agent 9000）：
   - `GET /api/experiments/scenarios`
   - `GET /api/experiments/scenarios/<scenario_id>`
   - 以及 P3 的 `/api/traffic/*`、`/api/metrics/*`、`/api/algo/*`
     代理到 `config.RYU_BASE`（8080）。
3. 保持现有错误体 `{ok:false,error,message}` 与 HTTP 状态码；P3 离线
   显示 502/503，不返回 Mock 数据。

## 4. 前端页面

在现有界面增加**独立“实验回放”标签页**（不要嵌进实时拓扑页），
不要破坏实时拓扑/编辑器现有功能；实时拓扑和场景回放的数据源必须分开。

### 4.1 控件（用户已确认）

- 场景选择：重载 4×4 / 轻载 4×4 / 哑铃双核心；
  **默认打开哑铃双核心**；
- 栏数切换：1 栏 / 2 栏（不做三栏）；
  - 2 栏默认 SPF + CUSTOM；
  - 每栏有独立策略下拉/按钮（SPF/MST/CUSTOM），可随时切换；
- 时间轴：两栏**共享**播放/暂停/拖动，倍速 1x/2x/4x；
  - 加载场景后**手动点播放**，不自动开始；
  - 播放到末尾停在最后时刻，显示“重播”按钮，不自动循环；
  - 默认速度：哑铃 2x；重载/轻载 4x；
- **每栏拓扑下方显示该策略本次实验的数据卡**：
  峰值 max、均值 max、均值 avg、平均跳数、决策 p95、
  overcommit、丢包/吞吐；
  - 卡片主体是整场实验的**最终汇总**（固定）；
  - 另用一行小字显示当前帧 `t`、`max_util`、`avg_util`；
- iperf 吞吐/丢包不是全流覆盖时，必须显示“N/M 条流有报告”，
  不能把部分流统计写成全网总量；
- 主机、主机接入链路都参与拓扑渲染和变色，不能只画交换机间链路。

### 4.2 拓扑动画

- 节点/链路来自场景详情的 `nodes/links`，不要用实时 `/api/topology`；
- 交换机节点、主机节点、交换机链路、主机接入链路都按链路 id
  取 `samples[t].links[link_id]` 着色；
- 链路利用率数值**悬停显示**（链路 id、utilization、capacity），
  不常驻在链路上，避免 28 条链路时拥挤；
- 颜色：
  - 0–40%：绿（主题A：#7EB89E  主题B：#96B888）；
  - 40–80%：黄（主题A：#E2C698  主题B：#E8C88C）；
  - 80–100%：红（主题A：#CC8898  主题B：#D88C84）；
  - >100%：紫色/虚线 + “超卖”标记（主题A：#987EBC  主题B：#A490BC）；
- 同一时间点的 SPF/CUSTOM 两个拓扑使用同一布局，便于对比。

### 4.3 场景叙事

- 重载 4×4：两栏策略拓扑颜色几乎相同，峰值都≈100%；
  旁注“瓶颈在主机接入链路，C 无法突破最后一公里”；
- 轻载 4×4：峰值约 73%，三种策略差异很小；
- 哑铃（8 交换机）：SPF/MST 主路径 `s1-s2-s4-s6` 红色；CUSTOM 时
  主路径颜色下降，备路径 `s1-s3-s7-s8-s5-s6` 出现流量；峰值卡片显示
  SPF 99.97% / MST 99.97% / CUSTOM 64.61%，标注 -35.35pp。

### 4.4 空态/错误

- 场景列表 503：显示“P3 场景数据未就绪”，给重试按钮；
- 场景不存在 404：显示 id 与错误；
- 播放期间切换场景要取消旧定时器，避免串数据；
- 页面隐藏时暂停播放，恢复时继续。

## 5. 验收

1. `curl -s http://127.0.0.1:8080/api/experiments/scenarios` 有
   heavy/light/dumbbell_8 三项；哑铃详情含 12 节点/12 链路/逐秒 samples；
2. sdn-viz 页面可以分别播放三种场景；
3. 重载场景：SPF/CUSTOM 拓扑颜色几乎相同，峰值≈100%；
4. 哑铃场景：能肉眼看到 CUSTOM 把流量分到备核心，峰值低于 SPF；
5. MST 曲线在三种场景都可切换；
6. 断网/停 P3 时有明确错误，无 Mock 曲线；
7. 提交截图：三场景各一张 + 哑铃播放中 CUSTOM 分流时刻一张；
8. 验证 1 栏/2 栏切换、每栏策略切换后，栏下数据卡随之更新；
9. 验证主机接入链路（尤其单出口 h4）也会随 utilization 变色；
10. 验证默认速度：哑铃 2x，重载/轻载 4x；两栏时间轴同步；
11. 吞吐/丢包卡显示“N/M 条流有报告”；
12. 指标卡主体是最终汇总，当前帧只有 t/max_util/avg_util 小字；
13. 加载后不自动播放，播放到末尾停住并可重播；
14. 链路利用率只在悬停时显示。

## 6. 运行

```bash
# P3
/home/lab/project3/scripts/start_controller.sh
/home/lab/project3/scripts/start_topology.sh --profile small

# sdn-viz
/home/lab/sdn-viz/.venv/bin/python /home/lab/sdn-viz/app.py
```

P3 场景数据生成命令见
`/home/lab/project3/results/logs/M10/README.md`。

> 第一版提示词；细节（动画布局、播放速度、MST 展示方式）待用户确认后再定稿。
