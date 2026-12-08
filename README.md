# SDN Min-Max 负载均衡实验平台

本仓库是一个 monorepo，包含两个协作项目：

```text
project3/   # Ryu + Mininet：真实流量生成、路由算法、流表、端口统计、实验
sdn-viz/    # Flask + vis-network：拓扑编辑、实时利用率、场景回放、P3 流量控制
```

目标是提供一个**可复现的真实流量实验平台**：

1. 用 iperf 在 Mininet 主机命名空间里发真实 UDP 流；
2. Ryu 控制器运行 SPF、MST、CUSTOM 三种策略并下发 OpenFlow 流表；
3. 端口统计差分得到每条链路的真实利用率；
4. 前端展示拓扑、利用率曲线、策略对比和局限场景。

---

## 1. 目录说明

### project3

| 路径 | 内容 |
|---|---|
| `config.py` | 唯一参数源：profile、容量、速率、到达/时长、cookie、端口 |
| `ryu_app/` | Ryu 控制器、拓扑发现、图模型、A/B/C 算法、流表、统计、REST |
| `traffic/` | iperf 生命周期、Popen 管理、流量引擎、8090 控制端 |
| `topo/` | 4×4 网格、哑铃拓扑、启动器、链路指标 |
| `benchmarks/` | trace 生成、A/B/C 对比、复杂度压测、场景采集 |
| `tests/` | 176 项离线单元测试（1 项需要 Mininet 的测试会跳过） |
| `results/` | 固定 trace、实验 CSV/JSON/SVG、场景逐链路数据、现场记录 |
| `docs/` | API、复杂度、局限性、现场验证、完整报告、汇报材料 |
| `scripts/` | 控制器/拓扑启动、M4/M5/M6/M9 验收脚本 |

### sdn-viz

| 路径 | 内容 |
|---|---|
| `app.py` | Flask 路由、API 代理、前端入口 |
| `mininet_agent.py` | 唯一 Mininet 所有者、拓扑重建、P3 engine 嵌入 |
| `backend/` | 拓扑/流表/场景/P3 客户端、`p3_traffic` 引擎副本 |
| `static/` | 页面、JS、CSS、vis-network |
| `topology_specs/` | 拓扑库：P3 网格、8 交换机哑铃、漏斗、算法演示图 |
| `run_tests.sh` | 后端单测 + JS 语法检查 |

---

## 2. 未纳入仓库的内容

这些内容被 `.gitignore` 排除，clone 后需要自行生成：

- `sdn-viz/.venv/`：Python 虚拟环境
- `sdn-viz/run/`：启动日志、临时拓扑快照
- `sdn-viz/captures/`：运行期抓包/场景捕获
- `__pycache__/`、`*.pyc`、`.pytest_cache/`
- `project3/results/logs/` 下的 `flow_*.log`、`controller_*.log`、
  `topology_*.log`、`run_project3.log` 等原始运行日志

保留的是源码、文档、固定 trace、实验 CSV/JSON/SVG、场景数据和
`results/logs/M*/` 现场记录。

仓库不包含任何 API key 或密码。AI 功能（sdn-viz）只从环境变量
`DEEPSEEK_API_KEY` 读取，不要把 key 写进代码、配置文件或提交记录。

---

## 3. 环境要求

推荐 Ubuntu 22.04 或相近环境：

- Ryu 4.34
- Python 3.9+
- Mininet 2.3.0
- Open vSwitch 2.17+
- iperf 2.1.5（需要 `/usr/bin/iperf`）
- TCLink（Mininet 自带）
- Node.js（仅用于 `sdn-viz/run_tests.sh` 的 JS 语法检查）
- `zenity`（`sdn-viz/start_all.py` 通过它弹 sudo 密码框）

Mininet/OVS/TCLink 需要 root；Ryu 和 Flask 用普通用户运行。

---

## 4. 第一次使用：安装依赖

### 4.1 克隆仓库

```bash
git clone https://github.com/Sandy-zsx/project3-sdn-viz.git
cd project3-sdn-viz
```

下面假设仓库根目录为：

```bash
export REPO_ROOT="$(pwd)"
```

### 4.2 安装系统依赖

```bash
sudo apt update
sudo apt install -y \
  mininet openvswitch-switch iperf \
  python3 python3-venv python3-pip \
  nodejs zenity
```

检查：

```bash
mn --version
ovs-vsctl --version
iperf -v
python3 --version
```

### 4.3 创建 Ryu/P3 的 Python 环境

P3 默认命令使用 `/opt/ryu-venv`。如果不想用这个路径，请同步修改
`project3/scripts/*.sh` 和 `sdn-viz/start_all.py` 中的路径。

```bash
sudo python3 -m venv /opt/ryu-venv
sudo /opt/ryu-venv/bin/pip install --upgrade pip
sudo /opt/ryu-venv/bin/pip install -r "$REPO_ROOT/project3/requirements.txt"
```

验证 Ryu：

```bash
/opt/ryu-venv/bin/ryu-manager --version
```

### 4.4 创建 sdn-viz 的虚拟环境

```bash
python3 -m venv "$REPO_ROOT/sdn-viz/.venv"
"$REPO_ROOT/sdn-viz/.venv/bin/pip" install --upgrade pip
"$REPO_ROOT/sdn-viz/.venv/bin/pip" install -r "$REPO_ROOT/sdn-viz/requirements.txt"
```

### 4.5 修正本机路径（如果仓库不在 `/home/lab/project3`）

仓库里的启动器默认按作者机器路径编写。clone 到其他目录时至少检查：

- `sdn-viz/start_all.py` 的 `P3_CONTROLLER`
  应指向 `$REPO_ROOT/project3/ryu_app/project3_controller.py`
- `sdn-viz/config.py` 的 `P3_TRACE_DIR`
  可通过环境变量覆盖：

```bash
export P3_TRACE_DIR="$REPO_ROOT/project3/results/traces"
```

- 可选环境变量：

```bash
export RYU_BASE="http://127.0.0.1:8080"
export MININET_AGENT="http://127.0.0.1:9000"
export P3_ENGINE="http://127.0.0.1:8090"
export P3_OFP_PORT="6653"
export SDNVIZ_HOST="127.0.0.1"
export SDNVIZ_SPEC="$REPO_ROOT/sdn-viz/topology_specs/p3_grid4x4.json"
```

如果 `sdn-viz/start_all.py` 的 P3 控制器路径仍是 `/home/lab/...`，直接修改这一行：

```python
P3_CONTROLLER = str(Path(__file__).resolve().parent.parent /
                    "project3" / "ryu_app" / "project3_controller.py")
```

---

## 5. 离线自检（不需要 root）

```bash
cd "$REPO_ROOT/project3"
./run_tests.sh
```

预期：

```text
Ran 176 tests
OK (skipped=1)
```

sdn-viz 测试：

```bash
cd "$REPO_ROOT/sdn-viz"
./run_tests.sh
```

需要 `node`；没有安装时可只跑 Python 单测：

```bash
cd "$REPO_ROOT/sdn-viz"
PYTHONPATH=/usr/lib/python3/dist-packages \
  .venv/bin/python -m unittest discover -s tests
```

---

## 6. 启动方式

### 方式 A：统一启动 sdn-viz + P3（推荐）

`sdn-viz/mininet_agent.py` 是唯一 Mininet 所有者，内嵌 P3 流量引擎；
Ryu 控制器由 `start_all.py` 启动。

```bash
cd "$REPO_ROOT/sdn-viz"

# 默认 4×4 网格
.venv/bin/python start_all.py

# 8 交换机哑铃
.venv/bin/python start_all.py --spec topology_specs/p3_dumbbell.json

# 单出口漏斗
.venv/bin/python start_all.py --spec topology_specs/p3_funnel_single_sink.json
```

`start_all.py` 会：

1. 通过 `zenity` 弹 sudo 密码框；
2. 启动 P3 Ryu（REST 8080，OFP 6653）；
3. 启动 root agent（9000）并建 Mininet；
4. 启动嵌入的 P3 流量引擎（8090）；
5. 启动 Flask（8000）；
6. 等待 P3/agent/engine/拓扑就绪，并触发 pingall。

浏览器访问：

```text
http://<虚拟机IP>:8000
```

停止：在启动终端按 Ctrl+C；脚本会按 engine → agent → Ryu → Flask
顺序清理。

### 方式 B：只启动 P3（不用 sdn-viz）

适用于只看控制器/算法/实验：

```bash
# 终端 1
"$REPO_ROOT/project3/scripts/start_controller.sh"

# 终端 2
"$REPO_ROOT/project3/scripts/start_topology.sh --profile small
```

`start_controller.sh` 默认会先 `sudo mn -c`；`start_topology.sh`
不会执行 `mn -c`，避免杀掉已启动的 Ryu。

常用检查：

```bash
curl -s http://127.0.0.1:8080/api/health
curl -s http://127.0.0.1:8080/api/topology
curl -s http://127.0.0.1:8080/api/metrics/current
```

### 方式 C：只跑离线实验（不需要 Mininet/root）

```bash
cd "$REPO_ROOT/project3"

# 生成固定 trace（同 seed 完全一致）
/opt/ryu-venv/bin/python benchmarks/trace_gen.py \
    --gen-trace --seed 20261114

# 复杂度压测
/opt/ryu-venv/bin/python benchmarks/bench_algorithms.py --quick
```

---

## 7. 运行实验与更新数据

A/B/C 对比需要 Ryu + Mininet/引擎在线：

```bash
cd "$REPO_ROOT/project3"

/opt/ryu-venv/bin/python benchmarks/experiment_compare.py \
    --trace results/traces/trace_20261114.json \
    --strategies spf,mst,custom --tail 10 --tag heavy_capture \
    --capture-links --scenario-id heavy_4x4 \
    --scenario-name "重载 4×4" --topology-name grid
```

产物：

```text
results/compare_<profile>_<seed>_<tag>_<strategy>.csv
results/compare_<profile>_<seed>_<tag>_summary.json
results/compare_<profile>_<seed>_<tag>.md
results/compare_<profile>_<seed>_<tag>.svg
results/scenarios/<scenario-id>.json
```

场景 API：

```bash
curl -s http://127.0.0.1:8080/api/experiments/scenarios
curl -s http://127.0.0.1:8080/api/experiments/scenarios/dumbbell_8
```

现场验收脚本：

```bash
cd "$REPO_ROOT/project3"
/opt/ryu-venv/bin/python scripts/verify_m4_live.py --mode burst
/opt/ryu-venv/bin/python scripts/verify_m5_stats.py
/opt/ryu-venv/bin/python scripts/verify_m6_e2e.py
```

---

## 8. 继续开发

### 8.1 先选一个入口

| 想改什么 | 从哪里开始 |
|---|---|
| 新路由策略 | `project3/ryu_app/algorithms/` + `route_service.py` + `tests/` |
| 流表/cookie/默认流 | `project3/ryu_app/flow_manager.py` |
| 拓扑发现/REST | `project3/ryu_app/project3_controller.py` |
| 流量模型/iperf 生命周期 | `project3/traffic/engine.py`、`process_manager.py` |
| 端口统计/利用率 | `project3/ryu_app/stats.py` |
| 实验/复杂度/trace | `project3/benchmarks/` |
| 前端/场景回放 | `sdn-viz/static/`、`app.py`、`backend/` |
| 新拓扑 | `sdn-viz/topology_specs/` |

### 8.2 开发约定

- 真实数据优先：不要用 Mock/随机数冒充 iperf/端口统计；
- 路由决策只在 Ryu 侧：前端只通过 REST 调；
- 不阻塞 Ryu 事件循环：端口统计异步，Ryu→engine 走
  `eventlet.tpool`；
- 删除流只按项目 cookie/mask，不碰 LLDP/table-miss；
- 拓扑未就绪/端口未知 fail-closed 503；
- 每个新功能补单测，并更新对应 `docs/`；
- 实验结果必须记录 seed/trace hash/命令/时间，不写“应该可以”。

### 8.3 加一个新算法的最小步骤

1. 在 `project3/ryu_app/algorithms/` 新建模块，返回统一的
   `PathResult`；
2. 在 `route_service.py` 的分派里增加策略名；
3. 在 `config.py` 注册策略名；
4. 在 `tests/` 添加路径合法性、确定性、复杂度/边界测试；
5. 更新 `docs/API.md`、`docs/COMPLEXITY.md`；
6. 跑 `./run_tests.sh` 和一次真实对话实验。

### 8.4 加一个新拓扑

1. 在 `sdn-viz/topology_specs/` 添加 JSON spec；
2. 确认主机只使用 `h1..h4`（P3 当前只支持这四个主机名）；
3. 链路容量按 profile 设置（small=10Mbps）；
4. 通过 `start_all.py --spec ...` 启动，或前端“拓扑库”应用；
5. 用 `/api/health`、`/api/algo/status` 验证主机/默认流；
6. 重新采集场景数据。

### 8.5 提交前检查

```bash
cd "$REPO_ROOT"
./project3/run_tests.sh
./sdn-viz/run_tests.sh   # 需要 node
git status
git diff
```

提交示例：

```bash
git add .
git commit -m "feat: ..."
git push
```

不要在提交里加入 `.venv/`、`run/`、`captures/`、`__pycache__/`、
原始 `flow_*.log`，也不要把 `DEEPSEEK_API_KEY` 写入任何文件。

---

## 9. 常见问题

### `ModuleNotFoundError: No module named 'mininet'`

Mininet 在系统 `/usr/lib/python3/dist-packages`，不在项目 venv：

```bash
PYTHONPATH=/usr/lib/python3/dist-packages \
  /opt/ryu-venv/bin/python ...
```

### `Unable to contact the remote controller at 127.0.0.1:6653`

`sudo mn -c` 会 killall `ryu-manager`。顺序必须是：

```text
sudo mn -c → 启动 Ryu → 启动 Mininet/agent
```

不要在 Ryu 已启动后再执行 `mn -c`。

### 8080/8090/9000 端口被占用

```bash
ss -ltnp | grep -E '8080|8090|9000|8000'
```

停止旧进程后按顺序重启。Mininet 残留时先 `sudo mn -c`，再启动 Ryu。

### `start_all.py` 卡在 sudo/mn -c

`start_all.py` 用 zenity 弹密码框。确保有图形会话且已安装 zenity；
无图形环境时按 `sdn-viz/CLAUDE.md` 的手动三终端方式启动。

### 主机/默认流未就绪，`/api/route` 503

先 `pingall`，再等 `/api/health` 的 `topology.ready` 和
`/api/algo/status` 的 `default_flows_installed` 就绪。主机位置未知时
不要发流。

### iperf 启动失败

- 确认 `/usr/bin/iperf` 存在；
- 确认默认目的流已经安装（iperf2 的 TCP 控制连接需要）；
- 确认 `udp_dst` 在 5001–5999 且未被占用；
- 看 `project3/results/logs/flow_*.log` 的 server/client 输出。

---

## 10. 数据与证据

| 内容 | 路径 |
|---|---|
| 固定 trace | `project3/results/traces/` |
| A/B/C 对比 | `project3/results/compare_*` |
| 8 交换机哑铃场景 | `project3/results/scenarios/dumbbell_8.json` |
| 复杂度数据 | `project3/results/complexity.md`、`bench_summary.svg` |
| 单出口/突发 | `project3/results/limitation_*`、`project3/docs/LIMITATION.md` |
| 现场验收 | `project3/docs/VERIFY_LIVE.md`、`project3/results/logs/M*/` |
| 完整报告 | `project3/docs/REPORT.md` |
| API 契约 | `project3/docs/API.md` |

真实 iperf 数据与离线算法推演在文档中有明确标注；不要把
`p3_algorithm_simulation` 的数据当作现场实测。

---

## 11. 参考文档

- 环境与启动：`sdn-viz/CLAUDE.md`
- API：`project3/docs/API.md`
- 复杂度：`project3/docs/COMPLEXITY.md`
- 局限性：`project3/docs/LIMITATION.md`
- 现场验收：`project3/docs/VERIFY_LIVE.md`
- 完整报告：`project3/docs/REPORT.md`
- 汇报材料：`project3/docs/PRESENTATION_*.md`
- 前端提示词：`project3/docs/FRONTEND_SCENARIO_PROMPT.md`、
  `project3/docs/SDN_VIZ_ENGINE_INTEGRATION_PROMPT.md`
