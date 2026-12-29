#!/usr/bin/env bash
# Browser Extension Test Setup Script
# 可从任意工作目录运行：脚本通过自身路径定位扩展目录与项目根目录。

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

echo "================================"
echo "Browser Extension Test Setup"
echo "================================"
echo ""

failures=0

echo "📁 Step 1: Verifying icon files..."
if [ -f "$SCRIPT_DIR/icons/icon16.png" ] && [ -f "$SCRIPT_DIR/icons/icon48.png" ] && [ -f "$SCRIPT_DIR/icons/icon128.png" ]; then
    echo "✅ All icon files present"
else
    echo "❌ Missing icon files"
    failures=$((failures + 1))
fi

echo ""
echo "📄 Step 2: Verifying manifest.json..."
if [ -f "$SCRIPT_DIR/manifest.json" ] && grep -q '"manifest_version"[[:space:]]*:[[:space:]]*3' "$SCRIPT_DIR/manifest.json"; then
    echo "✅ Manifest V3 detected"
else
    echo "❌ Invalid or missing manifest.json"
    failures=$((failures + 1))
fi

echo ""
echo "📂 Step 3: Checking required files..."
required_files=(
    "manifest.json"
    "background/service-worker.js"
    "background/api-client.js"
    "content/content.js"
    "content/selector.js"
    "content/toolbar.js"
    "popup/popup.html"
    "popup/popup.js"
)

for file in "${required_files[@]}"; do
    if [ -f "$SCRIPT_DIR/$file" ]; then
        echo "  ✅ $file"
    else
        echo "  ❌ $file (MISSING)"
        failures=$((failures + 1))
    fi
done

if [ "$failures" -ne 0 ]; then
    echo ""
    echo "❌ Extension files check failed with $failures error(s)"
    exit 1
fi

echo ""
echo "🔧 Step 4: Checking backend server..."
if command -v curl >/dev/null 2>&1 && curl -fsS --max-time 3 http://localhost:5001/ > /dev/null 2>&1; then
    echo "✅ Backend server is running on http://localhost:5001"
else
    echo "⚠️  Backend server not detected"
    echo "   Start it with: cd \"$PROJECT_ROOT\" && python3 backend/app.py"
fi

echo ""
echo "================================"
echo "✅ Extension files are ready to test!"
echo "================================"
echo ""
echo "Next Steps:"
echo ""
echo "1. Open Chrome and go to: chrome://extensions/"
echo "2. Enable 'Developer mode' (top right toggle)"
echo "3. Click 'Load unpacked' and select: $SCRIPT_DIR"
echo ""
echo "Don't forget to:"
echo "- Start the backend server from the project root:"
echo "  cd \"$PROJECT_ROOT\" && python3 backend/app.py"
echo "- Generate an API key from anywhere:"
echo "  python3 \"$PROJECT_ROOT/extensions/browser/generate-api-key.py\" --username <your-username>"
echo "- Or use Flask CLI: flask --app backend.app generate-api-key --username <your-username>"
echo "- For a manual selection test page (serve repo root over HTTP first):"
echo "  $PROJECT_ROOT/tests/visual/extension-test.html"
echo "- Read detailed testing steps: $SCRIPT_DIR/TESTING.md"

exit 0
