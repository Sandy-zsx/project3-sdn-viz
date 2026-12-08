# Project 3 REST API 与流表检查

> 控制器：Ryu 4.34，REST `http://127.0.0.1:8080`；流量引擎控制端
> `127.0.0.1:8090`（只监听回环）。
> 本文覆盖 M3–M10 已实现的接口。所有返回都是真实控制器/真实 iperf/
> 真实端口统计，不做 Mock 兜底。

统一错误体：

```json
{"ok": false, "error": "错误码", "message": "人能看懂的原因"}
```

| 状态码 | 含义 |
|---|---|
| 200 | 成功 |
| 400 | 参数缺失/类型错误/非法策略/非法 flow_id |
| 404 | 主机或 flow_id 不存在，或没有可行路径 |
| 409 | flow_id 或 udp_dst 已被活跃流占用；重复启动引擎 |
| 503 | 拓扑未就绪、主机端口未学习、交换机未接入、引擎离线 |

---

## 1. 拓扑与状态

### `GET /api/health`

```bash
curl -s http://127.0.0.1:8080/api/health | python3 -m json.tool
```

返回控制器、拓扑就绪状态、泛洪安全闸、交换机/链路/主机计数、当前策略和
引擎代理信息。`engine.status` 固定为 `proxied`（健康检查不主动阻塞查询引擎），
实时引擎状态看 `GET /api/traffic/status`，离线时为 503。

### `GET /api/topology`

统一模型，供前端使用。`links[]` 同时包含 `type=switch` 与 `type=host`，
每条链带 `capacity_mbps/utilization/weight`；`meta` 带
`strategy/active_flows/max_utilization/avg_utilization`。

### `GET /topology`

Project 2 / sdn-viz 兼容形状：`switches/links/hosts/spanning_tree/summary`。

---

## 2. 策略

### `GET /api/algo/status`

```bash
curl -s http://127.0.0.1:8080/api/algo/status | python3 -m json.tool
```

```json
{
  "ok": true,
  "strategy": "spf",
  "available_strategies": ["spf", "mst", "custom"],
  "active_flows": 0,
  "default_flows_installed": 64,
  "metrics": {"spf": {"count": 0, "avg_ms": 0.0, "...": "..."}}
}
```

### `POST /api/algo/switch`

```bash
curl -s -X POST http://127.0.0.1:8080/api/algo/switch \
  -H 'Content-Type: application/json' \
  -d '{"strategy":"custom"}'
```

```json
{
  "ok": true,
  "previous": "spf",
  "strategy": "custom",
  "existing_flows_unchanged": true,
  "message": "只影响之后的新流；已建流保持原路径",
  "active_flows": 1
}
```

只改默认策略，不重路由、不删除已建流。非法策略返回 400。

---

## 3. 路由与流表

### `POST /api/route`

请求：

```json
{
  "src": "h1",
  "dst": "h4",
  "rate_mbps": 5.0,
  "duration_s": 10.0,
  "flow_id": "f00001",
  "strategy": "custom",
  "udp_dst": 5500
}
```

- `rate_mbps` 可省略，默认 0；`duration_s` 可省略，默认
  `config.MEAN_DURATION_S`；`flow_id` 可省略，控制器生成 `fNNNNN`。
- `strategy` 可省略，使用当前默认策略；只影响本次请求。
- `udp_dst` 可省略；流量引擎会传入自己的端口池候选值，控制器采纳并写入
  OpenFlow match。越界返回 400 `invalid_udp_port`，被活跃流占用返回
  409 `udp_port_in_use`。iperf 必须使用响应里的同一个 `udp_dst`。
- 成功后返回路径、交换机路径、跳数、代价、决策耗时、cookie、唯一
  `udp_dst`、已下发规则数：

```json
{
  "ok": true,
  "strategy": "custom",
  "src": "h1",
  "dst": "h4",
  "path": ["h1", "s1", "s5", "s9", "s13", "s14", "s15", "s16", "h4"],
  "switch_path": ["s1", "s5", "s9", "s13", "s14", "s15", "s16"],
  "hops": 6,
  "link_hops": 8,
  "cost": 6.8,
  "compute_ms": 0.21,
  "overcommit": false,
  "max_utilization": 0.5,
  "demand_mbps": 5.0,
  "flow_id": "f00001",
  "flow_seq": 1,
  "cookie": "0x3b000001",
  "udp_dst": 5001,
  "rate_mbps": 5.0,
  "duration_s": 10.0,
  "flows_installed": 7
}
```

以上字段是契约示例，具体路径随策略和负载变化；验收以现场返回为准。

失败：

| 场景 | 状态码 | `error` |
|---|---|---|
| JSON 非法 | 400 | `invalid_json` |
| 缺 src/dst | 400 | `missing_field` |
| rate/duration/flow_id 非法 | 400 | `invalid_parameter` / `invalid_flow_id` |
| 未知主机 | 404 | `host_not_found` |
| 策略找不到路径 | 404 | `no_path` |
| flow_id 重复 | 409 | `flow_exists` |
| 拓扑未静默/有 half-link | 503 | `topology_not_ready` |
| 主机端口未学习 | 503 | `host_location_unknown` |
| 路径上交换机未接入 | 503 | `datapath_unavailable` |

### `DELETE /api/route/{flow_id}`

```bash
curl -s -X DELETE http://127.0.0.1:8080/api/route/f00001
```

```json
{
  "ok": true,
  "flow_id": "f00001",
  "removed": 7,
  "released_mbps": 5.0,
  "cookie": "0x3b000001",
  "active_flows": 0
}
```

`removed` 是发送了删除 FlowMod 的交换机数（每台一条数据流），不是
OpenFlow 异步回包计数。删除只按该流的精确 cookie，`cookie_mask=0xFFFFFFFF`；
不会碰默认流、LLDP、table-miss。重复删除同一个 flow_id 在 REST 层返回 404，
但底层按 cookie 删除本身是幂等的。

---

## 4. 流量引擎（M4）

Ryu 把请求通过 `eventlet.tpool` 代理到 `127.0.0.1:8090`，避免阻塞
LLDP/packet-in；引擎离线或 2s 超时返回 503
`traffic_engine_unavailable`。

### `POST /api/traffic/start`

```bash
curl -s -X POST http://127.0.0.1:8080/api/traffic/start \
  -H 'Content-Type: application/json' \
  -d '{"profile":"small","seed":20261114}'
```

可覆盖的参数：`mean_interarrival_s`、`mean_duration_s`、
`flow_rate_mbps:[min,max]`、`max_concurrent_flows`、`startup_grace_s`、
`trace`（文件路径或对象）、`scenario`（M9 预留）。返回实际生效配置：

```json
{
  "ok": true,
  "started": true,
  "config": {
    "profile": "small", "seed": 20261114,
    "mean_interarrival_s": 2.0, "mean_duration_s": 10.0,
    "flow_rate_mbps": [1, 10], "max_concurrent_flows": 30,
    "startup_grace_s": 0.2, "iperf_bin": "/usr/bin/iperf",
    "trace": null, "scenario": null
  },
  "trace_flows": 0
}
```

重复 start 返回 409 `engine_already_running`；参数非法返回 400。

### `POST /api/traffic/stop`

停止到达线程、kill 全部 iperf、逐条 `DELETE /api/route/<flow_id>` 释放
预留带宽；返回 `{ok, stopped_flows, killed, was_running}`。重复 stop 幂等。

### `GET /api/traffic/status`

返回 `running / stopping / active_flows / skipped / started_at / config /
errors / flows[] / totals / ports_in_use`；`flows[]` 含每条真实流的 `flow_id`、
`src/dst`、`udp_dst`、速率、剩余时长和路径。没有 Mock 数据。

生命周期（每条流）：

```text
Poisson 到达 -> POST /api/route（控制器选路+下发 priority-200 流表）
-> 目的端 iperf -s -u -p <udp_dst> -> 0.2s -> 源端 iperf -c ... -t <ceil(duration)>
-> 到期/进程退出 -> terminate/wait/kill -> DELETE /api/route/<flow_id>
```

iperf 的日志写到 `results/logs/flow_<id>_{server,client}.log`，
不使用 `PIPE`，避免子进程写满管道阻塞。

### 现场验收脚本（M4）

```bash
# 20 条并发流 -> stop -> 检查进程/流表（M4-06/M4-07）
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m4_live.py --mode burst

# 5 分钟稳定性（M4-08）
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m4_live.py --mode soak --duration 300
```

脚本只在 `topo/run_project3.py` 已启动、引擎在线时可用；检查结束后会
确认 `active_flows=0`、没有 priority-200 残留、LLDP/table-miss 仍在、
`pgrep iperf` 为空且无僵尸。

---

## 5. 利用率与指标（M5）

控制器每 `STATS_INTERVAL_S=2s` 向每台交换机发异步
`OFPPortStatsRequest`，回复在 `EventOFPPortStatsReply` 中处理；不使用
`get_all_*`。第一次看到端口只建基线（速率 0），之后：

```text
rate_bps = max(0, Δbytes * 8) / Δt
ewma = 0.5 * new + 0.5 * old
```

交换机间链路取两端端口速率；主机接入链路也统计（`switch→host` 用 tx，
`host→switch` 用 rx），所以 h4 单出口瓶颈会进入 max/avg。

### `GET /api/metrics/current`

```bash
curl -s http://127.0.0.1:8080/api/metrics/current | python3 -m json.tool
```

```json
{
  "ok": true, "ts": 1763000000.0, "time": "2026-11-18T10:00:00",
  "max_utilization": 42.5, "avg_utilization": 7.8,
  "max_util": 42.5, "avg_util": 7.8,
  "strategy": "spf", "active_flows": 1,
  "link_count": 28, "history_points": 120,
  "reserved_mbps_total": 40.0, "reserved_links": 8
}
```

（示例为一条 h1→h4 5Mbps 的 8 条物理链路：2 条主机接入 + 6 条交换机链路。）

`reserved_mbps_total` 是当前所有链路双向 reserved 之和；stop 后应为 0。`reserved_links`
是有预留的物理链路数，用于 M6-05 的现场断言。

### `GET /api/metrics/history?limit=N`

```bash
curl -s 'http://127.0.0.1:8080/api/metrics/history?limit=10'
```

返回最近 N 个点（默认 60，`0` 返回空列表，超过 `HISTORY_MAXLEN` 安全截断）：

```json
{
  "ok": true, "interval_s": 2.0, "count": 10,
  "samples": [{
    "ts": 1763000000.0, "time": "2026-11-18T10:00:00",
    "max_util": 42.5, "avg_util": 7.8,
    "max_utilization": 42.5, "avg_utilization": 7.8,
    "strategy": "spf", "active_flows": 1
  }],
  "max_utilization": 42.5, "avg_utilization": 7.8
}
```

`/api/topology` 与 `/topology` 的每条链路（含 `type=host`）都带
`capacity_mbps / utilization / rx_bps / tx_bps`；`meta` 带
`max_utilization / avg_utilization`。利用率允许 >100（超卖），不截断。

### 现场验收脚本（M5）

```bash
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m5_stats.py
```

用 trace 模式只发一条 h1→h4 8Mbps/10s 真实流，采样 25s，断言
max_util 先升后降、停流后回落、28 条链路字段齐全、history 的
`limit=0/99999` 安全。

### 场景回放数据（M10）

```bash
curl -s http://127.0.0.1:8080/api/experiments/scenarios
curl -s http://127.0.0.1:8080/api/experiments/scenarios/heavy_4x4
```

- 数据由 `benchmarks/experiment_compare.py --capture-links` 生成到
  `results/scenarios/<id>.json` 和 `index.json`；
- 每个场景含静态 `nodes/links`、`trace_hash`、`summary` 和
  `strategies.<name>.samples[]`；每个 sample 带
  `t/max_util/avg_util/active_flows/links{id:utilization}`；
- `summary` 含 `peak_max_util`、`mean_active_link_peak_util`、
  `active_links`：先对每条链路取整场峰值，峰值严格 >0.05% 计为活跃，
  再对活跃链路峰值求平均；无活跃链路时均值 0、分母 0；
- 场景不存在 404 `scenario_not_found`；尚未采集 503
  `scenario_data_unavailable`；只读真实文件，不做 Mock。
- 已采集重载/轻载；哑铃场景待切换 4 交换机拓扑后采集。

---

## 6. 流表分层

| 规则 | priority | cookie | match | 动作 |
|---|---:|---|---|---|
| 数据流 | 200 | `0x3B000000 \| seq` | IPv4 + UDP + src/dst IP + 唯一 `udp_dst` + `in_port` | OUTPUT 下一跳 |
| 默认目的流 | 100 | `0x3B100000 \| crc32(dst_ip)` | IPv4 + `ipv4_dst` | OUTPUT 通往目的主机的 SPF 下一跳 |
| table-miss | 0 | 0 | 空 | 送控制器 |
| LLDP | 0xFFFF | 0 | LLDP | 泛洪/发现，控制器不碰 |

默认目的流承载 iperf2 的 TCP 控制连接和 ping；数据 UDP 流优先级更高，
不会互相覆盖。默认流在每个目的主机、每台交换机各一条：4 × 16 = 64 条。

---

## 7. 现场检查流表

### Ryu ofctl_rest

```bash
curl -s http://127.0.0.1:8080/stats/flow/1 | python3 -m json.tool
```

检查：

- 有 `priority: 200`、`cookie: 0x3b0000xx` 的数据流；
- match 含 `dl_type/nw_src/nw_dst/nw_proto/tp_dst/in_port`（ofctl_rest 用
  OpenFlow 字段名；控制器 API 的 `ipv4_src/ipv4_dst/ip_proto/udp_dst` 是同一组字段）；
- 有 `priority: 100`、`cookie: 0x3b1000xx` 的默认目的流；
- 没有把 LLDP（cookie 0、priority 65535）或 table-miss 删掉。

### OVS 命令行（root）

```bash
sudo ovs-ofctl -O OpenFlow13 dump-flows s1
```

应能看到同样的 `priority=200,cookie=0x3b000001` 与
`priority=100,cookie=0x3b10xxxx`。只查看，不要手工 `del-flows` 清空，
否则会连 LLDP/table-miss 一起删掉。

### 一键 HTTP 验收

```bash
/opt/ryu-venv/bin/python scripts/verify_m3_api.py
```

脚本依次检查：拓扑就绪、默认流 64 条、策略切换、h1→h4 路由、
每交换机一条规则、`/stats/flow/1` 中的 cookie/priority/udp_dst、DELETE
清理、未知主机 404、非法策略 400。

---

## 8. 现场记录

> 规则：没有实际命令输出就写“未验证”，不写“应该可以”。

| 日期 | 环境 | 命令 | 结果 |
|---|---|---|---|
| 2026-11-15 | 离线单元测试 / FakeDatapath | `./run_tests.sh` | 107 项通过；M3 相关见 `results/logs/M3/` |
| 2026-11-16 | Ryu 4.34 + Mininet 2.3.0 + OVS 2.17.12 | `scripts/verify_m3_api.py` | 18 项检查：17 PASS；唯一 FAIL 是脚本查 `udp_dst`、ofctl_rest 返回别名 `tp_dst`，值 5002 一致，已修正脚本 |
| 2026-11-16 | 同上 | `curl /stats/flow/1`、`sudo ovs-ofctl -O OpenFlow13 dump-flows s1` | 见 `results/logs/M3/live_20261116.txt`：数据流 `priority=200,cookie=0x3b0000xx`，默认流 `priority=100,cookie=0x3b10xxxx`，LLDP `priority=65535`、table-miss `priority=0` 均在 |
| 2026-11-17 | 离线单元测试 / 假 Host + 真实 HTTP 控制端 | `./run_tests.sh` | 130 项通过；M4 新增 23 项 |
| 2026-11-18 | Ryu 4.34 + Mininet 2.3.0 + OVS 2.17.12 + iperf 2.1.5 | `scripts/verify_m4_live.py --mode burst` | 全部 PASS：20 流并发、stop 后 16 台交换机无残留、64 默认流/LLDP/table-miss 保留、无 iperf/僵尸；见 `results/logs/M4/live_20261118_burst.txt`。soak 尚未运行 |
| 2026-11-18 | 离线单元测试 / 假端口统计回复 | `./run_tests.sh` | 151 项通过；M5 新增 21 项 |
| 2026-11-18 | Ryu 4.34 + Mininet 2.3.0 + iperf 2.1.5 | `scripts/verify_m5_stats.py` | 全部 PASS：单流峰值 82.5%，结束 15s 后 0.9%；28 链路字段/history/limit/stop 清理通过；见 `results/logs/M5/live_20261118.txt` |
| 2026-11-18 | 同上 | `scripts/verify_m4_live.py --mode soak --duration 300` | 300s 未中断，峰值 9 条活跃流，errors 为空，RSS≈22852 KB；stop 后 16 台无残留、默认流/LLDP/table-miss 保留、无 iperf/僵尸；见 `results/logs/M4/live_20261118_soak.txt` |
| 2026-11-18 | 同上 | `scripts/verify_m6_e2e.py` | 33 项全部 PASS：16/24/4、pingall 0%、h1→h4 4/4、单流峰值 51.4%/回落 2.5%、SPF→MST→CUSTOM 旧流不变、reserved=0、无残留；见 `results/logs/M6/live_20261118.txt` 与 `results/verify_live_m6.json` |

现场关键结论：

- 拓扑 16 交换机 / 24 链路 / 4 主机就绪，默认目的流 64 条已安装。
- `POST /api/route` h1→h4 返回路径，每台交换机一条数据流；`active_flows=1`。
- `/stats/flow/1` 能看到 priority-200 数据流与 priority-100 默认流；数据流的
  `udp_dst` 在 ofctl_rest 中显示为 OpenFlow 字段名 `tp_dst`，两者是同一字段。
- `DELETE /api/route/<flow_id>` 后数据流消失、`active_flows=0`；
  `ovs-ofctl` 中 LLDP 与 table-miss 未被误删。
- 未知主机返回 404；非法策略返回 400。
