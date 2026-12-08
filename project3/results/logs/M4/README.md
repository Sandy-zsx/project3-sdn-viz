# M4 流量引擎（离线 2026-11-17；现场待验收）

> 环境：Python 3.9.25，`/opt/ryu-venv/bin/python`；离线单测不需要 root。
> 真机部分需要 Ryu + Mininet + iperf，命令见最后一节。

## 产物

| 文件 | 生成命令 | 用途 |
|---|---|---|
| `unit_tests_20261117.txt` | `./run_tests.sh 2>&1 \| tee results/logs/M4/unit_tests_20261117.txt` | 130 项单测全绿；M4 新增 23 项 |
| `live_20261118_burst.txt` | 控制台逐字粘贴 | 真实 Ryu + Mininet + iperf 的 20 流突发全部 PASS |
| `live_20261118_soak.txt` | 控制台逐字粘贴 | 300 秒稳定性与 stop 清理全部 PASS |
| `traffic/process_manager.py` | 手工实现 | Popen 注册表、poll 回收、terminate/wait/kill、atexit |
| `traffic/engine.py` | 手工实现 | 泊松到达、负指数时长、生命周期、trace 回放 |
| `traffic/control_server.py` | 手工实现 | `127.0.0.1:8090` 的 `/start /stop /status` |
| `topo/run_project3.py` | 手工实现 | root 启动 Mininet + pingall + 引擎 + 控制端 |
| `../../scripts/verify_m4_live.py` | 手工实现 | 真实 20 流突发 / 5 分钟稳定性验收 |
| `../../docs/API.md` | 手工维护 | `/api/traffic/*` 契约与现场检查命令 |

校验和：

```text
d0325dca1e5cf2d451c4369f125233355b3f2cac725b45709e15b54b1b1804ac  unit_tests_20261117.txt
```

## 离线覆盖

- M4-01：真实 `sleep 5` 子进程启动/停止；`poll() is not None`；注册表清空；
  重复 `stop_all` 幂等；退出进程由 `poll_all()` 回收；20 个进程并发 TERM
  在 2s 内清空（不再逐条 `wait(3s)` 叠加）。
- M4-02：固定 seed 1000 次采样，平均到达间隔≈2.0s、平均时长≈10.0s
  （±15%）；速率在 `[1,10]`；源/目的一定不同；端口池无重复且会耗尽；
  达到 `MAX_CONCURRENT_FLOWS` 时 `skipped` 增加。
- M4-03：事件顺序 `route -> server popen -> client popen`；到期后
  terminate/wait/kill + `DELETE /api/route/<flow_id>`；日志逐字匹配
  `[Traffic] Flow h1->h4 (5Mbps) routed via [SPF] path: s1->s2->s5, Time: 1.2ms`；
  client 提前退出也会清理；选路失败释放端口且不留半条流。
- M4-04：真实 HTTP 控制端（临时端口）：`/status`、`/start`、重复 start 409、
  `/stop`、未知路径 404、非法 JSON 400；另用真实 `TrafficEngine` + 假 Host
  走一遍 start → status → 重复 start 409 → stop，确认不是只对假引擎有效。
- M4-06：Ryu REST 直接调用代理方法，真实转发到本地假引擎；引擎离线
  （连接被拒）返回 503 `traffic_engine_unavailable`。
- 另增 3 项控制器测试：`udp_dst` 候选端口被采纳、越界 400、重复 409、
  删除后可复用。

## 现场验收（必须由用户执行）

顺序不能反（`sudo mn -c` 会 killall `ryu-manager`）：

```bash
# 0. 清理（此时不要已启动 Ryu）
sudo mn -c

# 1. 终端 1：控制器（非 root）
/opt/ryu-venv/bin/ryu-manager --observe-links \
    ryu.app.ofctl_rest /home/lab/project3/ryu_app/project3_controller.py

# 2. 终端 2：Mininet + 引擎（root，同一个 venv）
sudo env PYTHONPATH=/usr/lib/python3/dist-packages \
    /opt/ryu-venv/bin/python /home/lab/project3/topo/run_project3.py \
    --profile small --no-cli

# 3. 终端 3（普通用户）：先测代理，再跑 20 流突发
#    注意用绝对路径；从 ~ 运行相对路径会报 can't open file
curl -s http://127.0.0.1:8080/api/traffic/status | python3 -m json.tool
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m4_live.py \
    --mode burst

# 4. 5 分钟稳定性（M4-08）
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m4_live.py \
    --mode soak --duration 300

# 5. 手工冒烟一条流
curl -s -X POST http://127.0.0.1:8080/api/traffic/start \
  -H 'Content-Type: application/json' \
  -d '{"profile":"small","seed":20261114,
       "mean_interarrival_s":5,"mean_duration_s":10}'
sleep 3
curl -s http://127.0.0.1:8080/api/traffic/status | python3 -m json.tool
curl -s http://127.0.0.1:8080/stats/flow/1 | python3 -m json.tool
sudo ovs-ofctl -O OpenFlow13 dump-flows s1
curl -s -X POST http://127.0.0.1:8080/api/traffic/stop
```

预期：

- `run_project3.py` 日志出现 `16 交换机 / 4 主机`、`4 主机 + 64 条默认目的流`；
- `/api/traffic/start` 返回生效配置；重复 start 409；
- 20 条流并发时 `/api/traffic/status.flows[].udp_dst` 互不重复；
- stop 后 `active_flows=0`、交换机无 priority-200 规则、LLDP/table-miss
  仍在、`pgrep -a iperf` 为空、无 `Z` 状态；
- 5 分钟内引擎不崩溃、活跃流不超过上限、stop 后同样清零。

`reserved=0` 目前没有 REST 字段可查，需等 M5 指标 API；M4-07 的该项
现场断言在 M5 完成后补。

## 现场结果（2026-11-18，burst）

完整逐字输出见 [`live_20261118_burst.txt`](live_20261118_burst.txt)。

- 20 条并发真实 iperf 流成功；`udp_dst` 无重复，未超过 `MAX_CONCURRENT_FLOWS`。
- stop 代理因 2s 超时先返回 503，引擎继续后台清理；轮询后
  `active_flows=0`、`stopping=false`。
- 16 台交换机均无 priority-200 残留；默认目的流 64 条、LLDP、table-miss
  均保留；无 iperf 进程、无僵尸。
- 唯一未现场断言的是 `reserved=0`：M4 没有暴露该字段，等 M5 指标 API。
- M4-08（300 秒 soak，2026-11-18）已通过：全程未中断，峰值 9 条活跃流，
  引擎 `errors` 为空，`run_project3.py` 峰值 RSS ≈ 22852 KB；stop 后同样
  16 台交换机无残留、默认流/LLDP/table-miss 保留、无 iperf/僵尸。
  逐字输出见 `live_20261118_soak.txt`。

M4 的 burst + soak + 清理证据已齐；状态仍等用户明确确认后再改 `[x]`。

## 已知边界

- `iperf` 实际发包质量受 Mininet/TCLink CPU 与 UDP 超卖影响；M4 验收只看
  真实进程/流表/生命周期，不把 iperf 带宽当作链路容量证明。
- Ryu 代理超时 2s；引擎正常响应远低于该值。若 stop 需要等待多秒，
  代理可能先返回 503，重试即可；引擎侧仍会完成清理。
