#!/usr/bin/env bash
# 启动 Ryu 控制器（非 root）。默认先执行 sudo mn -c 清理旧 Mininet；
# 这一步会 killall ryu-manager，所以必须在启动 Ryu 之前做。
#
#   ./scripts/start_controller.sh              # 清理 + 启动
#   ./scripts/start_controller.sh --no-clean   # 不清理（调试/重启控制器）
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RYU_MANAGER="${RYU_MANAGER:-/opt/ryu-venv/bin/ryu-manager}"
LOG_DIR="$ROOT/results/logs"
LOG="$LOG_DIR/controller_$(date +%Y%m%d_%H%M%S).log"
CLEAN=1

for arg in "$@"; do
    case "$arg" in
        --no-clean) CLEAN=0 ;;
        -h|--help)
            echo "用法: $0 [--no-clean]"
            exit 0
            ;;
        *)
            echo "未知参数: $arg" >&2
            exit 2
            ;;
    esac
done

mkdir -p "$LOG_DIR"

if pgrep -f "ryu-manager.*project3_controller.py" >/dev/null 2>&1; then
    echo "已有 Project 3 的 ryu-manager 在运行；先停掉它再启动。" >&2
    exit 2
fi
if curl -s --max-time 2 http://127.0.0.1:8080/api/health >/dev/null 2>&1; then
    echo "8080 已有控制器在响应；请先确认并停止旧进程。" >&2
    exit 2
fi

if [ "$CLEAN" -eq 1 ]; then
    echo "[start_controller] 清理旧 Mininet（sudo mn -c）..."
    sudo mn -c 2>&1 | tee -a "$LOG"
fi

echo "[start_controller] 日志: $LOG"
echo "[start_controller] REST: http://127.0.0.1:8080"
"$RYU_MANAGER" --observe-links \
    ryu.app.ofctl_rest "$ROOT/ryu_app/project3_controller.py" \
    2>&1 | tee -a "$LOG"
