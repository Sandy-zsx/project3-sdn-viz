# SDN Min-Max 负载均衡实验平台

本仓库包含两个协作项目：

```text
project3/   # Ryu + Mininet 真实流量生成、路由算法、流表、统计与实验
sdn-viz/    # Flask + vis-network 前端、拓扑编辑与流量可视化
```

## 项目 3 内容

- `ryu_app/`：Ryu 控制器、SPF/MST/CUSTOM 算法、流表、端口统计、REST API
- `traffic/`：iperf 流量引擎、Popen 管理、控制端
- `topo/`：4×4 网格与哑铃拓扑、启动器
- `benchmarks/`：trace 生成、A/B/C 对比、复杂度压测
- `results/`：固定 trace、实验 CSV/JSON/SVG、场景逐链路数据和现场记录
- `docs/`：API、复杂度、局限性、现场验证、报告、汇报材料

## sdn-viz 内容

- `app.py`：Flask 前端与 API 代理
- `mininet_agent.py`：Mininet 数据面、P3 流量引擎、拓扑重建
- `backend/`：拓扑/流表/场景/P3 客户端
- `static/`：页面、JS、CSS、vis-network
- `topology_specs/`：拓扑库（含 P3 网格/哑铃/漏斗）

## 环境

- Ryu 4.34
- Mininet 2.3.0
- Python 3.9
- Open vSwitch 2.17
- iperf 2.1.5

真实运行需要 root 启动 Mininet/OVS/TCLink；具体命令见
`project3/docs/API.md`、`project3/docs/VERIFY_LIVE.md` 和
`sdn-viz/CLAUDE.md`。

## 数据说明

- `project3/results/` 保留实验数据与现场记录；
- `sdn-viz/captures/`、`sdn-viz/run/`、虚拟环境、`__pycache__` 和
  原始逐流日志未纳入版本库；
- 真实 iperf 数据和离线算法推演在文档中分开标注；
- 仓库不包含任何 API key 或密码，AI key 只从环境变量读取。

## 快速验证

```bash
cd project3
./run_tests.sh
```

Ryu/Mininet 联调命令见 `project3/docs/VERIFY_LIVE.md`。
