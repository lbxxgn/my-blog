#!/usr/bin/env bash
# 同步或校验浏览器扩展共享代码
#
# extensions/browser/ 是共享代码的权威来源（popup/content/background 全部 JS/CSS/HTML），
# extensions/safari/ 仅保留自己的 manifest.json、icons 与 README。
#
# 用法：
#   ./scripts/sync-extensions.sh          # 将权威源复制到 Safari 目录
#   ./scripts/sync-extensions.sh --check  # 只检查是否一致，不修改任何文件（供 CI / make check）
set -euo pipefail

MODE="sync"
case "${1:-}" in
    "") ;;
    --check) MODE="check" ;;
    *)
        echo "用法: $0 [--check]" >&2
        exit 2
        ;;
esac
if [ "${2:-}" != "" ]; then
    echo "用法: $0 [--check]" >&2
    exit 2
fi

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$PROJECT_ROOT/extensions/browser"
DST="$PROJECT_ROOT/extensions/safari"

SHARED_FILES=(
    background/api-client.js
    background/auth-manager.js
    background/service-worker.js
    content/content-bundle.js
    content/content.css
    content/content.js
    content/selector.js
    content/toolbar.js
    popup/popup.css
    popup/popup.html
    popup/popup.js
)

mismatches=0
for f in "${SHARED_FILES[@]}"; do
    if [ ! -f "$SRC/$f" ]; then
        echo "❌ 源文件不存在: $SRC/$f" >&2
        exit 1
    fi
    if [ "$MODE" = "check" ]; then
        if [ ! -f "$DST/$f" ] || ! cmp -s "$SRC/$f" "$DST/$f"; then
            echo "❌ 与 browser 权威源不一致: extensions/safari/$f" >&2
            mismatches=$((mismatches + 1))
        fi
    else
        cp "$SRC/$f" "$DST/$f"
        echo "✓ $f"
    fi
done

if [ "$MODE" = "check" ]; then
    if [ "$mismatches" -ne 0 ]; then
        echo "❌ 共 $mismatches 个扩展共享文件未同步；请先运行 ./scripts/sync-extensions.sh" >&2
        exit 1
    fi
    echo "✅ 扩展共享代码一致（${#SHARED_FILES[@]} 个文件，未修改工作区）"
else
    echo ""
    echo "✅ 已同步 ${#SHARED_FILES[@]} 个共享文件到 extensions/safari/"
fi
