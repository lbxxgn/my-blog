"""深度理解引擎的数据访问：只写新证据层，不覆盖原始文章和旧记忆。 - assertions"""

from ..db import get_db_context
from ..companion import build_companion_scope, _mark_profile_stale

from .common import (
    ASSERTION_KINDS,
    ASSERTION_SOURCES,
    _clean,
)


def add_companion_user_assertion(user_id, content='', kind='statement', source='feedback',
                                 memory_id=None, target_hypothesis_id=None, reason_type='',
                                 suppressed_content='', supersede_previous=True):
    if kind not in ASSERTION_KINDS or source not in ASSERTION_SOURCES:
        raise ValueError('无效的断言类型或来源')
    content = _clean(content, 2000)
    suppressed = _clean(suppressed_content, 1200)
    if not content and not suppressed:
        raise ValueError('断言内容不能为空')

    with get_db_context() as conn:
        if memory_id is not None:
            owned = conn.execute(
                'SELECT id FROM companion_memories WHERE id = ? AND user_id = ?',
                (memory_id, user_id),
            ).fetchone()
            if not owned:
                raise ValueError('目标线索不存在')
        if target_hypothesis_id is not None:
            owned = conn.execute(
                'SELECT id FROM companion_hypotheses WHERE id = ? AND user_id = ?',
                (target_hypothesis_id, user_id),
            ).fetchone()
            if not owned:
                raise ValueError('目标理解假设不存在')

        if supersede_previous and (memory_id is not None or target_hypothesis_id is not None):
            conditions = ['user_id = ?', "status = 'active'"]
            params = [user_id]
            if memory_id is not None:
                conditions.append('memory_id = ?')
                params.append(memory_id)
            if target_hypothesis_id is not None:
                conditions.append('target_hypothesis_id = ?')
                params.append(target_hypothesis_id)
            conn.execute(
                f"UPDATE companion_user_assertions SET status = 'superseded', updated_at = CURRENT_TIMESTAMP WHERE {' AND '.join(conditions)}",
                params,
            )

        cursor = conn.execute(
            '''
            INSERT INTO companion_user_assertions (
                user_id, content, suppressed_content, kind, source,
                memory_id, target_hypothesis_id, reason_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                user_id, content, suppressed, kind, source,
                memory_id, target_hypothesis_id, _clean(reason_type, 50),
            ),
        )
        assertion_id = cursor.lastrowid
        _mark_profile_stale(conn, user_id)
        row = conn.execute(
            'SELECT * FROM companion_user_assertions WHERE id = ?',
            (assertion_id,),
        ).fetchone()
    return dict(row)


def list_companion_user_assertions(user_id, active_only=False, limit=200):
    conditions = ['user_id = ?']
    params = [user_id]
    if active_only:
        conditions.append("status = 'active'")
    params.append(min(max(int(limit), 1), 1000))
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM companion_user_assertions WHERE {' AND '.join(conditions)} ORDER BY updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def _has_allowed_memory_evidence(conn, user_id, memory_id, settings):
    conditions, params = build_companion_scope(user_id, settings, longterm=False, prefix='p.')
    sql = (
        'SELECT 1 FROM companion_memory_evidence e JOIN posts p ON p.id = e.post_id '
        f'WHERE e.memory_id = ? AND p.author_id = ? AND {" AND ".join(conditions)} LIMIT 1'
    )
    return bool(conn.execute(sql, [memory_id, user_id, *params]).fetchone())


def _has_allowed_hypothesis_evidence(conn, user_id, hypothesis_id, settings):
    conditions, params = build_companion_scope(user_id, settings, longterm=False, prefix='p.')
    sql = (
        'SELECT 1 FROM companion_hypothesis_evidence he JOIN posts p ON p.id = he.post_id '
        f'WHERE he.hypothesis_id = ? AND p.author_id = ? AND {" AND ".join(conditions)} LIMIT 1'
    )
    return bool(conn.execute(sql, [hypothesis_id, user_id, *params]).fetchone())


def _all_hypothesis_evidence_allowed(conn, user_id, hypothesis_id, settings):
    total = conn.execute(
        'SELECT COUNT(*) FROM companion_hypothesis_evidence WHERE hypothesis_id = ? AND user_id = ?',
        (hypothesis_id, user_id),
    ).fetchone()[0]
    if not total:
        return False
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    allowed = conn.execute(
        f'SELECT COUNT(*) FROM companion_hypothesis_evidence he JOIN posts p ON p.id = he.post_id WHERE he.hypothesis_id = ? AND he.user_id = ? AND {" AND ".join(conditions)}',
        [hypothesis_id, user_id, *params],
    ).fetchone()[0]
    return allowed == total


def list_companion_assertions_for_ai(user_id, settings, limit=60):
    """只返回当前权限允许送给模型的断言；旧来源被收回权限时不附带旧说法。"""
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT * FROM companion_user_assertions WHERE user_id = ? AND status = 'active' ORDER BY updated_at DESC, id DESC LIMIT 300",
            (user_id,),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            if item['source'] == 'confirmed_memory' and item['memory_id'] is not None:
                if not _has_allowed_memory_evidence(conn, user_id, item['memory_id'], settings):
                    continue
            if item['target_hypothesis_id'] is not None and item['kind'] == 'statement':
                target = conn.execute(
                    'SELECT status FROM companion_hypotheses WHERE id = ? AND user_id = ?',
                    (item['target_hypothesis_id'], user_id),
                ).fetchone()
                if (not target or target['status'] in ('outdated', 'rejected')
                        or not _all_hypothesis_evidence_allowed(conn, user_id, item['target_hypothesis_id'], settings)):
                    continue
            prompt_suppressed = ''
            if item['suppressed_content']:
                allowed = False
                if item['memory_id'] is not None:
                    allowed = _has_allowed_memory_evidence(conn, user_id, item['memory_id'], settings)
                elif item['target_hypothesis_id'] is not None:
                    allowed = _all_hypothesis_evidence_allowed(
                        conn, user_id, item['target_hypothesis_id'], settings)
                if allowed:
                    prompt_suppressed = item['suppressed_content']
            item['prompt_suppressed'] = prompt_suppressed
            result.append(item)
            if len(result) >= limit:
                break
    return result


def set_companion_user_assertion_status(user_id, assertion_id, status):
    if status not in ('active', 'superseded'):
        raise ValueError('无效的断言状态')
    with get_db_context() as conn:
        cursor = conn.execute(
            'UPDATE companion_user_assertions SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
            (status, assertion_id, user_id),
        )
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0


def deactivate_memory_assertions(user_id, memory_id):
    with get_db_context() as conn:
        cursor = conn.execute(
            "UPDATE companion_user_assertions SET status = 'superseded', updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND memory_id = ? AND status = 'active'",
            (user_id, memory_id),
        )
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount


def ensure_confirmed_memory_assertions(user_id):
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT id, content FROM companion_memories WHERE user_id = ? AND status = 'confirmed'",
            (user_id,),
        ).fetchall()
        inserted = 0
        for row in rows:
            cursor = conn.execute(
                '''
                INSERT OR IGNORE INTO companion_user_assertions (
                    user_id, content, kind, source, memory_id, reason_type
                ) VALUES (?, ?, 'statement', 'confirmed_memory', ?, 'user_confirmed')
                ''',
                (user_id, row['content'], row['id']),
            )
            inserted += cursor.rowcount
        if inserted:
            _mark_profile_stale(conn, user_id)
    return inserted


def list_active_suppression_texts(user_id):
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT suppressed_content FROM companion_user_assertions WHERE user_id = ? AND status = 'active' AND suppressed_content != ''",
            (user_id,),
        ).fetchall()
        rejected = conn.execute(
            "SELECT content FROM companion_memories WHERE user_id = ? AND status = 'rejected'",
            (user_id,),
        ).fetchall()
    values = [row['suppressed_content'] for row in rows] + [row['content'] for row in rejected]
    return list(dict.fromkeys(value for value in values if value))
