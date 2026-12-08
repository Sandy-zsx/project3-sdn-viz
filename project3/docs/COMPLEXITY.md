# M8 复杂度与实时性

> 数据来源：`results/bench_algorithms.json`、`results/bench_algorithms.csv`、
> `results/complexity.md`、`results/bench_summary.svg`。
> 压测由 `benchmarks/bench_algorithms.py` 在**独立子进程**中完成，
> 不进入 Ryu 事件循环；每个用例超时 30s，父进程汇总。

## 1. 理论复杂度

| 策略 | 建图/预处理 | 单流决策 | 说明 |
|---|---|---|---|
| A SPF | O(V+E) 建图 | O((V+E) log V) | 每次 Dijkstra；静态跳数权重，不感知负载 |
| B MST | O(E log E) 建树 + O(V+E) 树邻接 | O(V) 树路径 BFS | MST 缓存在 `MSTCache`，拓扑/权重变化才重算 |
| C Custom | O(V+E) 建图 | O((V+E) log V) | 每次 Dijkstra，边权 `1/max(ρ,ε)+β` 依赖当前负载 |

代码中的对应注释：

- `ryu_app/algorithms/spf.py` 文件头；
- `ryu_app/algorithms/mst.py` 文件头；
- `ryu_app/algorithms/residual.py` 文件头与 `edge_cost`。

## 2. 压测方法

- 图族：`grid`（规整网格）与 `random`（随机树 + 额外边）；
- 规模：16 / 50 / 100 / 200 个交换机节点（另加 h1..h4 四个主机节点）；
- 密度：`sparse`（grid 原图/random 少额外边）与 `dense`（grid 加弦/
  random 多额外边）；
- 基线负载：每条交换机链路确定性 30% 负载，主机接入链路 0；
- 每个用例预热一次后重复 100 次真实 `RouteService.route` 调用；
- 统计 p50/p95/max、图构建耗时、MST 冷重算耗时、进程 RSS。

## 3. 实测结果摘要

完整 48 个用例见 `results/complexity.md` / `bench_algorithms.csv`。

### 100 节点

| 策略 | 最差 p95 | 最好 p95 |
|---|---:|---:|
| SPF | 1.718ms | 0.458ms |
| MST | 0.220ms | 0.182ms |
| CUSTOM | **3.262ms** | 0.895ms |

- 100 节点最差 p95 = **3.262ms**（grid/dense/custom）；
- 超过 50ms 的 100 节点用例：**0 个**；
- MST 冷重算耗时 0.8–1.0ms，单流随后走 O(V) 树路径。

### 200 节点

| 策略 | 最差 p95 |
|---|---:|
| SPF | 1.435ms |
| MST | 0.324ms |
| CUSTOM | 3.839ms |

全部 200 节点用例 p95 < 4ms，RSS 约 17.6–22.4MB。

### 结论

- 在 16–200 节点的 grid/random、稀疏/稠密图上，三种策略的单流决策
  p95 都远低于“几十毫秒”的要求；100 节点最差 3.26ms。
- CUSTOM 的 p95 约为 SPF 的 2–4 倍（高密 200 节点约 2.7 倍），
  但仍 <4ms；代价来自每流一次负载感知 Dijkstra。
- MST 单流最快（缓存后树路径），但路径质量以高峰值为代价；复杂度优势
  不能替代负载均衡效果。
- 以上是离线 Python 进程内数据；M7 现场控制器日志的 SPF/CUSTOM
  `Time` 也在 0.1–10ms 量级，方向一致。

## 4. 降级方案

本项目的 200 节点上限内不需要降级；若未来规模/到达率显著增大，
按以下顺序降级（阈值来自上表，而不是拍脑袋）：

1. **负载快照**：每 2s 更新一次 `L_e`，不在每流里重复计算全图负载；
   现有 `stats.py` 已经是 2s 采样，可直接复用。
2. **限制候选跳数 `MAX_HOPS`**：超过阈值回退 SPF，避免大图上 Dijkstra
   遍历全部节点；100/200 节点实测 p95 <4ms，暂不启用。
3. **路径缓存**：对 `(src,dst)` 缓存候选路径，负载变化时只重排候选；
   适合主机对固定的数据中心场景。
4. **批量/周期决策**：高到达率时合并决策，或直接回退 SPF/ECMP，
   保证控制面不被单流路由拖慢。
5. 若单流 p95 接近 50ms（当前 200 节点离该阈值还有 ~13 倍余量），
   优先启用第 1、2 条，并在报告中记录触发条件。

## 5. 事件循环隔离（M8-05）

```bash
grep -rn "bench_algorithms\|timeit" ryu_app/
```

结果为空。`ryu_app/algorithms/metrics.py` 里只有单次决策的轻量
`time.perf_counter()` 计时（用于 p50/p95 统计），不是 benchmark；
大规模压测全部在 `benchmarks/` 的独立子进程里执行。现场 M7 runner
也在独立进程轮询 REST，不进入 Ryu 事件循环。
