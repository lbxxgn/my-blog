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

# 路径解析与目录创建按原始 db_path 缓存：mkdir/resolve 只发生首连，后续零系统调用。
_resolved_db_paths = {}

# 线程内连接复用：SQLite 每个新连接首次访问表都要解析整份 schema（本项目 100+ 对象，
# 实测约 0.7ms）。页面请求动辄十几次建连，复用后该成本每线程每库只付一次。
# 嵌套的 get_db_context 仍拿一次性连接，保持原有事务隔离语义。
_thread_state = threading.local()
_MAX_POOLED_CONNECTIONS = 8

# 连接池代际：数据库文件被整体替换（备份恢复/回滚）后递增，
# 所有线程在下次取连接时丢弃旧代连接，避免继续读写旧 inode。
_pool_epoch = 0


def reset_pooled_connections():
    """使所有线程的复用连接在下一次获取时被丢弃重建（数据库文件被替换后调用）。"""
    global _pool_epoch
    with _wal_configured_lock:
        _pool_epoch += 1


def _current_pool_epoch():
    with _wal_configured_lock:
        return _pool_epoch


def _resolve_db_path(db_path):
    """把数据库路径解析为绝对路径；父目录创建与解析结果按路径缓存。"""
    resolved = _resolved_db_paths.get(db_path)
    if resolved is not None:
        return resolved
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    resolved = str(path.resolve())
    with _wal_configured_lock:
        _resolved_db_paths[db_path] = resolved
    return resolved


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

class _PooledConnection:
    """sqlite3.Connection 的线程内复用包装。

    - ``close()`` 只回滚未提交事务并把连接留在线程池里，不真正断开；
      真正关闭发生在线程池淘汰或一次性连接上。
    - 除 close/commit/rollback/cursor/execute 外的属性（如 row_factory、in_transaction）
      全部透传给底层连接。
    """

    __slots__ = ('_conn', '_pool', '_pool_key')

    def __init__(self, conn, pool=None, pool_key=None):
        self._conn = conn
        self._pool = pool
        self._pool_key = pool_key

    def close(self):
        conn = self._conn
        try:
            if getattr(conn, 'in_transaction', False):
                conn.rollback()
        except sqlite3.Error:
            pass
        if self._pool is None:
            conn.close()

    def commit(self):
        return self._conn.commit()

    def rollback(self):
        return self._conn.rollback()

    def cursor(self):
        return self._conn.cursor()

    def execute(self, *args, **kwargs):
        return self._conn.execute(*args, **kwargs)

    def executemany(self, *args, **kwargs):
        return self._conn.executemany(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __setattr__(self, name, value):
        if name in _PooledConnection.__slots__:
            object.__setattr__(self, name, value)
        else:
            setattr(self._conn, name, value)

    def __enter__(self):
        self._conn.__enter__()
        return self

    def __exit__(self, *exc_info):
        return self._conn.__exit__(*exc_info)


def _thread_pool():
    pool = getattr(_thread_state, 'pool', None)
    if pool is None:
        pool = {}
        _thread_state.pool = pool
    return pool


def _discard_pooled(conn):
    """真正关闭一个被淘汰/过期的池内连接。"""
    try:
        if getattr(conn, 'in_transaction', False):
            conn.rollback()
    except sqlite3.Error:
        pass
    try:
        conn.close()
    except sqlite3.Error:
        pass


def _new_connection(db_path):
    """创建一次性底层连接并应用连接级优化设置。"""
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
        resolved_db = _resolve_db_path(db_path)
        with _wal_configured_lock:
            need_wal = resolved_db not in _wal_configured_paths
        if need_wal:
            conn.execute('PRAGMA journal_mode=WAL')
            with _wal_configured_lock:
                _wal_configured_paths.add(resolved_db)
        # synchronous 是连接级设置，每个连接都需要配置
        conn.execute('PRAGMA synchronous=NORMAL')
    return conn


def get_db_connection(db_path=None):
    """
    获取数据库连接（线程内复用）并配置优化设置

    Args:
        db_path (str, optional): 数据库文件路径。默认为None，使用DATABASE_URL

    Returns:
        连接对象（与 sqlite3.Connection 接口兼容）

    Note:
        - 同一线程对同一数据库复用底层连接，避免每连接重复解析 schema 的开销；
        - ``close()`` 归还线程池（未提交事务先回滚），语义与关闭一次性连接一致；
        - 嵌套使用（如 get_db_context 内再开 context）返回一次性连接，隔离事务；
        - timeout: 20秒超时；check_same_thread=False；row_factory=sqlite3.Row；
        - 生产环境启用 WAL 与 synchronous=NORMAL。
    """
    if db_path is None:
        db_path = config.DATABASE_URL.replace('sqlite:///', '')

    resolved_db = _resolve_db_path(db_path)
    depth = getattr(_thread_state, 'ctx_depth', 0)
    if depth == 0:
        pool = _thread_pool()
        current_epoch = _current_pool_epoch()
        entry = pool.get(resolved_db)
        if entry is not None and entry[0] != current_epoch:
            # 数据库文件已被替换（备份恢复/回滚）：丢弃旧代连接
            _discard_pooled(entry[1])
            entry = None
        if entry is not None:
            conn = entry[1]
            # 防御：上层未显式 close 且遗留未提交事务时，复用前先回滚，避免跨请求串数据
            try:
                if getattr(conn, 'in_transaction', False):
                    conn.rollback()
            except sqlite3.Error:
                pass
        else:
            conn = _new_connection(db_path)
            pool[resolved_db] = (current_epoch, conn)
            if len(pool) > _MAX_POOLED_CONNECTIONS:
                for stale_key in list(pool.keys())[:-_MAX_POOLED_CONNECTIONS]:
                    stale = pool.pop(stale_key, None)
                    if stale is not None:
                        _discard_pooled(stale[1])
        return _PooledConnection(conn, pool, resolved_db)

    # 嵌套上下文：一次性连接，保持原有事务隔离语义
    return _PooledConnection(_new_connection(db_path))

@contextmanager
def get_db_context(db_path=None):
    """
    Database connection context manager for automatic commit/rollback

    Usage:
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('...')
            # Auto commits on success, rolls back on exception

    嵌套使用时内部 context 拿到一次性连接，提交/回滚互不影响外层事务。
    """
    if db_path is None:
        db_path = config.DATABASE_URL.replace('sqlite:///', '')

    conn = get_db_connection(db_path)
    prev_depth = getattr(_thread_state, 'ctx_depth', 0)
    _thread_state.ctx_depth = prev_depth + 1
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        _thread_state.ctx_depth = prev_depth
        conn.close()

def init_db(db_path=None):
    """初始化数据库 schema。

    历史 schema 定义与迁移 000~041 已合并为唯一基线（见 backend.migrations.migrate_baseline），
    此处直接复用同一建表器，避免维护两套容易漂移的建表 SQL。
    """
    from backend.migrations.migrate_baseline import apply_baseline_schema

    apply_baseline_schema(db_path)


