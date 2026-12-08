# Project 3 现场验收记录（M6）

> 环境（已确认）：Ryu 4.34，Mininet 2.3.0，Open vSwitch 2.17.12，
> iperf 2.1.5，Python 3.9.25，`/opt/ryu-venv/bin/python`。
> 当前状态：**2026-11-18 22:40 现场验收全部 PASS（33 项，0 失败）**。
> 逐字输出见 `results/logs/M6/live_20261118.txt`，机器可读报告见
> `results/verify_live_m6.json`。

## 0. 启动（顺序不能反）

```bash
# 清理 + 控制器（终端 1，非 root；脚本内部先 sudo mn -c）
/home/lab/project3/scripts/start_controller.sh

# 拓扑 + 流量引擎（终端 2；脚本会等 8080 可响应再启动 Mininet）
/home/lab/project3/scripts/start_topology.sh --profile small
```

日志由脚本写入：

- `results/logs/controller_<时间戳>.log`
- `results/logs/topology_<时间戳>.log`
- `results/logs/run_project3.log`（`run_project3.py` 自己写的固定文件日志；
  引擎路由/生命周期行以这里为准，避免依赖终端 tee 或误开多个进程）

> 2026-11-18 22:40 的验收进程启动早于固定日志补丁，`run_project3.log`
> 当时还没生成；验收脚本自动回退读取 `controller_*.log`，其中已有
> `[SPF]/[MST]/[CUSTOM]` 路由行。重启后固定日志会直接记录。

`start_topology.sh` **不会**执行 `mn -c`，避免把已启动的 Ryu 杀掉。
停止时在终端 2 按 Ctrl+C，`run_project3.py` 会先停引擎（kill iperf +
DELETE 流）再 `net.stop()`。

## 1. M6-01 启动脚本

```bash
ls -l scripts/start_controller.sh scripts/start_topology.sh
bash -n scripts/start_controller.sh
bash -n scripts/start_topology.sh
```

现场记录（2026-11-18）：

```text
$ ls -l scripts/start_controller.sh scripts/start_topology.sh
-rwxrwxr-x 1 lab lab ... scripts/start_controller.sh
-rwxrwxr-x 1 lab lab ... scripts/start_topology.sh
$ bash -n scripts/start_controller.sh && bash -n scripts/start_topology.sh
（无输出，语法通过）

实际启动日志：
results/logs/controller_20261118_211848.log
results/logs/topology_20261118_211859.log
```

## 2. M6-02 基线连通（现场待验证）

```bash
curl -s http://127.0.0.1:8080/api/health | python3 -m json.tool
curl -s http://127.0.0.1:8080/api/topology | python3 -m json.tool | head -80
```

`topology_*.log` 中应出现：

```text
pingall 完成：丢包 0.0%
h1->h4 ping 结果：
4 packets transmitted, 4 received, 0% packet loss
```

判定：拓扑 16 交换机 / 24 交换机链路 / 4 主机；4 台主机都有 MAC/IP/端口；
默认目的流 64 条；pingall 允许 ARP 首包丢失，h1→h4 必须 4/4。

现场实际输出（2026-11-18 22:40）：

```text
PASS 拓扑 16 交换机 / 24 链路 / 4 主机且 ready
PASS 拓扑快照 24 交换机链路 + 4 主机链路
PASS 4 台主机都有 MAC/IP/端口
PASS 默认目的流 64 条
PASS pingall 丢包 0.0%（允许 ARP 首包丢失）
PASS h1->h4 ping 4/4
```

## 3. M6-03 单流端到端（现场待验证）

```bash
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m6_e2e.py
```

脚本会先发一条 h1→h4 5Mbps/10s 的真实 iperf 流，检查：

- 引擎路径与 SPF 策略；
- 路径上每台交换机 1 条 priority-200 规则，`tp_dst == udp_dst`；
- 利用率上升到峰值后，流结束 10–15s 回落；
- 16 台交换机无数据流残留；
- `topology_*.log` 出现
  `[Traffic] Flow h1->h4 (5Mbps) routed via [SPF]`。

现场实际输出（2026-11-18 22:40）：

```text
PASS 启动单流 h1->h4 5Mbps/10s
PASS 引擎报告单流已建立
PASS 单流使用 SPF
PASS 路径含交换机
PASS 路径上每台交换机 1 条 priority-200 规则
PASS 流表 match 端口与 udp_dst 一致
PASS 单流期间 utilization 上升（峰值 51.4%）
PASS 10s 后单流结束
PASS 单流结束后 16 台交换机无 priority-200 残留
PASS 停流后利用率回落（final 2.5%）
PASS 日志出现要求的 SPF 路由行
```

## 4. M6-04 在线策略切换（现场待验证）

同一个验收脚本随后启动三条 trace 流：

| 流 | 启动时刻 | 路径 | 预期策略 |
|---|---:|---|---|
| `m6spf` | 0s | h1→h4 | SPF |
| `m6mst` | 10s | h2→h3 | MST |
| `m6custom` | 20s | h3→h2 | CUSTOM |

在 `m6spf` 建立后切换 `spf→mst`，在 `m6mst` 建立后切换 `mst→custom`。
断言：切换响应含 `previous` 与 `existing_flows_unchanged=true`；最早建立的
SPF 流策略/路径不变；新流分别标记 `[MST]`/`[CUSTOM]`。

现场实际输出（2026-11-18 22:40）：

```text
PASS 启动三流 trace（SPF/MST/CUSTOM）
PASS SPF 流已建立
PASS 切换到 MST，previous=spf、已建流不变
PASS 切换后 SPF 已建流 cookie/路径/策略未变
PASS 第 10s 的新流使用 MST
PASS 切换到 CUSTOM，previous=mst
PASS 第 20s 的新流使用 CUSTOM
PASS CUSTOM 切换后最早的 SPF 流仍保持原 cookie/路径
PASS 日志出现 [MST] 与 [CUSTOM] 路由行
```

## 5. M6-05 停止清理（现场待验证）

验收脚本最后 stop 并检查：

- `/api/traffic/status`: `running=false, stopping=false, active_flows=0`；
- `/api/algo/status`: `active_flows=0`，默认流 64；
- 16 台交换机 `/stats/flow/<dpid>` 无 priority-200；
- `/api/metrics/current`: `reserved_mbps_total=0`；
- 利用率 <3%；
- `pgrep -c iperf` = 0，无 `Z` 状态 iperf。

现场实际输出（2026-11-18 22:40）：

```text
PASS 控制器 active_flows=0
PASS 默认目的流 64 条保留
PASS 16 台交换机无 priority-200 残留
PASS reserved_mbps_total=0
PASS 停止后利用率回落到 <3%（当前 2.67%）
PASS 无 iperf 进程残留
PASS 无僵尸 iperf
```

## 6. M6-06 汇总产物

- 验收报告：`results/verify_live_m6.json`（脚本自动写，含每项 PASS/FAIL、
  时间、最新 controller/topology 日志路径）；
- 日志：`results/logs/controller_*.log`、`topology_*.log`；
- 本文件：现场命令 + 实际输出 + 时间 + 版本。

## 已知未覆盖项

- 前端 sdn-viz 不在 M6；按约定推迟到 M10，且改动需用户单独同意。
- `reserved=0` 现在由 `/api/metrics/current.reserved_mbps_total` 现场断言；
  单测覆盖删除释放，现场待上述脚本执行。
