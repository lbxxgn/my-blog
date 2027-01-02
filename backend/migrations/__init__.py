"""
版本化数据库迁移运行器

通过 `schema_migrations` 表跟踪已应用的迁移，避免重复执行；
新迁移只需在 MIGRATIONS 注册表中追加一项。

使用方式：
    python -m backend.migrations          # 应用所有待执行迁移
    python -m backend.migrations status   # 查看迁移状态

注册新迁移：
    1. 在本目录新建 migrate_xxx.py，提供 migrate() 函数（必须幂等）
    2. 在下方 MIGRATIONS 末尾追加 (version, 描述, 模块名, 函数名)
"""
import importlib
import logging
import os
import sqlite3
import sys
from pathlib import Path

# 迁移是运维 CLI，不需要 Web 会话密钥；避免生产环境因 SECRET_KEY 未就绪而无法执行迁移。
# 必须在 import backend.config 之前设置，因为 config 在导入时会做安全校验。
os.environ.setdefault('SKIP_SECRET_KEY_CHECK', '1')

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
try:
    from dotenv import load_dotenv
    load_dotenv(_PROJECT_ROOT / '.env', override=False)
except ImportError:
    print('⚠️  未安装 python-dotenv，跳过 .env 加载；请确保 DATABASE_URL 等变量已在环境中。')

sys.path.append(str(Path(__file__).resolve().parents[2]))

import backend.config as config
from backend.utils.sqlite_schema import table_exists

# (version, 描述, 模块名, 入口函数名)
# 历史迁移 000~041 已合并为单个基线迁移（squash baseline）。
# - 全新空库：执行 000_baseline 直接建立终态 schema 与初始种子数据；
# - 已跑完旧链（含 041_ai_model_temperature 记录）的现有库：000_baseline 已在其
#   schema_migrations 中（旧迁移器首项即记录 000_baseline），直接跳过，不执行任何 DDL/写操作；
# - 卡在 001~040 中途的半成品旧库（有旧迁移记录但缺 041）：显式报错拒绝静默跳过，
#   提示先备份并先在包含 041 的版本上补完历史迁移后再升级本版本。
# 后续新迁移照旧在本列表末尾追加，勿改动已发布的基线版本号 '000_baseline'。
MIGRATIONS = [
    ('000_baseline', '合并基线 schema（整合原 000~041 全部历史迁移的终态结构）', 'backend.migrations.migrate_baseline', 'migrate'),
]


def get_db_path():
    return config.DATABASE_URL.replace('sqlite:///', '')


def ensure_migrations_table(conn):
    """创建迁移版本记录表"""
    conn.execute('''
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    conn.commit()


def get_applied_versions(conn):
    ensure_migrations_table(conn)
    rows = conn.execute('SELECT version FROM schema_migrations').fetchall()
    return {row[0] for row in rows}




_BASELINE_VERSION = '000_baseline'
_LEGACY_CHAIN_FIRST = '001_multiauthor'
_LAST_LEGACY_VERSION = '041_ai_model_temperature'
_TERMINAL_POSTS_COLUMNS = {'source_url', 'access_level', 'post_type'}

_LEGACY_INCOMPLETE_MSG = (
    '检测到数据库停在历史迁移中途（缺少 041_ai_model_temperature 完成记录）。'
    '历史迁移 000~041 已合并为基线迁移 000_baseline，无法对半成品旧库静默跳过。'
    '请先备份数据库，并在包含 041_ai_model_temperature 的历史版本上运行 '
    '`python -m backend.migrations` 补完旧迁移后，再升级本版本。'
)
_UNTRACKED_LEGACY_MSG = (
    '检测到库中已存在非终态 posts 表，但 schema_migrations 缺少旧迁移记录，'
    '无法安全直接套用终态基线。请先备份数据库，通过上一版本迁移器完成迁移后再升级本版本。'
)


def _baseline_action(conn, applied):
    """决定基线迁移如何执行：返回 'run' 或 'skip'；对不完整旧链抛 RuntimeError。"""
    legacy_started = _LEGACY_CHAIN_FIRST in applied
    if _BASELINE_VERSION in applied:
        if legacy_started and _LAST_LEGACY_VERSION not in applied:
            raise RuntimeError(_LEGACY_INCOMPLETE_MSG)
        return 'skip'
    if legacy_started:
        if _LAST_LEGACY_VERSION in applied:
            # 旧链已跑完但漏记基线号：补记跳过，不执行任何 DDL
            conn.execute('INSERT OR IGNORE INTO schema_migrations (version) VALUES (?)', (_BASELINE_VERSION,))
            conn.commit()
            return 'skip'
        raise RuntimeError(_LEGACY_INCOMPLETE_MSG)
    if table_exists(conn, 'posts'):
        cols = {r[1] for r in conn.execute('PRAGMA table_info(posts)').fetchall()}
        if not _TERMINAL_POSTS_COLUMNS.issubset(cols):
            raise RuntimeError(_UNTRACKED_LEGACY_MSG)
    return 'run'


def apply_migrations(verbose=True):
    """应用所有未执行的迁移，返回 (成功数, 跳过数, 失败列表)"""
    Path(get_db_path()).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(get_db_path())
    try:
        applied = get_applied_versions(conn)
        done = skipped = 0
        failed = []

        for version, description, module_name, func_name in MIGRATIONS:
            if version == _BASELINE_VERSION:
                try:
                    if _baseline_action(conn, applied) == 'skip':
                        if verbose:
                            print(f"⏭️  {version} {description}（已涵盖于基线/已应用，跳过）")
                        skipped += 1
                        continue
                except Exception as e:
                    failed.append((version, str(e)))
                    print(f"❌ {version} 迁移失败: {e}")
                    break
            elif version in applied:
                if verbose:
                    print(f"⏭️  {version} {description}（已应用，跳过）")
                skipped += 1
                continue

            if verbose:
                print(f"▶️  {version} {description}...")
            try:
                module = importlib.import_module(module_name)
                getattr(module, func_name)()
                conn.execute(
                    'INSERT INTO schema_migrations (version) VALUES (?)',
                    (version,))
                conn.commit()
                done += 1
            except Exception as e:
                conn.rollback()
                failed.append((version, str(e)))
                print(f"❌ {version} 迁移失败: {e}")
                break  # 后续迁移可能依赖前一个，失败即停止

        if verbose:
            print(f"\n迁移完成: 新应用 {done} 个，跳过 {skipped} 个" +
                  (f"，失败 {len(failed)} 个" if failed else ""))
        return done, skipped, failed
    finally:
        conn.close()


def print_status():
    """打印迁移状态"""
    Path(get_db_path()).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(get_db_path())
    try:
        applied = get_applied_versions(conn)
        for version, description, _, _ in MIGRATIONS:
            mark = '✅' if version in applied else '⬜'
            print(f"{mark} {version} {description}")
    finally:
        conn.close()


def pending_versions():
    """返回尚未就绪的迁移版本号；基线无法安全确认（如半成品旧链）时返回基线版本提示升级。

    数据库迁移表尚未创建（全新安装未完成初始化）或查询失败时返回空列表，避免误判。
    """
    try:
        from backend.models.db import get_db_context
        with get_db_context() as conn:
            if not table_exists(conn, 'schema_migrations'):
                return []
            applied = {row[0] for row in conn.execute('SELECT version FROM schema_migrations').fetchall()}
            try:
                _baseline_action(conn, applied)
            except RuntimeError:
                return [_BASELINE_VERSION] + [m[0] for m in MIGRATIONS if m[0] != _BASELINE_VERSION and m[0] not in applied]
    except Exception as exc:
        logging.getLogger(__name__).warning('查询数据库迁移状态失败: %s', exc)
        return []

    return [item[0] for item in MIGRATIONS if item[0] not in applied]
