"""用户多供应商 AI 配置。

每个用户可以保存多个供应商的密钥、Base URL 与模型，通过 ``is_active``
选择当前使用的配置；``users`` 表上的 ``ai_*`` 列作为当前配置的兼容快照保留，
现有业务统一通过 ``get_user_ai_config`` 读取当前生效配置。
"""

import sqlite3

from .db import get_db_context
from backend.utils.secret_box import (
    decrypt_secret,
    encrypt_secret,
    mask_secret,
)

__all__ = [
    'ensure_user_ai_providers_table',
    'list_user_ai_providers',
    'get_user_ai_provider',
    'save_user_ai_provider',
    'set_active_user_ai_provider',
    'delete_user_ai_provider',
    'apply_legacy_user_ai_config_update',
]

_ensured_databases = set()


def _current_db_path():
    import backend.config as config

    return config.DATABASE_URL.replace('sqlite:///', '')


def ensure_user_ai_providers_table():
    """幂等创建用户多供应商配置表（兼容尚未执行迁移 029 的旧库）。"""
    db_path = _current_db_path()
    if db_path in _ensured_databases:
        return
    with get_db_context() as conn:
        conn.execute('''
            CREATE TABLE IF NOT EXISTS user_ai_providers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                provider TEXT NOT NULL,
                api_key TEXT,
                base_url TEXT,
                model TEXT NOT NULL DEFAULT '',
                is_active BOOLEAN NOT NULL DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, provider),
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
        ''')
        conn.execute(
            'CREATE INDEX IF NOT EXISTS idx_user_ai_providers_user '
            'ON user_ai_providers(user_id, updated_at DESC)'
        )
        conn.execute(
            'CREATE UNIQUE INDEX IF NOT EXISTS idx_user_ai_providers_active '
            'ON user_ai_providers(user_id) WHERE is_active = 1'
        )
    _ensured_databases.add(db_path)


def _row_to_config(row, include_secret=False):
    if not row:
        return None
    raw_key = row['api_key']
    item = {
        'id': row['id'],
        'user_id': row['user_id'],
        'provider': row['provider'],
        'base_url': row['base_url'],
        'model': row['model'] or '',
        'has_model': bool((row['model'] or '').strip()),
        'is_active': bool(row['is_active']),
        'has_api_key': bool(raw_key),
        'api_key_masked': mask_secret(raw_key) if raw_key else '',
        'created_at': row['created_at'],
        'updated_at': row['updated_at'],
    }
    if include_secret:
        item['api_key'] = decrypt_secret(raw_key) if raw_key else None
    return item


def _sync_user_ai_columns(conn, user_id, provider, model, api_key_raw, base_url):
    conn.execute(
        '''
        UPDATE users
        SET ai_provider = ?, ai_model = ?, ai_api_key = ?, ai_base_url = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        ''',
        (provider, model, api_key_raw, base_url, user_id),
    )


def list_user_ai_providers(user_id, include_secret=False):
    ensure_user_ai_providers_table()
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM user_ai_providers
            WHERE user_id = ?
            ORDER BY is_active DESC, updated_at DESC, id DESC
            ''',
            (user_id,),
        ).fetchall()
    return [_row_to_config(row, include_secret=include_secret) for row in rows]


def get_user_ai_provider(user_id, config_id, include_secret=False):
    ensure_user_ai_providers_table()
    try:
        config_id = int(config_id)
    except (TypeError, ValueError):
        return None
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM user_ai_providers WHERE id = ? AND user_id = ?',
            (config_id, user_id),
        ).fetchone()
    return _row_to_config(row, include_secret=include_secret)


def _get_owned_row(conn, user_id, config_id):
    return conn.execute(
        'SELECT * FROM user_ai_providers WHERE id = ? AND user_id = ?',
        (config_id, user_id),
    ).fetchone()


def _select_row(conn, user_id, config_id):
    return conn.execute(
        'SELECT * FROM user_ai_providers WHERE id = ? AND user_id = ?',
        (config_id, user_id),
    ).fetchone()


def _activate_row(conn, user_id, config_id):
    conn.execute(
        'UPDATE user_ai_providers SET is_active = 0 WHERE user_id = ?',
        (user_id,),
    )
    conn.execute(
        'UPDATE user_ai_providers SET is_active = 1, updated_at = CURRENT_TIMESTAMP '
        'WHERE id = ? AND user_id = ?',
        (config_id, user_id),
    )


def save_user_ai_provider(user_id, provider, model, api_key=None, base_url=None,
                          config_id=None, activate=False):
    """新增或更新一条供应商配置；每个用户每个供应商仅保留一条配置。"""
    ensure_user_ai_providers_table()
    provider = (provider or '').strip().lower()
    model = (model or '').strip()
    base_url = (base_url or '').strip() or None
    api_key = (api_key or '').strip()

    with get_db_context() as conn:
        existing = _get_owned_row(conn, user_id, config_id) if config_id else None
        if config_id and not existing:
            raise LookupError('配置不存在')

        if existing:
            if existing['provider'] != provider:
                raise ValueError('供应商不可修改，请删除该配置后重新添加')
            raw_key = existing['api_key']
            if api_key:
                raw_key = encrypt_secret(api_key)
            if not raw_key:
                raise ValueError('请填写 API 密钥')
            conn.execute(
                '''
                UPDATE user_ai_providers
                SET api_key = ?, base_url = ?, model = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                ''',
                (raw_key, base_url, model, existing['id'], user_id),
            )
            saved_id = existing['id']
            should_activate = bool(existing['is_active'] or (activate and model))
        else:
            if not api_key:
                raise ValueError('请填写 API 密钥')
            duplicate = conn.execute(
                'SELECT id FROM user_ai_providers WHERE user_id = ? AND provider = ?',
                (user_id, provider),
            ).fetchone()
            if duplicate:
                raise ValueError('该供应商已有配置，请直接编辑已有配置')
            count = conn.execute(
                'SELECT COUNT(*) FROM user_ai_providers WHERE user_id = ?',
                (user_id,),
            ).fetchone()[0]
            cursor = conn.execute(
                '''
                INSERT INTO user_ai_providers
                    (user_id, provider, api_key, base_url, model, is_active)
                VALUES (?, ?, ?, ?, ?, 0)
                ''',
                (user_id, provider, encrypt_secret(api_key), base_url, model),
            )
            saved_id = cursor.lastrowid
            should_activate = bool((activate or count == 0) and model)

        if should_activate:
            _activate_row(conn, user_id, saved_id)
            row = _select_row(conn, user_id, saved_id)
            _sync_user_ai_columns(
                conn, user_id, row['provider'], row['model'],
                row['api_key'], row['base_url'],
            )

        saved = _select_row(conn, user_id, saved_id)
        return _row_to_config(saved, include_secret=False)


def set_active_user_ai_provider(user_id, config_id):
    """把指定配置设为当前使用，并同步 users 表兼容快照。"""
    ensure_user_ai_providers_table()
    with get_db_context() as conn:
        row = _get_owned_row(conn, user_id, config_id)
        if not row:
            return None
        if not row['api_key']:
            raise ValueError('该配置还没有 API 密钥')
        if not (row['model'] or '').strip():
            raise ValueError('请先为该供应商选择模型')
        _activate_row(conn, user_id, row['id'])
        row = _select_row(conn, user_id, row['id'])
        _sync_user_ai_columns(
            conn, user_id, row['provider'], row['model'],
            row['api_key'], row['base_url'],
        )
        return _row_to_config(row, include_secret=False)


def delete_user_ai_provider(user_id, config_id):
    """删除一条配置；删除当前配置后自动切换到剩余最新配置，全部删除则清空兼容密钥。"""
    ensure_user_ai_providers_table()
    with get_db_context() as conn:
        row = _get_owned_row(conn, user_id, config_id)
        if not row:
            return None
        was_active = bool(row['is_active'])
        conn.execute(
            'DELETE FROM user_ai_providers WHERE id = ? AND user_id = ?',
            (row['id'], user_id),
        )
        next_active = None
        if was_active:
            replacement = conn.execute(
                '''
                SELECT * FROM user_ai_providers
                WHERE user_id = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT 1
                ''',
                (user_id,),
            ).fetchone()
            if replacement:
                _activate_row(conn, user_id, replacement['id'])
                replacement = _select_row(conn, user_id, replacement['id'])
                _sync_user_ai_columns(
                    conn, user_id, replacement['provider'], replacement['model'],
                    replacement['api_key'], replacement['base_url'],
                )
                next_active = _row_to_config(replacement, include_secret=False)
            else:
                conn.execute(
                    """
                    UPDATE users
                    SET ai_provider = 'dashscope', ai_model = 'qwen-turbo',
                        ai_api_key = NULL, ai_base_url = NULL,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (user_id,),
                )
        return {
            'deleted_id': row['id'],
            'active': next_active,
        }


def _default_model_for_provider(provider, fallback=''):
    try:
        from .ai_catalog import get_provider
        info = get_provider(provider)
    except Exception:
        info = None
    if info and info.get('default_model'):
        return info['default_model']
    return fallback


def apply_legacy_user_ai_config_update(user_id, ai_config):
    """兼容旧的单配置更新接口：写入并激活对应供应商配置，同时同步 users 快照。"""
    ensure_user_ai_providers_table()
    config_keys = ('ai_provider', 'ai_api_key', 'ai_model', 'ai_base_url')
    touched = any(key in ai_config for key in config_keys)
    enabled_supplied = 'ai_tag_generation_enabled' in ai_config
    if not touched and not enabled_supplied:
        return False

    with get_db_context() as conn:
        user_row = conn.execute(
            '''
            SELECT ai_tag_generation_enabled, ai_provider, ai_model,
                   ai_api_key, ai_base_url
            FROM users WHERE id = ?
            ''',
            (user_id,),
        ).fetchone()
        if not user_row:
            return False

        if not touched:
            conn.execute(
                'UPDATE users SET ai_tag_generation_enabled = ?, updated_at = CURRENT_TIMESTAMP '
                'WHERE id = ?',
                (1 if ai_config['ai_tag_generation_enabled'] else 0, user_id),
            )
            return True

        active_row = conn.execute(
            'SELECT * FROM user_ai_providers WHERE user_id = ? AND is_active = 1 LIMIT 1',
            (user_id,),
        ).fetchone()
        if not active_row:
            active_row = conn.execute(
                'SELECT * FROM user_ai_providers WHERE user_id = ? '
                'ORDER BY updated_at DESC, id DESC LIMIT 1',
                (user_id,),
            ).fetchone()

        if active_row:
            current_provider = active_row['provider']
            current_model = active_row['model']
            current_key = active_row['api_key']
            current_base_url = active_row['base_url']
        else:
            current_provider = (user_row['ai_provider'] or 'dashscope').strip().lower()
            current_model = (user_row['ai_model'] or 'qwen-turbo').strip()
            current_key = user_row['ai_api_key']
            current_base_url = user_row['ai_base_url']

        target_provider = str(
            ai_config.get('ai_provider', current_provider) or 'dashscope'
        ).strip().lower()
        provider_changed = target_provider != current_provider
        target_row = conn.execute(
            'SELECT * FROM user_ai_providers WHERE user_id = ? AND provider = ?',
            (user_id, target_provider),
        ).fetchone()

        if target_row:
            target_model = target_row['model']
            target_key = target_row['api_key']
            target_base_url = target_row['base_url']
        elif provider_changed:
            target_model = ''
            target_key = None
            target_base_url = None
        else:
            target_model = current_model
            target_key = current_key
            target_base_url = current_base_url

        supplied_model = ai_config.get('ai_model')
        if supplied_model is not None and str(supplied_model).strip():
            target_model = str(supplied_model).strip()
        if not target_model:
            target_model = _default_model_for_provider(
                target_provider,
                fallback='qwen-turbo' if not provider_changed else current_model,
            )

        if 'ai_api_key' in ai_config:
            supplied_key = str(ai_config['ai_api_key'] or '').strip()
            if supplied_key:
                target_key = encrypt_secret(supplied_key)
        if 'ai_base_url' in ai_config:
            target_base_url = str(ai_config['ai_base_url'] or '').strip() or None

        if target_row:
            conn.execute(
                '''
                UPDATE user_ai_providers
                SET api_key = ?, base_url = ?, model = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                ''',
                (target_key, target_base_url, target_model, target_row['id'], user_id),
            )
            saved_id = target_row['id']
        else:
            cursor = conn.execute(
                '''
                INSERT INTO user_ai_providers
                    (user_id, provider, api_key, base_url, model, is_active)
                VALUES (?, ?, ?, ?, ?, 0)
                ''',
                (user_id, target_provider, target_key, target_base_url, target_model),
            )
            saved_id = cursor.lastrowid

        _activate_row(conn, user_id, saved_id)
        updates = [
            'ai_provider = ?', 'ai_model = ?', 'ai_api_key = ?', 'ai_base_url = ?',
        ]
        params = [target_provider, target_model, target_key, target_base_url]
        if enabled_supplied:
            updates.append('ai_tag_generation_enabled = ?')
            params.append(1 if ai_config['ai_tag_generation_enabled'] else 0)
        params.append(user_id)
        conn.execute(
            f"UPDATE users SET {', '.join(updates)}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            params,
        )
        return True


def delete_user_ai_configs_conn(conn, user_id):
    """删除用户的所有多供应商配置（供删除用户时显式清理，不依赖 FK 开关）。"""
    try:
        conn.execute('DELETE FROM user_ai_providers WHERE user_id = ?', (user_id,))
    except sqlite3.OperationalError:
        pass