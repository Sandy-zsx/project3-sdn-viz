#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从已有 results/scenarios/*.json 重算活跃链路峰值指标。

指标定义（与 sdn-viz 约定一致）：

    peak_l = max_over_samples(utilization_l)
    active_l = peak_l > 0.05%
    mean_active_link_peak_util = mean(peak_l for active_l)
    active_links = count(active_l)

数据已经是真实采集的逐链路 samples，本脚本只做聚合，不生成新流量。
"""

from __future__ import annotations

import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config  # noqa: E402
from benchmarks.experiment_compare import aggregate_link_peak_metrics  # noqa: E402

SCENARIO_DIR = os.path.join(config.RESULTS_DIR, "scenarios")


def atomic_json(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def refresh_file(path):
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    changed = False
    for strategy, item in payload.get("strategies", {}).items():
        samples = item.get("samples") or []
        if not samples or not any(sample.get("links") for sample in samples):
            continue
        summary = item.setdefault("summary", {})
        metrics = aggregate_link_peak_metrics(samples)
        if any(summary.get(key) != value for key, value in metrics.items()):
            summary.update(metrics)
            changed = True
    if changed:
        atomic_json(path, payload)
    return payload, changed


def main(argv=None):
    if not os.path.isdir(SCENARIO_DIR):
        print("场景目录不存在：%s" % SCENARIO_DIR, file=sys.stderr)
        return 2
    index_path = os.path.join(SCENARIO_DIR, "index.json")
    try:
        with open(index_path, "r", encoding="utf-8") as handle:
            index = json.load(handle)
    except (OSError, ValueError):
        index = {"ok": True, "scenarios": []}
    entries = {entry["id"]: entry for entry in index.get("scenarios", [])}

    changed_files = 0
    for name in sorted(os.listdir(SCENARIO_DIR)):
        if not name.endswith(".json") or name == "index.json":
            continue
        path = os.path.join(SCENARIO_DIR, name)
        try:
            payload, changed = refresh_file(path)
        except (OSError, ValueError) as exc:
            print("跳过 %s：%s" % (name, exc), file=sys.stderr)
            continue
        if changed:
            changed_files += 1
            print("updated %s" % name)
        scenario_id = payload.get("id")
        if scenario_id:
            entry = entries.setdefault(scenario_id, {"id": scenario_id})
            entry.update({
                "id": scenario_id,
                "name": payload.get("name", scenario_id),
                "topology": payload.get("topology"),
                "profile": payload.get("profile"),
                "trace_hash": payload.get("trace_hash"),
                "duration_s": payload.get("duration_s"),
                "captured_at": payload.get("captured_at"),
                "strategies": sorted(payload.get("strategies", {})),
                "summary": {
                    strategy: item.get("summary", {})
                    for strategy, item in payload.get("strategies", {}).items()
                },
            })
    index = {
        "ok": True,
        "scenarios": sorted(entries.values(), key=lambda item: item["id"]),
    }
    atomic_json(index_path, index)
    print("scenario metrics refreshed: %d file(s), %d scenario(s)"
          % (changed_files, len(entries)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
