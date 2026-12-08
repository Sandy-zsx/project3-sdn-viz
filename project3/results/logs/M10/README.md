# M10 前端联调（P3 侧进行中，2026-11-19）

## 已完成

- M10-01 契约测试：`tests/test_frontend_contract.py`，覆盖 topology/metrics/
  algo/场景接口字段与错误体。
- M10-05 P3 场景采集与 API（summary 已补 `mean_active_link_peak_util` / `active_links`，并用 `scripts/backfill_scenario_metrics.py` 回填已有 heavy/light/dumbbell）：
  - `experiment_compare.py --capture-links` 每秒抓
    `/api/topology` 的逐链路 utilization；
  - `results/scenarios/<id>.json` + `index.json`；
  - `GET /api/experiments/scenarios` 与
    `GET /api/experiments/scenarios/<id>`；
  - 已采集 `heavy_4x4`、`light_4x4`、`dumbbell`（4 交换机历史）
  和 `dumbbell_8`（8 交换机，2026-11-25）。
- M10-06 第一版提示词：`docs/FRONTEND_SCENARIO_PROMPT.md`；
- 引擎整合提示词（交 sdn-viz agent）：`docs/SDN_VIZ_ENGINE_INTEGRATION_PROMPT.md`；
  用户已确认：独立“实验回放”标签页、1/2 栏可切换、每栏独立策略下拉、
  指标卡放在各栏拓扑下方、默认哑铃场景；主机和接入链路参与变色；
  两栏共享时间轴，默认哑铃 2x、重载/轻载 4x；吞吐/丢包显示覆盖条数；
  用户已手动微调主题 A/B 的四段链路颜色。

## 场景数据

| id | 状态 | 文件 |
|---|---|---|
| `heavy_4x4` | 已采集 | `results/scenarios/heavy_4x4.json`（227KB） |
| `light_4x4` | 已采集 | `results/scenarios/light_4x4.json` |
| `dumbbell` | 已采集（4 交换机历史） | `results/scenarios/dumbbell.json`；8 节点/8 链路/30 samples/策略；SPF 99.87%、MST 99.93%、CUSTOM 86.16% |
| `dumbbell_8` | 已采集（当前展示，8 交换机） | `results/scenarios/dumbbell_8.json`；12 节点/12 链路/30 samples/策略；SPF 99.97%、MST 99.97%、CUSTOM 64.61% |

采集命令（重载示例）：

```bash
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/experiment_compare.py \
    --trace /home/lab/project3/results/traces/trace_20261114.json \
    --strategies spf,mst,custom --tail 10 --tag heavy_capture \
    --capture-links --scenario-id heavy_4x4 \
    --scenario-name "重载 4×4" --topology-name grid
```

8 交换机哑铃采集已完成（2026-11-25）：

```bash
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/experiment_compare.py \
    --trace /home/lab/project3/results/traces/trace_dumbbell_20261114.json \
    --strategies spf,mst,custom --tail 10 --tag dumbbell8 \
    --capture-links --scenario-id dumbbell_8 \
    --scenario-name "哑铃双核心（8 交换机）" --topology-name dumbbell
```

现场 API 已验证：

```bash
curl -s http://127.0.0.1:8080/api/experiments/scenarios
curl -s http://127.0.0.1:8080/api/experiments/scenarios/heavy_4x4
```

## 测试

```text
Ran 176 tests
OK (skipped=1)

644c86205832099b98b8eb12aefe9db2a652f865b9789e05a2acdc260bf3c6ef  unit_tests_20261119.txt
```

## 待办

- 与用户确认提示词细节；
- 用户同意后转交 sdn-viz agent 实现；
- M10-03 UI 联调、M10-04 文档。
