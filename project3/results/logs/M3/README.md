# M3 流表与路由服务（离线 2026-11-15，现场 2026-11-16）

> 环境：Python 3.9.25，`/opt/ryu-venv/bin/python`；离线单测不需要 root。
> 现场验收：Ryu 4.34 + Mininet 2.3.0 + OVS 2.17.12，2026-11-16 通过。

## 产物

| 文件 | 生成命令 | 用途 |
|---|---|---|
| `unit_tests_20261115.txt` | `./run_tests.sh 2>&1 \| tee results/logs/M3/unit_tests_20261115.txt` | 107 项单测全绿，其中 M3 新增 31 项 |
| `live_20261116.txt` | 控制台逐字粘贴 | 现场 HTTP 验收与 `/stats/flow/1`、`ovs-ofctl` 实际输出 |
| `../../docs/API.md` | 手工维护 | M3 接口契约、流表分层、`/stats/flow` 与 `ovs-ofctl` 检查方法 |
| `../../../scripts/verify_m3_api.py` | 手工维护 | 现场 HTTP 一键验收；2026-11-16 已运行并修正字段别名 |

校验和：

```text
ce3334371f36dab32709bd2fcaf06a58947af75a99784247be9100aa941e0b46  unit_tests_20261115.txt
```

## 离线覆盖

- M3-01：cookie 生成/解析、priority 200/100、UDP 5 元组 + `in_port`。
- M3-02：每条路径每台交换机一条 FlowMod、出端口、`hard_timeout=duration+5`；
  端口未知时 fail-closed，且不会半条路径下发。
- M3-03：4 个目的 × 16 交换机 = 64 条默认流；重装只删 default cookie，
  数据流规则保留。
- M3-04：按精确 cookie 删除数据流；释放 reserved；不碰 default/LLDP。
- M3-05：`POST /api/route` 成功返回路径/cookie/`flows_installed`；
  `DELETE /api/route/<flow_id>` 返回 `removed`；400/404/409/503 覆盖。
- M3-06：同 src/dst、不同 `udp_dst` 两条流共存，cookie/端口不同，
  后下发不覆盖先下发。
- M3-07：`docs/API.md` 写清 `/stats/flow/1` 与
  `sudo ovs-ofctl -O OpenFlow13 dump-flows s1` 的检查点。

## 现场验收（必须由用户执行）

顺序不能反（`sudo mn -c` 会 killall `ryu-manager`）：

```bash
# 0. 清理
sudo mn -c

# 1. 终端 1：控制器
/opt/ryu-venv/bin/ryu-manager --observe-links \
    ryu.app.ofctl_rest /home/lab/project3/ryu_app/project3_controller.py

# 2. 终端 2：拓扑（M3 阶段还没有 M4 的 run_project3.py，先用 Mininet CLI）
#    进入 mininet> 提示符后执行 pingall，等控制器日志出现“拓扑已静默”
cd /home/lab/project3
sudo mn --custom /home/lab/project3/topo/topo_project3.py \
    --topo project3 --controller remote --link tc

# 3. 等 pingall 成功、控制器日志“拓扑已静默”后，终端 3：
/opt/ryu-venv/bin/python /home/lab/project3/scripts/verify_m3_api.py

# 4. 流表人工核对
curl -s http://127.0.0.1:8080/stats/flow/1 | python3 -m json.tool
sudo ovs-ofctl -O OpenFlow13 dump-flows s1
```

预期：数据流 `priority=200,cookie=0x3b0000xx`，默认流
`priority=100,cookie=0x3b10xxxx`，LLDP `priority=65535` 与 table-miss
`priority=0` 仍在；DELETE 后数据流消失、default/LLDP 不变。

## 现场结果（2026-11-16）

完整逐字输出见 [`live_20261116.txt`](live_20261116.txt)。

- 第 1 次运行：验收脚本自身把 `{"1": [flow, ...]}` 当成 dict 解析，抛
  `AttributeError: 'list' object has no attribute 'get'`；修复 `flow_entries()`
  后重跑。控制器的 `/api/route` 与流表下发本身已通过前 10 项检查。
- 第 2 次运行：18 项检查中 17 项 PASS。唯一 FAIL 是脚本查 `match["udp_dst"]`，
  而 ofctl_rest 返回 OpenFlow 字段名 `tp_dst`；值 `5002` 与 API 返回的
  `udp_dst` 完全一致。脚本已改为同时接受 `udp_dst`/`tp_dst`，这不是数据面缺陷。
- 现场确认：默认目的流 64 条；h1→h4 下发后 `active_flows=1`；
  `/stats/flow/1` 可见 priority-200 数据流与 priority-100 默认流；
  DELETE 后 `active_flows=0`；未知主机 404、非法策略 400。
- `ovs-ofctl dump-flows s1` 可见 LLDP（cookie 0、priority 65535）、
  4 条默认流（cookie `0x3b10xxxx`）和 table-miss（cookie 0、priority 0），
  删除数据流没有误删这些规则。

M3-05/M3-07 的真机部分已由上述输出覆盖，状态为 `[x] 已验收`；
现场记录同时写入 `docs/API.md` 第 8 节（M4/M5 新增章节后顺延）。
