#!/usr/bin/env bash
# Project 3 测试入口。
#
#   ./run_tests.sh                 # 单元测试：tests/test_*.py
#   ./run_tests.sh integration     # 现场测试：tests/itest_*.py（需要 root/Mininet）
#   ./run_tests.sh all             # 两者都跑
#
# 约定：单元测试文件名 test_*.py；需要真机/root 的测试用 itest_*.py，
# 这样默认的单元测试不会误触 Mininet。
set -u

cd "$(dirname "$0")" || exit 1

# 控制器测试需要 ryu；默认用项目统一的 venv，缺失时退回 python3。
if [ -n "${PYTHON:-}" ]; then
    PYTHON_BIN="$PYTHON"
elif [ -x /opt/ryu-venv/bin/python ]; then
    PYTHON_BIN=/opt/ryu-venv/bin/python
else
    PYTHON_BIN=python3
fi
MODE="${1:-unit}"

run_pattern() {
    local label="$1"
    local pattern="$2"
    echo "== ${label} (${pattern}) =="
    "$PYTHON_BIN" -m unittest discover -s tests -t . -p "$pattern" -v
}

status=0
case "$MODE" in
    unit)
        run_pattern "unit" "test_*.py" || status=$?
        ;;
    integration)
        run_pattern "integration" "itest_*.py" || status=$?
        ;;
    all)
        run_pattern "unit" "test_*.py" || status=$?
        run_pattern "integration" "itest_*.py" || status=$?
        ;;
    *)
        echo "用法: $0 [unit|integration|all]" >&2
        exit 2
        ;;
esac

if [ "$status" -eq 0 ]; then
    echo "== 测试通过 =="
else
    echo "== 测试失败 (exit ${status}) ==" >&2
fi
exit "$status"
