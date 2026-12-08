# M8 复杂度/实时性实测汇总

- 生成时间：2026-11-19T19:37:53
- profile：small；repeats=100；baseline load=30%

| 图族 | 密度 | 交换机 | 策略 | p50(ms) | p95(ms) | max(ms) | MST 重算(ms) | RSS(KB) |
|---|---|---:|---|---:|---:|---:|---:|---:|
| grid | sparse | 16 | spf | 0.082 | 0.154 | 0.317 | - | 17664 |
| grid | sparse | 16 | mst | 0.056 | 0.152 | 0.316 | 0.224 | 17792 |
| grid | sparse | 16 | custom | 0.186 | 0.432 | 0.937 | - | 17664 |
| grid | dense | 16 | spf | 0.103 | 0.185 | 0.322 | - | 17792 |
| grid | dense | 16 | mst | 0.038 | 0.091 | 0.349 | 1.895 | 17920 |
| grid | dense | 16 | custom | 0.217 | 0.376 | 0.732 | - | 17664 |
| grid | sparse | 50 | spf | 0.233 | 0.344 | 0.460 | - | 17664 |
| grid | sparse | 50 | mst | 0.087 | 0.207 | 1.570 | 0.683 | 17920 |
| grid | sparse | 50 | custom | 0.518 | 0.882 | 2.031 | - | 17664 |
| grid | dense | 50 | spf | 0.254 | 0.494 | 1.527 | - | 17792 |
| grid | dense | 50 | mst | 0.059 | 0.167 | 2.469 | 0.412 | 18048 |
| grid | dense | 50 | custom | 0.580 | 0.796 | 1.847 | - | 17920 |
| grid | sparse | 100 | spf | 0.435 | 1.718 | 4.579 | - | 17792 |
| grid | sparse | 100 | mst | 0.104 | 0.188 | 0.256 | 0.848 | 18048 |
| grid | sparse | 100 | custom | 0.769 | 1.329 | 2.849 | - | 17792 |
| grid | dense | 100 | spf | 0.546 | 0.874 | 1.342 | - | 18688 |
| grid | dense | 100 | mst | 0.113 | 0.220 | 0.968 | 0.875 | 18816 |
| grid | dense | 100 | custom | 1.395 | 3.262 | 4.432 | - | 18816 |
| grid | sparse | 200 | spf | 0.756 | 1.178 | 1.742 | - | 18176 |
| grid | sparse | 200 | mst | 0.193 | 0.324 | 0.711 | 1.634 | 18560 |
| grid | sparse | 200 | custom | 1.955 | 3.800 | 5.045 | - | 18048 |
| grid | dense | 200 | spf | 1.032 | 1.435 | 1.681 | - | 22144 |
| grid | dense | 200 | mst | 0.150 | 0.240 | 2.370 | 2.193 | 22400 |
| grid | dense | 200 | custom | 2.324 | 3.839 | 4.776 | - | 22140 |
| random | sparse | 16 | spf | 0.072 | 0.145 | 0.223 | - | 17664 |
| random | sparse | 16 | mst | 0.055 | 0.149 | 0.201 | 0.436 | 17792 |
| random | sparse | 16 | custom | 0.122 | 0.289 | 0.835 | - | 17664 |
| random | dense | 16 | spf | 0.097 | 0.171 | 0.225 | - | 17664 |
| random | dense | 16 | mst | 0.038 | 0.056 | 0.159 | 0.200 | 17792 |
| random | dense | 16 | custom | 0.204 | 0.317 | 0.530 | - | 17664 |
| random | sparse | 50 | spf | 0.171 | 0.276 | 0.493 | - | 17792 |
| random | sparse | 50 | mst | 0.068 | 0.161 | 0.272 | 0.381 | 17920 |
| random | sparse | 50 | custom | 0.215 | 0.425 | 1.288 | - | 17792 |
| random | dense | 50 | spf | 0.212 | 0.319 | 0.478 | - | 17920 |
| random | dense | 50 | mst | 0.059 | 0.114 | 0.159 | 0.611 | 18048 |
| random | dense | 50 | custom | 0.419 | 0.676 | 1.089 | - | 17920 |
| random | sparse | 100 | spf | 0.311 | 0.458 | 1.249 | - | 18688 |
| random | sparse | 100 | mst | 0.089 | 0.182 | 0.344 | 1.009 | 18816 |
| random | sparse | 100 | custom | 0.634 | 0.895 | 1.061 | - | 18688 |
| random | dense | 100 | spf | 0.475 | 0.741 | 0.928 | - | 18688 |
| random | dense | 100 | mst | 0.091 | 0.202 | 0.287 | 0.814 | 18816 |
| random | dense | 100 | custom | 1.054 | 1.432 | 2.373 | - | 18688 |
| random | sparse | 200 | spf | 0.605 | 0.950 | 1.368 | - | 22016 |
| random | sparse | 200 | mst | 0.138 | 0.258 | 0.395 | 1.563 | 22016 |
| random | sparse | 200 | custom | 1.245 | 1.807 | 2.287 | - | 22016 |
| random | dense | 200 | spf | 0.886 | 1.392 | 3.151 | - | 22272 |
| random | dense | 200 | mst | 0.110 | 0.221 | 0.333 | 1.460 | 22400 |
| random | dense | 200 | custom | 1.409 | 3.436 | 4.549 | - | 22272 |

## 100 节点

- 100 节点最差 p95：grid / dense / custom = **3.262 ms**。
- 超过 50ms 的 100 节点用例：0 个。

> 数据来自子进程隔离的真实 `RouteService.route` 调用；
> 图表见 `results/bench_summary.svg`。
