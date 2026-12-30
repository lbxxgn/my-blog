#!/bin/bash
###############################################################################
# Simple Blog 通用升级脚本
#
# 在本地代码已更新（如 git pull / 解压新版本）后执行，按顺序完成：
# 1. 在线一致性备份 SQLite（含 WAL 未 checkpoint 数据）与上传文件
# 2. 安装依赖、执行版本化数据库迁移、构建前端
# 3. 通过 systemd（或本应用 gunicorn 进程）重启并做健康检查
#
# 注意：本脚本不会执行 git pull；停止进程时只清理本项目的残留进程，
#       绝不盲目强杀其他占用端口的无关进程。
#
# 使用方法:
#   ./scripts/upgrade.sh
#
###############################################################################

set -e  # 遇到错误立即退出

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 项目根目录（脚本在 scripts/ 子目录时取上一级，兼容被复制到根目录的情况）
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$(basename "$SCRIPT_DIR")" = "scripts" ]; then
    PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
else
    PROJECT_ROOT="$SCRIPT_DIR"
fi
cd "$PROJECT_ROOT"

# 加载 .env 环境变量（若存在），ADMIN_PASSWORD / DATABASE_URL 等以 .env 为准
if [ -f "$PROJECT_ROOT/.env" ]; then
    set -a
    . "$PROJECT_ROOT/.env"
    set +a
fi

# 应用监听端口：统一读取 PORT（或显式 APP_PORT 覆盖），默认 5001
APP_PORT="${APP_PORT:-${PORT:-5001}}"
export APP_PORT

# 备份目录
BACKUP_DIR="$PROJECT_ROOT/backups/upgrade_$(date +%Y%m%d_%H%M%S)"
LOG_FILE="$BACKUP_DIR/upgrade.log"

# 日志函数
log() {
    echo -e "${GREEN}[$(date '+%Y-%m-%d %H:%M:%S')]${NC} $1"
    [ -f "$LOG_FILE" ] && echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG_FILE"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
    [ -f "$LOG_FILE" ] && echo "[ERROR] $1" >> "$LOG_FILE"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
    [ -f "$LOG_FILE" ] && echo "[WARNING] $1" >> "$LOG_FILE"
}

log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
    [ -f "$LOG_FILE" ] && echo "[INFO] $1" >> "$LOG_FILE"
}

# 创建备份目录
create_backup_dir() {
    log "创建备份目录: $BACKUP_DIR"
    mkdir -p "$BACKUP_DIR"
}

# 每次升级都会整份复制 uploads，历史 upgrade_* 目录只进不出会快速吃满磁盘；
# 默认只保留最新 5 个（可用 UPGRADE_BACKUP_RETENTION 覆盖，最少 1 个），当前 BACKUP_DIR 永不删除。
cleanup_old_upgrade_backups() {
    local keep="${UPGRADE_BACKUP_RETENTION:-5}"
    if ! [[ "$keep" =~ ^[0-9]+$ ]] || [ "$keep" -lt 1 ]; then
        keep=5
    fi
    local idx=0 dir
    while IFS= read -r dir; do
        idx=$((idx + 1))
        if [ "$idx" -le "$keep" ]; then
            continue
        fi
        case "$dir" in
            "$PROJECT_ROOT"/backups/upgrade_*)
                if [ -d "$dir" ] && [ "$dir" != "$BACKUP_DIR" ]; then
                    if rm -rf -- "$dir"; then
                        log "清理旧升级备份目录: $(basename "$dir")"
                    else
                        log_warning "清理旧升级备份失败: $dir"
                    fi
                fi
                ;;
        esac
    done < <(ls -1dt "$PROJECT_ROOT"/backups/upgrade_* 2>/dev/null)
    return 0
}

# 检查环境
check_environment() {
    log "检查运行环境..."

    # 检查Python版本
    if ! command -v python3 &> /dev/null; then
        log_error "Python 3 未安装"
        exit 1
    fi

    python_version=$(python3 --version | awk '{print $2}')
    log_info "Python版本: $python_version"

    # 检查虚拟环境
    if [ ! -d "$PROJECT_ROOT/.venv" ]; then
        log_warning "虚拟环境不存在，将创建新的虚拟环境"
        python3 -m venv .venv
        log "虚拟环境创建完成"
    fi

    # 激活虚拟环境
    source .venv/bin/activate

    # 检查pip
    if ! command -v pip &> /dev/null; then
        log_error "pip 未安装"
        exit 1
    fi

    log "环境检查完成 ✓"
}

# 备份数据库（使用 SQLite 在线 backup API，保证 WAL 模式下已提交数据完整一致）
backup_database() {
    log "备份数据库..."

    local py_bin="${PYTHON_BIN:-}"
    if [ -z "$py_bin" ]; then
        if [ -x "$PROJECT_ROOT/.venv/bin/python" ]; then
            py_bin="$PROJECT_ROOT/.venv/bin/python"
        else
            py_bin="$(command -v python3 || true)"
        fi
    fi
    if [ -z "$py_bin" ] || [ ! -x "$py_bin" ]; then
        log_error "未找到可用的 Python 解释器，无法安全备份数据库"
        return 1
    fi

    mkdir -p "$BACKUP_DIR"
    if SRC_DB_URL="${DATABASE_URL:-sqlite:///db/simple_blog.db}" DST_DB="$BACKUP_DIR/simple_blog.db" PROJ_ROOT="$PROJECT_ROOT" "$py_bin" - <<'PYEOF'
import os
import sqlite3
import sys
import urllib.parse

url = os.environ['SRC_DB_URL']
if not url.startswith('sqlite:///'):
    sys.stderr.write(f'错误: 不支持自动备份非 SQLite 数据库地址: {url}\n')
    sys.exit(1)

raw_path = url[len('sqlite:///'):].split('?', 1)[0]
if raw_path.startswith('file:'):
    parsed = urllib.parse.urlparse(raw_path)
    raw_path = parsed.path
if not os.path.isabs(raw_path):
    raw_path = os.path.join(os.environ['PROJ_ROOT'], raw_path)
src_path = os.path.abspath(raw_path)
dst_path = os.environ['DST_DB']

if not os.path.isfile(src_path):
    sys.stderr.write(f'错误: 数据库文件不存在: {src_path}，已中止备份（不会无备份继续升级）\n')
    sys.exit(1)

if os.path.exists(dst_path):
    os.remove(dst_path)

try:
    # 只读 URI 打开在线库，避免干扰正在运行的服务；backup API 包含 WAL 中已提交数据
    src = sqlite3.connect(f'file:{urllib.parse.quote(src_path)}?mode=ro', uri=True, timeout=30.0)
    dst = sqlite3.connect(dst_path, timeout=30.0)
    try:
        src.backup(dst)
        dst.commit()
        row = dst.execute('PRAGMA quick_check').fetchone()
        if not row or row[0] != 'ok':
            raise RuntimeError(f'备份完整性校验失败: {row}')
        table_count = dst.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        if not table_count:
            raise RuntimeError('备份数据库为空（无任何表）')
    finally:
        dst.close()
        src.close()
except Exception as exc:
    sys.stderr.write(f'错误: 数据库一致性备份失败: {exc}\n')
    sys.exit(1)

size_mb = os.path.getsize(dst_path) / (1024 * 1024)
print(f'OK {size_mb:.2f} MB')
PYEOF
    then
        log "数据库已一致性备份到: $BACKUP_DIR/simple_blog.db"
        return 0
    else
        log_error "数据库备份失败，已中止升级（未执行任何迁移）"
        return 1
    fi
}

# 备份静态资源
backup_static_assets() {
    log "备份静态资源..."

    if [ -d "$PROJECT_ROOT/static" ]; then
        # 只备份manifest和关键文件
        [ -f "$PROJECT_ROOT/static/manifest.json" ] && \
            cp "$PROJECT_ROOT/static/manifest.json" "$BACKUP_DIR/"

        log "静态资源已备份"
    else
        log_warning "static目录不存在，跳过备份"
    fi
}

# 备份上传的文件
backup_uploads() {
    log "备份上传文件..."

    if [ -d "$PROJECT_ROOT/static/uploads" ]; then
        mkdir -p "$BACKUP_DIR/uploads"
        cp -r "$PROJECT_ROOT/static/uploads/"* "$BACKUP_DIR/uploads/" 2>/dev/null || true
        log "上传文件已备份到: $BACKUP_DIR/uploads"
    else
        log_info "uploads目录不存在，跳过备份"
    fi
}

# 安装/更新依赖
install_dependencies() {
    log "检查并安装Python依赖..."

    source .venv/bin/activate

    # 检查requirements.txt是否存在
    if [ -f "$PROJECT_ROOT/requirements.txt" ]; then
        pip install -r "$PROJECT_ROOT/requirements.txt" --quiet >> "$LOG_FILE" 2>&1
        log "依赖安装完成 ✓"
    else
        log_warning "requirements.txt 不存在"
    fi
}

# 运行数据库迁移
run_migrations() {
    log "运行数据库迁移..."

    source .venv/bin/activate
    export DATABASE_URL="${DATABASE_URL:-sqlite:///db/simple_blog.db}"

    # 版本化迁移运行器：自动应用所有未执行的迁移并记录版本
    if python3 -m backend.migrations >> "$LOG_FILE" 2>&1; then
        log "数据库迁移完成 ✓"
    else
        log_error "数据库迁移失败，请检查日志: $LOG_FILE"
        return 1
    fi
}

# 构建知识库编辑器前端（构建产物不再入库，统一走 scripts/build-frontend.sh）
build_frontend() {
    if [ ! -x "$PROJECT_ROOT/scripts/build-frontend.sh" ]; then
        log_warning "scripts/build-frontend.sh 不存在，跳过前端构建"
        return 0
    fi
    if ! command -v npm >/dev/null 2>&1; then
        log_warning "npm 不可用，跳过前端构建；请安装 Node.js 22+ 后执行: cd frontend && npm ci && npm run build"
        return 0
    fi
    log "构建前端..."
    if "$PROJECT_ROOT/scripts/build-frontend.sh" >> "$LOG_FILE" 2>&1; then
        log "前端构建完成 ✓"
    else
        log_error "前端构建失败，请检查日志: $LOG_FILE"
        return 1
    fi
}

# 生成静态资源manifest
generate_manifest() {
    log "生成静态资源manifest..."

    if [ -f "$PROJECT_ROOT/scripts/generate_manifest.py" ]; then
        source .venv/bin/activate
        python3 scripts/generate_manifest.py >> "$LOG_FILE" 2>&1
        log "manifest生成完成 ✓"
    else
        log_warning "generate_manifest.py 不存在，使用AssetVersionManager生成"

        # 使用Python代码生成
        source .venv/bin/activate
        python3 -c "
import sys
sys.path.insert(0, '.')
from backend.utils.asset_version import AssetVersionManager
manager = AssetVersionManager('static')
manager.regenerate()
print('Manifest生成完成')
" >> "$LOG_FILE" 2>&1
    fi
}

# 创建必要的目录
create_directories() {
    log "创建必要的目录..."

    mkdir -p static/uploads/optimized
    mkdir -p db

    log "目录创建完成 ✓"
}

# 检测是否存在 systemd 单元文件（不要求当前处于 active 状态）
has_systemd_unit() {
    local service_name="${1:-${SERVICE_NAME:-simple-blog}}"
    command -v systemctl > /dev/null 2>&1 && systemctl cat "${service_name}.service" > /dev/null 2>&1
}

# 判断某个 PID 是否是本项目的应用服务进程（避免误杀端口上的无关进程）
is_project_server_pid() {
    local pid="$1"
    [ -n "$pid" ] || return 1
    [ "$pid" = "$$" ] && return 1
    kill -0 "$pid" 2>/dev/null || return 1
    local stat_str
    stat_str=$(ps -o stat= -p "$pid" 2>/dev/null || true)
    case "$stat_str" in Z*) return 1 ;; esac
    local args
    args=$(ps -o args= -p "$pid" 2>/dev/null || true)
    case "$args" in
        *backend/app.py*|*"backend.app:app"*) return 0 ;;
        *) return 1 ;;
    esac
}

# 仅返回占用 APP_PORT 且属于本项目的残留进程 PID 列表
find_project_port_pids() {
    command -v lsof > /dev/null 2>&1 || return 0
    local pids pid
    pids=$(lsof -ti:"${APP_PORT}" 2>/dev/null || true)
    for pid in $pids; do
        if is_project_server_pid "$pid"; then
            echo "$pid"
        fi
    done
}

# 优雅清理本项目残留进程（TERM -> KILL 兜底）；返回清理后是否已无本项目残留
cleanup_project_pids() {
    local pids="$1"
    [ -z "$pids" ] && return 0
    local pid
    for pid in $pids; do
        if is_project_server_pid "$pid"; then
            kill "$pid" 2>/dev/null || true
        fi
    done
    sleep 2
    for pid in $pids; do
        if is_project_server_pid "$pid"; then
            kill -9 "$pid" 2>/dev/null || true
        fi
    done
}

# 停止现有应用
stop_application() {
    log "停止现有应用（端口 ${APP_PORT}）..."
    local service_name="${SERVICE_NAME:-simple-blog}"

    if has_systemd_unit "$service_name"; then
        # 必须走 systemctl stop，不能直接 kill -9 服务进程（否则 Restart=always 会立即拉起）
        if ! systemctl stop "$service_name"; then
            log_error "systemctl stop $service_name 失败，中止升级"
            return 1
        fi

        local project_pids
        project_pids=$(find_project_port_pids)
        if [ -n "$project_pids" ]; then
            log_warning "清理本项目残留的游离进程: $(echo $project_pids | tr '\n' ' ')"
            cleanup_project_pids "$project_pids"
        fi

        # 若仍有本项目进程占用端口，报错中止；绝不杀非本项目的进程
        local remaining_project
        remaining_project=$(find_project_port_pids)
        if [ -n "$remaining_project" ]; then
            log_error "本项目残留进程未能停止（PID: $(echo $remaining_project | tr '\n' ' ')），中止升级"
            return 1
        fi

        log "应用已停止（systemd 托管）✓"
        return 0
    fi

    local non_systemd_pids
    non_systemd_pids=$(find_project_port_pids)
    if [ -n "$non_systemd_pids" ]; then
        cleanup_project_pids "$non_systemd_pids"
        local left_pids
        left_pids=$(find_project_port_pids)
        if [ -n "$left_pids" ]; then
            log_error "本项目应用进程未能停止，中止升级"
            return 1
        fi
        log "应用已停止 ✓"
    else
        log_info "端口 ${APP_PORT} 上没有本项目的运行进程"
    fi
    return 0
}

# 启动应用
start_application() {
    log "启动应用..."

    local venv_dir="${VENV_DIR:-$PROJECT_ROOT/.venv}"
    if [ -f "$venv_dir/bin/activate" ]; then
        source "$venv_dir/bin/activate"
    fi
    export DATABASE_URL="${DATABASE_URL:-sqlite:///db/simple_blog.db}"

    local service_name="${SERVICE_NAME:-simple-blog}"
    if has_systemd_unit "$service_name"; then
        # reset-failed 清除 StartLimitBurst 锁定，避免此前启动失败后直接 restart 被拒绝
        systemctl reset-failed "$service_name" > /dev/null 2>&1 || true
        systemctl restart "$service_name"
        APP_PID="systemd:$service_name"

        local waited=0
        while [ "$waited" -lt 30 ]; do
            if systemctl is-active --quiet "$service_name" && \
               curl -sf -o /dev/null "http://127.0.0.1:${APP_PORT}/healthz" 2>/dev/null; then
                log "systemd 服务已重启 ($service_name) ✓"
                return 0
            fi
            sleep 1
            waited=$((waited + 1))
        done

        log_error "systemd 服务启动失败或未通过健康检查: $service_name（端口 ${APP_PORT}）"
        journalctl -u "$service_name" -n 30 --no-pager >> "$LOG_FILE" 2>&1 || true
        return 1
    fi

    # 仅在没有 systemd 单元的环境才直接拉起生产 gunicorn 进程（日志写入项目目录而非 /tmp）
    export ADMIN_USERNAME="${ADMIN_USERNAME:-admin}"
    local app_log="$PROJECT_ROOT/logs/app.log"
    mkdir -p "$PROJECT_ROOT/logs"

    local gunicorn_bin="${GUNICORN_BIN:-}"
    if [ -z "$gunicorn_bin" ]; then
        if [ -x "$venv_dir/bin/gunicorn" ]; then
            gunicorn_bin="$venv_dir/bin/gunicorn"
        else
            # 支持未使用项目内 .venv、依赖装在系统 Python 或外部虚拟环境的部署
            gunicorn_bin="$(command -v gunicorn || true)"
        fi
    fi
    if [ -z "$gunicorn_bin" ] || [ ! -x "$gunicorn_bin" ]; then
        log_error "未找到可执行的 gunicorn，无法启动生产进程，请先安装依赖（pip install -r requirements.txt）或配置 systemd 服务"
        return 1
    fi

    nohup "$gunicorn_bin" --chdir "$PROJECT_ROOT" --workers 1 --worker-class gthread --threads "${GUNICORN_THREADS:-32}" \
        --bind "127.0.0.1:${APP_PORT}" --timeout 300 --graceful-timeout 60 \
        backend.app:app >> "$app_log" 2>&1 &
    APP_PID=$!

    local waited=0
    while [ "$waited" -lt 30 ]; do
        if curl -sf -o /dev/null "http://127.0.0.1:${APP_PORT}/healthz" 2>/dev/null; then
            log "应用 gunicorn 启动成功 (PID: $APP_PID，端口 ${APP_PORT}) ✓"
            echo "$APP_PID" > "$BACKUP_DIR/app.pid"
            return 0
        fi
        sleep 1
        waited=$((waited + 1))
    done

    log_error "应用启动后健康检查失败，请检查日志: $app_log"
    return 1
}

# 验证升级
verify_upgrade() {
    log "验证升级结果..."

    local errors=0

    # 1. 检查应用是否运行（systemd 模式下要求本服务 active，避免游离进程占着端口被误判正常）
    if has_systemd_unit; then
        if systemctl is-active --quiet "${SERVICE_NAME:-simple-blog}" && lsof -ti:"${APP_PORT}" > /dev/null 2>&1; then
            log_info "✓ systemd 服务运行正常，端口${APP_PORT}监听中"
        else
            log_error "systemd 服务未处于 active 或端口${APP_PORT}未监听"
            errors=$((errors + 1))
        fi
    elif ! lsof -ti:"${APP_PORT}" > /dev/null 2>&1; then
        log_error "应用未在端口${APP_PORT}运行"
        errors=$((errors + 1))
    else
        log_info "✓ 应用运行正常"
    fi

    # 2. 检查数据库表
    if [ -f .venv/bin/activate ]; then
        source .venv/bin/activate
    fi
    export DATABASE_URL="${DATABASE_URL:-sqlite:///db/simple_blog.db}"

    tables_exist=$(python3 -c "
import sys
sys.path.insert(0, '.')
from backend.models import get_db_connection
conn = get_db_connection()
cursor = conn.cursor()
cursor.execute(\"\"\"
    SELECT COUNT(*) FROM sqlite_master
    WHERE type='table' AND name IN ('drafts', 'optimized_images')
\"\"\")
count = cursor.fetchone()[0]
conn.close()
print(count)
" 2>/dev/null)

    if [ "$tables_exist" = "2" ]; then
        log_info "✓ 数据库表已创建"
    else
        log_error "数据库表未正确创建"
        errors=$((errors + 1))
    fi

    # 3. 检查manifest文件
    if [ -f "$PROJECT_ROOT/static/manifest.json" ]; then
        manifest_count=$(python3 -c "import json, sys; print(len(json.load(open(sys.argv[1]))))" "$PROJECT_ROOT/static/manifest.json" 2>/dev/null || echo "0")
        if [ "$manifest_count" -gt 0 ]; then
            log_info "✓ Manifest已生成 ($manifest_count 个资源)"
        else
            log_error "Manifest文件为空或无效"
            errors=$((errors + 1))
        fi
    else
        log_error "Manifest文件不存在"
        errors=$((errors + 1))
    fi

    # 4. 检查静态资源可访问性
    css_response=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:${APP_PORT}/static/css/style.css" 2>/dev/null || echo "000")
    if [ "$css_response" = "200" ]; then
        log_info "✓ 静态资源可访问"
    else
        log_warning "静态资源访问异常 (HTTP $css_response)"
    fi

    # 5. 检查关键文件
    local key_files=(
        "static/js/shortcuts.js"
        "static/js/draft-sync.js"
        "backend/models/draft.py"
        "backend/routes/drafts.py"
        "backend/tasks/image_optimization_task.py"
    )

    for file in "${key_files[@]}"; do
        if [ -f "$PROJECT_ROOT/$file" ]; then
            log_info "✓ $file"
        else
            log_error "✗ $file 缺失"
            errors=$((errors + 1))
        fi
    done

    # 总结
    echo ""
    log "验证完成"
    if [ $errors -eq 0 ]; then
        log "升级成功！所有检查通过 🎉"
        return 0
    else
        log_error "发现 $errors 个问题，请检查日志"
        return 1
    fi
}

# 显示升级后信息
show_post_upgrade_info() {
    local service_name="${SERVICE_NAME:-simple-blog}"
    local log_hint="tail -f $PROJECT_ROOT/logs/app.log"
    if has_systemd_unit "$service_name"; then
        log_hint="systemctl status $service_name / 查看 journalctl（或项目 logs/ 目录）"
    fi
    cat << EOF

================================================================================
                    Simple Blog 升级完成
================================================================================

📍 访问地址（端口 ${APP_PORT}）：
   - 首页:     http://127.0.0.1:${APP_PORT}/
   - 登录页:   http://127.0.0.1:${APP_PORT}/login
   - 管理后台: http://127.0.0.1:${APP_PORT}/admin

📝 本次升级备份目录：
   - $BACKUP_DIR
   - 数据库快照: $BACKUP_DIR/simple_blog.db（SQLite 在线一致性备份）

📋 日志查看：
   - $log_hint

🔄 回滚提示：
   - 若升级后出现异常，请优先在后台「备份与恢复」中恢复备份，或手动停服后用
     $BACKUP_DIR/simple_blog.db 替换对应数据库文件后重启服务。

================================================================================

EOF
}

# 主升级流程
main() {
    echo -e "${BLUE}"
    cat << "EOF"
   _____  ______ _____ _____  _____ _____ _____ ____  _____
  |  \|  || ___ |  _  |_   _|/  ___|  ___|_   _|  _ \|  ___|
  | . ` || |_  | | | | | |  \ `--.| |_    | | | | | | |__
  | |\  ||  _| | |_| | | |   `--. \  _|   | | | |_| |  __|
  | \ \ || |   |  _  | | |  /\__/ | |___  | | |  _  | |___
  | \_/ \_|   \_| |_/ \_/  \____/ \____/  \_/ \_| |_/\____/

            Simple Blog Upgrade Script
EOF
    echo -e "${NC}"

    # 0. 创建备份目录（必须先创建，否则日志无法写入）
    mkdir -p "$BACKUP_DIR"
    touch "$LOG_FILE"
    cleanup_old_upgrade_backups

    log "开始升级流程..."
    log "日志文件: $LOG_FILE"

    # 1. 创建备份
    log "创建备份目录: $BACKUP_DIR"
    backup_database || exit 1
    backup_static_assets || true
    backup_uploads || true

    # 2. 检查环境
    check_environment || exit 1

    # 3. 安装依赖
    install_dependencies || exit 1

    # 4. 创建目录
    create_directories || exit 1

    # 5. 运行迁移
    run_migrations || exit 1

    # 6. 构建前端 + 生成manifest
    build_frontend || log_warning "前端构建失败，知识库编辑器可能不可用"
    generate_manifest || log_warning "Manifest生成失败，但不影响核心功能"

    # 7. 重启应用（停止失败必须中止，不能带病继续）
    stop_application || exit 1
    start_application || exit 1

    # 8. 验证
    if verify_upgrade; then
        show_post_upgrade_info
        exit 0
    else
        log_error "升级验证失败，请检查日志"
        exit 1
    fi
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
    # 捕获错误
    trap 'log_error "升级过程中断，请检查日志: $LOG_FILE"; exit 1' ERR

    # 运行主流程（仅在直接执行脚本时运行；被 source 时只加载函数供测试/调用）
    main "$@"
fi
