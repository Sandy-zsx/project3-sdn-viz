#!/usr/bin/env python3
"""Legacy builder for the old 4x4 limitation replay.

Uses P3 results/scenarios/heavy_4x4.json (CUSTOM run) and the bundled
p3_grid4x4 spec. The 4x4 heavy scenario is real P3 data and already has
per-link utilization samples.

2026-11-23: the showcase page now uses the CUSTOM greedy-trap analysis
(``build_custom_limitation_data.py``). This script is kept only to
regenerate the old ``grid_heavy_custom.json`` file for reference; it no
longer touches ``index.json`` so it cannot re-enable the 4x4 limitation
pointer by accident.
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = Path("/home/lab/project3/results/scenarios/heavy_4x4.json")
OUT = ROOT / "static" / "data" / "p3_showcase"
SPEC = OUT / "specs" / "p3_grid4x4.json"
STRATEGY = "custom"


def pair(a, b):
    a, b = str(a), str(b)
    return a + "|" + b if a <= b else b + "|" + a


def main():
    data = json.loads(SCENARIO.read_text(encoding="utf-8"))
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    strat = (data.get("strategies") or {}).get(STRATEGY) or {}
    samples = []
    for sample in strat.get("samples") or []:
        links = {}
        for raw, value in (sample.get("links") or {}).items():
            parts = str(raw).split("-")
            if len(parts) != 2:
                continue
            links[pair(parts[0], parts[1])] = float(value)
        samples.append({
            "t": sample.get("t"),
            "max_util": sample.get("max_util"),
            "avg_util": sample.get("avg_util"),
            "active_flows": sample.get("active_flows"),
            "links": links,
        })
    # Highest peak link over all samples.
    peak = {}
    for s in samples:
        for key, value in s["links"].items():
            if value > peak.get(key, -1):
                peak[key] = value
    bottleneck = None
    if peak:
        key = max(peak, key=peak.get)
        a, b = key.split("|")
        bottleneck = {"a": a, "b": b, "peak_util": peak[key]}
    payload = {
        "version": 1,
        "id": "grid_heavy_custom",
        "source": "P3 results/scenarios/heavy_4x4.json",
        "notice": "历史采集数据回放 · 非实时",
        "topology_id": "p3_grid4x4",
        "topology_name": spec.get("name"),
        "spec": spec,
        "topology_signature": next(
            t["signature"] for t in json.loads(INDEX.read_text(encoding="utf-8"))["topologies"]
            if t["id"] == "p3_grid4x4"),
        "strategy": STRATEGY,
        "label": "P3 4×4 重载 · CUSTOM",
        "captured_at": data.get("captured_at"),
        "duration_s": data.get("duration_s"),
        "sample_interval_s": 0.87,
        "samples": samples,
        "summary": {
            k: v for k, v in (strat.get("summary") or {}).items()
            if k not in ("csv", "trace", "log", "svg")
        },
        "bottleneck": bottleneck,
    }
    target = OUT / "limitation" / "grid_heavy_custom.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    os.replace(tmp, target)

    print("wrote", target)
    print("legacy file only; index.json was not modified")


if __name__ == "__main__":
    main()
