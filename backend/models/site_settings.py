"""
Site Settings Model Functions

站点级键值配置（目前用于自定义站点图标版本等）。
"""

import sqlite3

from .db import get_db_context

__all__ = [
    'ensure_site_settings_table',
    'get_site_setting',
    'set_site_setting',
    'delete_site_setting',
    'get_site_icon_version',
    'get_site_identity',
    'get_companion_display_name',
]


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
        finally:
            pass


def delete_site_setting(key):
    """删除一条站点配置。"""
    with get_db_context() as conn:
        try:
            try:
                conn.execute('DELETE FROM site_settings WHERE key = ?', (key,))
                conn.commit()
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
