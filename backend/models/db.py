"""
Database Model Functions

数据库连接、上下文管理、游标分页、建表初始化与 FTS 全文索引维护。
"""

import sqlite3
import logging
import os
import threading
from contextlib import contextmanager
from pathlib import Path
import backend.config as config

# Setup logger
logger = logging.getLogger(__name__)

__all__ = [
    'get_db_connection',
    'get_db_context',
    'init_db',
]

# journal_mode 是数据库文件级持久属性，每个进程对同一库设置一次即可；
# 避免每次新建连接都执行 PRAGMA journal_mode=WAL 带来的文件头锁检查。
_wal_configured_paths = set()
_wal_configured_lock = threading.Lock()


def _has_posts_fts_triggers(cursor):
    row = cursor.execute(
        "SELECT COUNT(*) AS c FROM sqlite_master WHERE type = 'trigger' AND name IN ('posts_ai', 'posts_ad', 'posts_au')"
    ).fetchone()
    return bool(row and (row[0] if not isinstance(row, sqlite3.Row) else row['c']) == 3)


def _safe_replace_post_fts(cursor, post_id):
    """Best-effort FTS sync：有标准触发器时由触发器增量维护；无触发器时用官方 rebuild 命令兜底。

    注意 posts_fts 是外部内容表（content='posts'），不能直接 `DELETE FROM posts_fts`。
    """
    try:
        if _has_posts_fts_triggers(cursor):
            return
        cursor.execute("INSERT INTO posts_fts(posts_fts) VALUES('rebuild')")
    except sqlite3.DatabaseError as exc:
        logger.warning('Skipping posts_fts sync for post %s: %s', post_id, exc)


def _safe_delete_post_fts(cursor, post_id):
    """Best-effort FTS cleanup；外部内容表使用 rebuild 而非普通 DELETE。"""
    try:
        if _has_posts_fts_triggers(cursor):
            return
        cursor.execute("INSERT INTO posts_fts(posts_fts) VALUES('rebuild')")
    except sqlite3.DatabaseError as exc:
        logger.warning('Skipping posts_fts delete for post %s: %s', post_id, exc)

def get_db_connection(db_path=None):
    """
    创建数据库连接并配置优化设置

    Args:
        db_path (str, optional): 数据库文件路径。默认为None，使用DATABASE_URL

    Returns:
        sqlite3.Connection: 配置好的数据库连接对象

    Note:
        - timeout: 20秒超时（适用于长时间查询）
        - check_same_thread=False: 允许多线程访问（SQLite要求）
        - row_factory=sqlite3.Row: 返回字典式行对象
        - WAL模式: 写前日志，提供更好的并发性能
        - synchronous=NORMAL: 平衡性能和安全性
    """
    if db_path is None:
        db_path = config.DATABASE_URL.replace('sqlite:///', '')

    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    # 连接数据库，增加超时时间以处理长时间查询
    conn = sqlite3.connect(
        db_path,
        timeout=20.0,  # 增加超时到20秒
        check_same_thread=False  # 允许多线程访问
    )

    # 设置行工厂，使结果可以像字典一样访问
    conn.row_factory = sqlite3.Row

    # 在测试环境中禁用WAL模式以避免锁定问题
    # 生产环境启用WAL以提高并发性能
    if os.environ.get('TESTING') != '1':
        # 启用WAL（Write-Ahead Logging）模式，提高并发性能（每进程每库一次）
        resolved_db = str(Path(db_path).resolve())
        with _wal_configured_lock:
            need_wal = resolved_db not in _wal_configured_paths
        if need_wal:
            conn.execute('PRAGMA journal_mode=WAL')
            with _wal_configured_lock:
                _wal_configured_paths.add(resolved_db)
        # synchronous 是连接级设置，每个连接都需要配置
        conn.execute('PRAGMA synchronous=NORMAL')

    return conn

@contextmanager
def get_db_context(db_path=None):
    """
    Database connection context manager for automatic commit/rollback

    Usage:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('...')
            # Auto commits on success, rolls back on exception
    """
    if db_path is None:
        db_path = config.DATABASE_URL.replace('sqlite:///', '')

    conn = get_db_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def init_db(db_path=None):
    """初始化数据库 schema。

    历史 schema 定义与迁移 000~041 已合并为唯一基线（见 backend.migrations.migrate_baseline），
    此处直接复用同一建表器，避免维护两套容易漂移的建表 SQL。
    """
    from backend.migrations.migrate_baseline import apply_baseline_schema

    apply_baseline_schema(db_path)


