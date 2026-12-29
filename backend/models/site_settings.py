"""
Site Settings Model Functions

站点级键值配置（目前用于自定义站点图标版本等）。
"""

import sqlite3
import threading
import time

from .db import get_db_context

__all__ = [
    'ensure_site_settings_table',
    'get_site_setting',
    'set_site_setting',
    'delete_site_setting',
    'get_site_icon_version',
    'get_site_identity',
    'get_companion_display_name',
    'get_site_context_settings',
]

_CONTEXT_KEYS = (
    'site_name', 'site_description', 'site_author',
    'icon_version', 'companion_display_name',
)
_context_cache = None
_context_cache_db = None
_context_cache_expires = 0.0
_context_cache_lock = threading.Lock()
_CONTEXT_CACHE_TTL = 30.0


def _invalidate_context_cache():
    global _context_cache, _context_cache_expires
    with _context_cache_lock:
        _context_cache = None
        _context_cache_expires = 0.0


def _current_db_path():
    from backend.config import DATABASE_URL
    return DATABASE_URL


def ensure_site_settings_table():
    """确保站点配置表存在（幂等）。"""
    with get_db_context() as conn:
        try:
            conn.execute('''
                CREATE TABLE IF NOT EXISTS site_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            conn.commit()
        finally:
            pass


def get_site_setting(key, default=None):
    """读取站点配置；表不存在时安全降级为默认值。"""
    with get_db_context() as conn:
        try:
            try:
                row = conn.execute(
                    'SELECT value FROM site_settings WHERE key = ?', (key,)
                ).fetchone()
            except sqlite3.OperationalError:
                return default
            return row['value'] if row else default
        finally:
            pass


def set_site_setting(key, value):
    """写入（或覆盖）站点配置。"""
    ensure_site_settings_table()
    with get_db_context() as conn:
        try:
            conn.execute('''
                INSERT INTO site_settings (key, value, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = CURRENT_TIMESTAMP
            ''', (key, str(value)))
            conn.commit()
            _invalidate_context_cache()
        finally:
            pass


def delete_site_setting(key):
    """删除一条站点配置。"""
    with get_db_context() as conn:
        try:
            try:
                conn.execute('DELETE FROM site_settings WHERE key = ?', (key,))
                conn.commit()
                _invalidate_context_cache()
            except sqlite3.OperationalError:
                pass
        finally:
            pass


def get_site_identity(defaults=None):
    """读取站点名称/描述/作者，未配置时回退默认值。"""
    defaults = defaults or {}
    keys = ('site_name', 'site_description', 'site_author')
    values = dict(defaults)
    with get_db_context() as conn:
        try:
            try:
                placeholders = ','.join('?' for _ in keys)
                rows = conn.execute(
                    f'SELECT key, value FROM site_settings WHERE key IN ({placeholders})',
                    keys,
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []
            for row in rows:
                if row['value'] is not None and str(row['value']).strip():
                    values[row['key']] = row['value']
        finally:
            pass
        return values


def get_site_icon_version():
    """返回自定义图标的版本号（用于缓存失效），无自定义图标时为 '0'。"""
    return get_site_setting('icon_version') or '0'


def get_companion_display_name():
    """返回全站助手展示名称，未配置或配置异常时回退为“伴侣”。"""
    value = get_site_setting('companion_display_name', '')
    value = ' '.join(str(value or '').split())
    return value if value and len(value) <= 24 else '伴侣'


def get_site_context_settings():
    """模板上下文一次性读取站点名/描述/作者、图标版本与伴侣展示名（带短缓存）。"""
    global _context_cache, _context_cache_db, _context_cache_expires
    now = time.monotonic()
    db_path = _current_db_path()
    with _context_cache_lock:
        if (_context_cache is not None and _context_cache_db == db_path
                and _context_cache_expires > now):
            return dict(_context_cache)

    placeholders = ','.join('?' for _ in _CONTEXT_KEYS)
    with get_db_context() as conn:
        try:
            rows = conn.execute(
                f'SELECT key, value FROM site_settings WHERE key IN ({placeholders})',
                _CONTEXT_KEYS,
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []

    raw = {row['key']: row['value'] for row in rows}
    companion_name = ' '.join(str(raw.get('companion_display_name') or '').split())
    result = {
        'site_name': raw.get('site_name') or None,
        'site_description': raw.get('site_description') or None,
        'site_author': raw.get('site_author') or None,
        'icon_version': raw.get('icon_version') or '0',
        'companion_name': companion_name if companion_name and len(companion_name) <= 24 else '伴侣',
    }
    with _context_cache_lock:
        _context_cache = result
        _context_cache_db = db_path
        _context_cache_expires = time.monotonic() + _CONTEXT_CACHE_TTL
    return dict(result)
