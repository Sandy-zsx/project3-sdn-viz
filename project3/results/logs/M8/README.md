# M8 复杂度与实时性（2026-11-19）

## 产物

| 文件 | 生成命令 | 用途 |
|---|---|---|
| `../../docs/COMPLEXITY.md` | 手工整理 | 理论复杂度、实测结论、100 节点判定、降级方案 |
| `../../benchmarks/bench_algorithms.py` | 手工实现 | 子进程隔离压测，16/50/100/200 × grid/random × sparse/dense |
| `../../results/bench_algorithms.csv` | `bench_algorithms.py` | 48 个用例明细 |
| `../../results/bench_algorithms.json` | 同上 | 带环境/参数/每用例指标 |
| `../../results/bench_summary.svg` | 同上 | 4 个面板的 p95 vs 规模 |
| `../../results/complexity.md` | 同上 | 可读汇总表 + 100 节点结论 |
| `../../results/complexity.json` | 同上 | 机读汇总 |
| `../../tests/test_bench_algorithms.py` | 手工实现 | 用例构造/图构建/worker 单测 |
| `unit_tests_20261119.txt` | `./run_tests.sh` | 164 项通过 / 1 skip |

## 运行

```bash
# 全量（48 用例，重复 100 次）
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/bench_algorithms.py

# 冒烟
/opt/ryu-venv/bin/python /home/lab/project3/benchmarks/bench_algorithms.py --quick
```

每个用例由父进程 `subprocess.run(timeout=30)` 隔离；worker 只输出一行
JSON，不使用 Ryu 事件循环。

## 本次结果

- 100 节点最差 p95：grid/dense/custom **3.262ms**；
- 100 节点超过 50ms 的用例：0；
- 200 节点最差 p95：custom 3.839ms；全部 <4ms；
- RSS 约 17.6–22.4MB；
- MST 冷重算 0.2–2.2ms（视规模/密度）。

```text
$ ./run_tests.sh
Ran 164 tests
OK (skipped=1)

sha256:
adf8417884c1bf4f5fd5dfc4d9d170048e353f9da3256df7a097523b9fb74898  unit_tests_20261119.txt
f9ed12d453ff8856261983f8bfe5cf8008724b9eb43eeef0227676858bb95f16  bench_algorithms.csv
772c554303e068f3c4e89cc6f87182065a7cedbb64876542a6d8dc95025b220b  bench_algorithms.json / complexity.json
52d75bffce7516c0d40010dc365a717ace86e80eaac46302802350b00a3f9005  complexity.md
```

M8 仍为 `[~] 待验收`，等用户确认后勾选。
