#!/usr/bin/env bash
# 全量回归：Python 单测 + 前端 JS 语法检查。
set -euo pipefail
cd "$(dirname "$0")"

PYTHONPATH=/usr/lib/python3/dist-packages \
  .venv/bin/python -m unittest discover -s tests

for f in static/js/*.js; do
  node --check "$f"
done

echo "全部测试与 JS 语法检查通过"
