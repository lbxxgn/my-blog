#!/bin/bash
#
# 图片优化「按宽度分档」上线脚本
#
# 做三件事：
#   1. 按新的分档规则重新生成历史优化图（竖图不再被压窄）
#   2. 重启服务，让新规则和图片尺寸缓存同时生效
#   3. 校验：再跑一次检查应无待更新项，站点能正常响应
#
# 用法：
#   ./scripts/deploy_image_optimization.sh              # 全流程（含备份）
#   ./scripts/deploy_image_optimization.sh --dry-run    # 只看要处理多少条
#   ./scripts/deploy_image_optimization.sh --limit 200  # 每批处理条数（默认 200）
#   ./scripts/deploy_image_optimization.sh --pull       # 先 git pull --ff-only
#   ./scripts/deploy_image_optimization.sh --no-restart # 只重生成图片，不重启
#   ./scripts/deploy_image_optimization.sh --no-backup  # 跳过数据库备份
#
# 说明：
#   - 只覆盖 static/uploads/optimized/ 下的派生图片，原图不动，可重复执行。
#   - 服务名默认 simple-blog，可用 SERVICE_NAME=xxx 覆盖。
#   - 监听地址/端口默认 127.0.0.1:5001，可用 BIND/PORT 覆盖。
#

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR"

PYTHON="${PYTHON:-python3}"
if [ -x "$PROJECT_DIR/.venv/bin/python" ]; then
    PYTHON="$PROJECT_DIR/.venv/bin/python"
fi

SERVICE_NAME="${SERVICE_NAME:-simple-blog}"
BIND="${BIND:-127.0.0.1}"
PORT="${PORT:-5001}"

LIMIT=200
DO_DRY_RUN=0
DO_BACKUP=1
DO_RESTART=1
DO_PULL=0

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DO_DRY_RUN=1 ;;
        --no-backup) DO_BACKUP=0 ;;
        --no-restart) DO_RESTART=0 ;;
        --pull) DO_PULL=1 ;;
        --limit)
            shift
            LIMIT="${1:-}"
            if ! [[ "$LIMIT" =~ ^[0-9]+$ ]] || [ "$LIMIT" -lt 1 ]; then
                echo -e "${RED}--limit 需要一个正整数${NC}" >&2
                exit 2
            fi
            ;;
        -h|--help)
            awk 'NR > 1 { if ($0 !~ /^#/) exit; sub(/^# ?/, ""); print }' "${BASH_SOURCE[0]}"
            exit 0
            ;;
        *)
            echo -e "${RED}未知参数: $1${NC}" >&2
            exit 2
            ;;
    esac
    shift
done

echo -e "${BLUE}======================================${NC}"
echo -e "${BLUE}  图片优化分档上线${NC}"
echo -e "${BLUE}======================================${NC}"
echo -e "项目目录: ${PROJECT_DIR}"
echo -e "Python:   ${PYTHON}"
echo ""

step() { echo -e "\n${BLUE}[$1/$2]${NC} $3"; }
ok()   { echo -e "${GREEN}  ✓${NC} $1"; }
warn() { echo -e "${YELLOW}  !${NC} $1"; }
fail() { echo -e "${RED}  ✗${NC} $1"; }

# ---------- 1. 预检 ----------
step 1 6 "预检"
[ -f "$PROJECT_DIR/scripts/regenerate_optimized_images.py" ] || {
    fail "缺少 scripts/regenerate_optimized_images.py，请先更新代码"
    exit 1
}
[ -x "$PYTHON" ] || command -v "$PYTHON" >/dev/null 2>&1 || {
    fail "找不到可用的 Python: $PYTHON"
    exit 1
}
ok "脚本与 Python 就绪"

if [ "$DO_PULL" = "1" ]; then
    if git -C "$PROJECT_DIR" rev-parse --git-dir >/dev/null 2>&1; then
        echo "  执行 git pull --ff-only"
        git -C "$PROJECT_DIR" pull --ff-only || {
            fail "git pull 失败（可能有本地改动或分叉），请手动处理"
            exit 1
        }
        ok "代码已更新到 $(git -C "$PROJECT_DIR" rev-parse --short HEAD)"
    else
        warn "不是 git 仓库，跳过 --pull"
    fi
fi

if git -C "$PROJECT_DIR" rev-parse --git-dir >/dev/null 2>&1; then
    if [ -n "$(git -C "$PROJECT_DIR" status --porcelain)" ]; then
        warn "工作区有未提交改动，继续执行（脚本只动优化图与尺寸字段）"
    fi
fi

# ---------- 2. 备份 ----------
step 2 6 "数据库备份"
if [ "$DO_DRY_RUN" = "1" ]; then
    warn "dry-run 模式，跳过备份"
elif [ "$DO_BACKUP" = "0" ]; then
    warn "按参数跳过备份"
elif [ -x "$PROJECT_DIR/scripts/backup.sh" ]; then
    if PYTHON="$PYTHON" "$PROJECT_DIR/scripts/backup.sh"; then
        ok "备份完成（backups/）"
    else
        fail "备份失败，先解决备份问题再上线"
        exit 1
    fi
else
    warn "未找到 scripts/backup.sh，跳过备份"
fi

# ---------- 3. 统计 ----------
step 3 6 "扫描待更新记录"
SCAN_OUT="$("$PYTHON" scripts/regenerate_optimized_images.py --dry-run 2>&1)" || {
    echo "$SCAN_OUT"
    fail "扫描失败"
    exit 1
}
PENDING="$(printf '%s\n' "$SCAN_OUT" | sed -n 's/.*需要更新 \([0-9][0-9]*\) 条.*/\1/p' | tail -1)"
PENDING="${PENDING:-0}"
if [ "$PENDING" = "0" ]; then
    ok "没有待更新的记录（已是最新）"
else
    ok "需要重生成 ${PENDING} 条"
fi

if [ "$DO_DRY_RUN" = "1" ]; then
    echo ""
    echo -e "${YELLOW}dry-run 结束，未写入任何文件、未重启服务${NC}"
    exit 0
fi

# ---------- 4. 重生成 ----------
step 4 6 "分批重生成优化图（每批 ${LIMIT} 条）"
TOTAL_UPDATED=0
ROUND=0
if [ "$PENDING" = "0" ]; then
    echo "  没有待更新记录，跳过"
else
    while :; do
        ROUND=$((ROUND + 1))
        echo "  --- 第 ${ROUND} 批 ---"
        OUT="$("$PYTHON" scripts/regenerate_optimized_images.py --limit "$LIMIT" 2>&1)" || {
            echo "$OUT"
            fail "第 ${ROUND} 批失败"
            exit 1
        }
        UPDATED="$(printf '%s\n' "$OUT" | sed -n 's/.*实际更新 \([0-9][0-9]*\) 条.*/\1/p' | tail -1)"
        UPDATED="${UPDATED:-0}"
        echo "  本批更新 ${UPDATED} 条"
        TOTAL_UPDATED=$((TOTAL_UPDATED + UPDATED))
        # 本批没跑满，说明后面没有待处理项了（失败的由第 6 步校验兜底）
        if [ "$UPDATED" -lt "$LIMIT" ]; then
            break
        fi
    done
    ok "共重生成 ${TOTAL_UPDATED} 条记录"
fi

# ---------- 5. 重启服务 ----------
step 5 6 "重启服务"
if [ "$DO_RESTART" = "0" ]; then
    warn "按参数跳过重启；请手动重启，否则图片尺寸缓存仍是旧的"
elif command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet "$SERVICE_NAME" 2>/dev/null; then
    sudo systemctl restart "$SERVICE_NAME" || {
        fail "重启失败，请手动执行: sudo systemctl restart ${SERVICE_NAME}"
        exit 1
    }
    ok "已重启 ${SERVICE_NAME}"
elif curl -sS -o /dev/null --max-time 3 "http://${BIND}:${PORT}/" 2>/dev/null; then
    warn "检测到 ${BIND}:${PORT} 有服务在跑，但不是 systemd 的 ${SERVICE_NAME}"
    warn "请手动重启开发服务器，否则图片尺寸缓存（1 小时）会让旧尺寸继续生效"
else
    warn "未检测到运行中的服务，跳过重启（下次启动即生效）"
fi

# ---------- 6. 校验 ----------
step 6 6 "校验"
VERIFY_OUT="$("$PYTHON" scripts/regenerate_optimized_images.py --dry-run 2>&1)" || {
    echo "$VERIFY_OUT"
    fail "校验执行失败"
    exit 1
}
LEFT="$(printf '%s\n' "$VERIFY_OUT" | sed -n 's/.*需要更新 \([0-9][0-9]*\) 条.*/\1/p' | tail -1)"
LEFT="${LEFT:-0}"
if [ "$LEFT" = "0" ]; then
    ok "所有优化图尺寸符合新规则"
else
    fail "仍有 ${LEFT} 条不符合新规则（可加 --all 重试，或看 --dry-run 输出定位）"
    exit 1
fi

SKIPPED="$(printf '%s\n' "$VERIFY_OUT" | sed -n 's/.*跳过 \([0-9][0-9]*\) 条.*/\1/p' | tail -1)"
if [ -n "$SKIPPED" ] && [ "$SKIPPED" != "0" ]; then
    warn "${SKIPPED} 条记录的原图缺失或损坏，这些图片保持旧尺寸（不影响站点运行）"
fi

HTTP_CODE="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 10 "http://${BIND}:${PORT}/" 2>/dev/null || true)"
case "$HTTP_CODE" in
    200) ok "站点响应正常（200）" ;;
    000|"") warn "无法连接 http://${BIND}:${PORT}/，请在浏览器确认站点是否已恢复" ;;
    *) warn "站点返回 ${HTTP_CODE}，请检查服务日志" ;;
esac

echo ""
echo -e "${GREEN}======================================${NC}"
echo -e "${GREEN}  上线完成${NC}"
echo -e "${GREEN}======================================${NC}"
echo "说明: 原图未改动，本次只覆盖 static/uploads/optimized/ 下的派生图片；"
echo "      如需退回旧行为，回滚代码提交并重启即可（派生图保持新尺寸，直到下次重生成）。"
