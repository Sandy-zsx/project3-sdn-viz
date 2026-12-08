# M6 端到端联调（离线 2026-11-18；现场待验收）

## 产物

| 文件 | 用途 |
|---|---|
| `unit_tests_20261118.txt` | 152 项单测全绿（M6 新增 1 项：切换响应/ reserved 汇总） |
| `../../scripts/start_controller.sh` | 清理旧 Mininet + 启动 Ryu，日志落盘 |
| `../../scripts/start_topology.sh` | 等控制器可响应后启动 Mininet + 引擎 |
| `../../scripts/verify_m6_e2e.py` | 基线/单流/切换/停止清理一键验收 |
| `live_20261118.txt` | 现场 33 项验收逐字输出（全部 PASS） |
| `../../verify_live_m6.json` | 机器可读报告（ok=true，33 checks，0 failed） |
| `../../docs/VERIFY_LIVE.md` | 现场命令与实际输出（已补录） |

校验和：

```text
e4b6cbb3349ab7617e8c8ad328b2e2a080472409a8f8056c146694f6a48e8aa8  unit_tests_20261118.txt
```

## 离线检查

- `bash -n` 通过两个启动脚本；`--help` 可用。
- `py_compile` 通过验收脚本、`run_project3.py`、控制器。
- `run_project3.py` 新增固定文件日志 `results/logs/run_project3.log`；
  `verify_m6_e2e.py` 从它读取 SPF/MST/CUSTOM 路由行，不再依赖终端 tee。
  该改动需要重启 `run_project3.py` 才生效。
- 控制器测试覆盖：`POST /api/algo/switch` 返回
  `previous` + `existing_flows_unchanged=true`；`/api/metrics/current`
  暴露 `reserved_mbps_total/reserved_links`，删除流后归零。
- 152 项单测全绿。

## 现场结果（2026-11-18 22:40）

完整逐字输出见 [`live_20261118.txt`](live_20261118.txt)，
机器报告 `results/verify_live_m6.json`：`ok=true`，33 项，0 失败。

- M6-02：16 交换机/24 链路/4 主机；主机 MAC/IP/端口齐全；默认流 64；
  pingall 0.0%；h1→h4 4/4。
- M6-03：单流 h1→h4 5Mbps/10s；每跳 1 条 priority-200；端口一致；
  利用率峰值 51.4%，结束回落到 2.5%；无残留；SPF 日志存在。
- M6-04：spf→mst→custom；`previous` 正确；旧流 cookie/路径/策略不变；
  第 10s 新流 MST、第 20s 新流 CUSTOM；`[MST]/[CUSTOM]` 日志存在。
- M6-05：stop 后 active=0、默认流 64、16 台无数据流、reserved=0、
  利用率 2.67%、无 iperf/僵尸。

M6 已验收。`docs/VERIFY_LIVE.md` 已补录全部现场输出。
