# M5 利用率与指标（离线 2026-11-18；现场待验收）

> 环境：Python 3.9.25，`/opt/ryu-venv/bin/python`；离线单测不需要 root。
> 真机部分需要 Ryu + Mininet + iperf，命令见最后一节。

## 产物

| 文件 | 生成命令 | 用途 |
|---|---|---|
| `unit_tests_20261118.txt` | `./run_tests.sh 2>&1 \| tee results/logs/M5/unit_tests_20261118.txt` | 151 项单测全绿；M5 新增 21 项 |
| `live_20261118.txt` | 控制台逐字粘贴 | 真实单流利用率全部 PASS |
| `ryu_app/stats.py` | 手工实现 | 异步端口统计、差分、EWMA、链路映射、历史环 |
| `ryu_app/project3_controller.py` | 修改 | 统计循环/回复处理、拓扑利用率字段、metrics API |
| `../../scripts/verify_m5_stats.py` | 手工实现 | 单流利用率上升/回落现场验收 |
| `../../docs/API.md` | 手工维护 | metrics 契约、单位、limit 行为 |

校验和：

```text
1d518bd65a5bf66bd88d5dce0fd4e7154211477790b40fc30a992d82feb68c75  unit_tests_20261118.txt
```

## 离线覆盖

- M5-01：首轮回复只建基线（速率 0）；`OFPPortStatsRequest` 异步发送，
  每台交换机 1 条请求；没有 `get_all_*`。
- M5-02：4×4 图上 24 条交换机链路 + 4 条主机链路 = 28 条全部有映射；
  56 个方向；未知端口不崩溃。
- M5-03：Δbytes 差分正确；累计字节持续增长时速率稳定；EWMA 按
  `0.5*new + 0.5*old` 手算一致；停流 8 个采样后衰减到首值的 5% 以下；
  计数器回绕钳到 0。
- M5-04：`reserved=5` 时 `effective=5`；measured=2 → 5；measured=8 → 8；
  释放后回到 measured。
- M5-05：`/api/topology` 每条链路有 `utilization/rx_bps/tx_bps/capacity_mbps`；
  `meta.max_utilization/avg_utilization` 为数值；主机链路也在 `links[]`；
  `/topology` 同步暴露。
- M5-06：history 点含 `time/ts/max_util/avg_util/strategy/active_flows`
  与 `max_utilization/avg_utilization` 别名；`limit=0` 空、`99999` 截断、
  非法值 400；`interval_s=2.0`。

## 现场验收（必须由用户执行）

前置：**重启 Ryu**（加载新的 `ryu_app/stats.py`），再启动
`topo/run_project3.py --no-cli`。顺序仍是 `sudo mn -c` → Ryu →
run_project3，避免 `mn -c` 杀掉控制器。

```bash
# 拓扑字段
curl -s http://127.0.0.1:8080/api/topology | python3 -m json.tool | head -60
curl -s http://127.0.0.1:8080/api/metrics/current | python3 -m json.tool
curl -s 'http://127.0.0.1:8080/api/metrics/history?limit=10' | python3 -m json.tool

# 单流：h1→h4 8Mbps/10s，采样 25s
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m5_stats.py
```

预期：

- 空闲时 `max_utilization` 接近 0；
- 流开始后 2–4s 内明显上升（8Mbps / 10Mbps 容量，EWMA 收敛后接近 70–80%）；
- 10s 流结束后继续观察 15s，`max_utilization` 回落到 3% 或峰值的 20% 以下；
- history 不是单调增长，至少 3 个不同取值；
- 停流后 `active_flows=0`、无 iperf 进程。

## 现场结果（2026-11-18）

完整逐字输出见 [`live_20261118.txt`](live_20261118.txt)。

- 空闲时 `max_utilization=0.03%`、`avg_utilization=0.017%`，28 条链路。
- 单流 h1→h4 8Mbps/10s：采样峰值 **82.5%**（第 9 个采样点），
  流结束后 15s 回落到 **0.9%**。
- 曲线先升后降、非直线；history 字段/limit 行为通过。
- stop 后 `active_flows=0`，无 iperf 残留。

M5 现场输出已齐，等用户明确确认后再把 M5 标为 `[x] 已验收`。
M4-08（5 分钟 soak）仍未执行，M4 保持 `[~] 待验收`。
