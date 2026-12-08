#!/usr/bin/env bash
# 启动 Mininet + 流量引擎（root）。**不执行 mn -c**：那会杀掉已启动的 Ryu。
# 前置：另开终端运行 scripts/start_controller.sh。
#
#   ./scripts/start_topology.sh                 # small，--no-cli
#   ./scripts/start_topology.sh --profile large
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PYTHON:-/opt/ryu-venv/bin/python}"
BASE="${CONTROLLER_BASE:-http://127.0.0.1:8080}"
PROFILE="small"
TOPOLOGY="grid"
LOG_DIR="$ROOT/results/logs"
LOG="$LOG_DIR/topology_$(date +%Y%m%d_%H%M%S).log"

while [ $# -gt 0 ]; do
    case "$1" in
        --profile)
            PROFILE="${2:-}"
            shift 2
            ;;
        --profile=*)
            PROFILE="${1#*=}"
            shift
            ;;
        --topology)
            TOPOLOGY="${2:-}"
            shift 2
            ;;
        --topology=*)
            TOPOLOGY="${1#*=}"
            shift
            ;;
        -h|--help)
            echo "用法: $0 [--profile small|large|wide] [--topology grid|dumbbell]"
            exit 0
            ;;
        *)
            echo "未知参数: $1" >&2
            exit 2
            ;;
    esac
done

case "$PROFILE" in
    small|large|wide) ;;
    *)
        echo "profile 必须是 small/large/wide，收到: $PROFILE" >&2
        exit 2
        ;;
esac
case "$TOPOLOGY" in
    grid|dumbbell) ;;
    *)
        echo "topology 必须是 grid/dumbbell，收到: $TOPOLOGY" >&2
        exit 2
        ;;
esac

mkdir -p "$LOG_DIR"

# 等控制器 HTTP 服务可用（不是等拓扑 ready；拓扑要 Mininet 启动后才会 ready）。
echo "[start_topology] 等待控制器 $BASE ..."
for _ in $(seq 1 40); do
    if curl -s --max-time 2 "$BASE/api/health" \
        | "$PY" -c 'import json,sys; d=json.load(sys.stdin); assert d.get("controller")=="project3"' \
        >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
if ! curl -s --max-time 2 "$BASE/api/health" \
    | "$PY" -c 'import json,sys; d=json.load(sys.stdin); assert d.get("controller")=="project3"' \
    >/dev/null 2>&1; then
    echo "控制器未就绪。先在另一个终端运行：" >&2
    echo "  $ROOT/scripts/start_controller.sh" >&2
    exit 3
fi

if pgrep -f "topo/run_project3.py" >/dev/null 2>&1; then
    echo "已有 run_project3.py 在运行；先停止旧的 Mininet 再启动。" >&2
    exit 2
fi

echo "[start_topology] profile=$PROFILE topology=$TOPOLOGY，日志: $LOG"
CMD=(env PYTHONPATH=/usr/lib/python3/dist-packages "$PY"
     "$ROOT/topo/run_project3.py" --profile "$PROFILE"
     --topology "$TOPOLOGY" --no-cli)
if [ "$(id -u)" -eq 0 ]; then
    "${CMD[@]}" 2>&1 | tee -a "$LOG"
else
    sudo "${CMD[@]}" 2>&1 | tee -a "$LOG"
fi
