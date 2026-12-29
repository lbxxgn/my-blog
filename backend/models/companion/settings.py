"""个人伴侣：设置、完整画像、连续对话、决策卡片与月度回顾。 - settings"""

import json
import re
import sqlite3
from ..db import get_db_context

from .profile import (
    _mark_profile_stale,
)


def _int_list(value):
    if value is None:
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value or '[]')
        except json.JSONDecodeError:
            return []
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, bool):
            continue
        try:
            number = int(item)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in result:
            result.append(number)
        if len(result) >= 500:
            break
    return result


def get_companion_settings(user_id):
    defaults = {
        'enabled': False,
        'include_private': False,
        'include_unpublished': False,
        'proactive_enabled': True,
        'excluded_category_ids': [],
        'excluded_tag_ids': [],
        'persona_prompt': '',
        'chat_thinking_level': 'auto',
        'chat_model': '',
        'fast_model': '',
        'reason_model': '',
        'preferred_name': '',
        'about_user': '',
        'vision_enabled': 'auto',
    }
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT * FROM companion_settings WHERE user_id = ?',
                (user_id,),
            ).fetchone()
    except sqlite3.OperationalError:
        return dict(defaults)
    if not row:
        return dict(defaults)
    result = {
        key: bool(row[key]) for key in ('enabled', 'include_private', 'include_unpublished')
    }
    keys = set(row.keys())
    result['excluded_category_ids'] = (
        _int_list(row['excluded_category_ids_json']) if 'excluded_category_ids_json' in keys else [])
    result['excluded_tag_ids'] = (
        _int_list(row['excluded_tag_ids_json']) if 'excluded_tag_ids_json' in keys else [])
    result['proactive_enabled'] = (
        bool(row['proactive_enabled']) if 'proactive_enabled' in keys else True)
    thinking_level = row['chat_thinking_level'] if 'chat_thinking_level' in keys else 'auto'
    result['chat_thinking_level'] = (
        thinking_level if thinking_level in ('auto', 'off', 'low', 'high', 'max') else 'auto')
    result['persona_prompt'] = (row['persona_prompt'] or '') if 'persona_prompt' in keys else ''
    result['chat_model'] = (row['chat_model'] or '').strip() if 'chat_model' in keys else ''
    result['fast_model'] = (row['fast_model'] or '').strip() if 'fast_model' in keys else ''
    result['reason_model'] = (row['reason_model'] or '').strip() if 'reason_model' in keys else ''
    result['preferred_name'] = (row['preferred_name'] or '').strip() if 'preferred_name' in keys else ''
    result['about_user'] = (row['about_user'] or '') if 'about_user' in keys else ''
    vision_val = row['vision_enabled'] if 'vision_enabled' in keys else 'auto'
    result['vision_enabled'] = vision_val if vision_val in ('auto', 'on', 'off') else 'auto'
    return result


def update_companion_settings(user_id, enabled=False, include_private=False,
                              include_unpublished=False, excluded_category_ids=None,
                              excluded_tag_ids=None, proactive_enabled=None,
                              persona_prompt=None, chat_thinking_level=None, chat_model=None,
                              preferred_name=None, about_user=None,
                              fast_model=None, reason_model=None, vision_enabled=None):
    current = get_companion_settings(user_id)
    excluded_categories = _int_list(
        current['excluded_category_ids'] if excluded_category_ids is None else excluded_category_ids)
    excluded_tags = _int_list(
        current['excluded_tag_ids'] if excluded_tag_ids is None else excluded_tag_ids)
    proactive_value = (
        current.get('proactive_enabled', True) if proactive_enabled is None else bool(proactive_enabled))
    extra_updates = {}
    if persona_prompt is not None:
        if not isinstance(persona_prompt, str) or len(persona_prompt.strip()) > 1500:
            raise ValueError('人设提示不能超过 1500 字')
        extra_updates['persona_prompt'] = persona_prompt.strip()
    if chat_thinking_level is not None:
        level = str(chat_thinking_level).strip().lower()
        if level not in ('auto', 'off', 'low', 'high', 'max'):
            raise ValueError('无效的思考强度档位')
        extra_updates['chat_thinking_level'] = level
    for model_key, model_value in (('chat_model', chat_model), ('fast_model', fast_model), ('reason_model', reason_model)):
        if model_value is not None:
            model_name = str(model_value).strip()
            if len(model_name) > 120 or any(ch in model_name for ch in '\n\r'):
                raise ValueError('模型名称格式不正确')
            extra_updates[model_key] = model_name
    if preferred_name is not None:
        name = str(preferred_name).strip()
        if len(name) > 30 or any(ch in name for ch in '\n\r'):
            raise ValueError('称呼不能超过 30 字且不能换行')
        extra_updates['preferred_name'] = name
    if about_user is not None:
        about = str(about_user).strip()
        if len(about) > 1500:
            raise ValueError('关于我不能超过 1500 字')
        extra_updates['about_user'] = about
    if vision_enabled is not None:
        if vision_enabled is True:
            v_val = 'on'
        elif vision_enabled is False:
            v_val = 'off'
        else:
            v_val = str(vision_enabled).strip().lower()
        if v_val not in ('auto', 'on', 'off'):
            raise ValueError('无效的看图能力设置（只能是 auto / on / off）')
        extra_updates['vision_enabled'] = v_val

    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_settings (
                user_id, enabled, include_private, include_unpublished,
                excluded_category_ids_json, excluded_tag_ids_json, proactive_enabled
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                enabled = excluded.enabled,
                include_private = excluded.include_private,
                include_unpublished = excluded.include_unpublished,
                excluded_category_ids_json = excluded.excluded_category_ids_json,
                excluded_tag_ids_json = excluded.excluded_tag_ids_json,
                proactive_enabled = excluded.proactive_enabled,
                updated_at = CURRENT_TIMESTAMP
            ''',
            (
                user_id, int(enabled), int(include_private), int(include_unpublished),
                json.dumps(excluded_categories), json.dumps(excluded_tags),
                int(proactive_value),
            ),
        )
        for column, value in extra_updates.items():
            conn.execute(
                f'UPDATE companion_settings SET {column} = ? WHERE user_id = ?',
                (value, user_id),
            )
        _mark_profile_stale(conn, user_id)
    return get_companion_settings(user_id)


def build_companion_scope(user_id, settings, longterm=False, prefix=''):
    """生成统一的文章读取条件与参数；长期理解额外排除指定来源。"""
    if prefix and not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*\.', prefix):
        raise ValueError('无效的 SQL 表别名')
    column = lambda name: f'{prefix}{name}'
    conditions = [
        f"{column('author_id')} = ?",
        f"{column('post_type')} = 'blog'",
        f"{column('type')} IN ('post', 'note')",
        f'{column("deleted_at")} IS NULL',
    ]
    params = [user_id]
    if not settings.get('include_unpublished'):
        conditions.append(f'{column("is_published")} = 1')
    if not settings.get('include_private'):
        conditions.append(f"{column('access_level')} = 'public'")

    if longterm:
        conditions.append(
            f'NOT EXISTS (SELECT 1 FROM companion_excluded_posts cep '
            f'WHERE cep.post_id = {column("id")} AND cep.user_id = ?)'
        )
        params.append(user_id)
        conditions.append(
            f'NOT EXISTS (SELECT 1 FROM companion_observation_posts cop '
            f'WHERE cop.post_id = {column("id")} AND cop.user_id = ? AND cop.status = \'noise\')'
        )
        params.append(user_id)
        category_ids = _int_list(settings.get('excluded_category_ids'))
        if category_ids:
            placeholders = ', '.join('?' for _ in category_ids)
            conditions.append(
                f"({column('category_id')} IS NULL OR {column('category_id')} NOT IN ({placeholders}))"
            )
            params.extend(category_ids)
        tag_ids = _int_list(settings.get('excluded_tag_ids'))
        if tag_ids:
            placeholders = ', '.join('?' for _ in tag_ids)
            conditions.append(
                f'NOT EXISTS (SELECT 1 FROM post_tags cpt '
                f'WHERE cpt.post_id = {column("id")} AND cpt.tag_id IN ({placeholders}))'
            )
            params.extend(tag_ids)
    return conditions, params
