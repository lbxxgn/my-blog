"""深度理解引擎的数据访问：只写新证据层，不覆盖原始文章和旧记忆。"""

from datetime import datetime
import json
import sqlite3

from .db import get_db_context
from .companion import build_companion_scope, _mark_profile_stale

__all__ = [
    'set_companion_post_excluded',
    'is_companion_post_excluded',
    'list_companion_excluded_posts',
    'add_companion_user_assertion',
    'list_companion_user_assertions',
    'list_companion_assertions_for_ai',
    'set_companion_user_assertion_status',
    'deactivate_memory_assertions',
    'ensure_confirmed_memory_assertions',
    'list_active_suppression_texts',
    'get_companion_observation_meta',
    'get_companion_observation_meta_map',
    'save_companion_observations',
    'mark_companion_observation_failed',
    'force_reinclude_companion_post',
    'list_companion_observations',
    'list_noise_companion_posts',
    'save_companion_hypothesis',
    'link_companion_hypothesis_evidence',
    'recalculate_companion_hypothesis',
    'set_companion_hypothesis_status',
    'list_companion_hypotheses',
    'get_companion_hypothesis',
    'create_companion_understanding_run',
    'get_active_companion_understanding_run',
    'get_companion_understanding_run',
    'get_latest_companion_understanding_run',
    'retire_deleted_source_hypotheses',
    'update_companion_understanding_run',
    'add_companion_run_progress',
    'get_companion_understanding_counts',
    'update_companion_conversation_summary',
    'count_companion_messages',
    'merge_companion_hypotheses',
    'list_all_linked_observation_ids',
]

OBSERVATION_KINDS = {
    'explicit_value', 'event', 'trigger', 'decision_reason', 'change', 'state',
}
SOURCE_CLASSES = {'self_reflection', 'life_event', 'opinion', 'mixed', 'technical', 'quote_repost', 'noise'}
ASSERTION_KINDS = {'statement', 'correction', 'boundary', 'state'}
ASSERTION_SOURCES = {'feedback', 'chat', 'post_chat', 'confirmed_memory', 'question', 'manual'}
HYPOTHESIS_STATUSES = {'candidate', 'supported', 'confirmed', 'contested', 'outdated', 'rejected'}
HYPOTHESIS_HORIZONS = {'long_term', 'stage', 'current'}
BASIS_KINDS = {'explicit', 'inferred'}
HYPOTHESIS_KINDS = {'pattern', 'loop', 'chapter'}
EVIDENCE_POLARITIES = {'support', 'counter', 'context', 'exception'}
LOOP_FIELDS = (
    'trigger', 'interpretation', 'impulse_action',
    'short_term_benefit', 'long_term_cost', 'protection_intent',
)


def _clean_loop(value):
    if isinstance(value, str):
        try:
            value = json.loads(value or '{}')
        except ValueError:
            value = {}
    if not isinstance(value, dict):
        return {}
    return {
        key: _clean(value.get(key), 240)
        for key in LOOP_FIELDS if _clean(value.get(key), 240)
    }


def _clean(value, max_length=2000):
    return ' '.join(str(value or '').split()).strip()[:max_length]


def set_companion_post_excluded(user_id, post_id, excluded=True):
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT id FROM posts WHERE id = ? AND author_id = ? AND post_type = 'blog' AND type IN ('post', 'note')",
            (post_id, user_id),
        ).fetchone()
        if not row:
            return False
        if excluded:
            conn.execute(
                'INSERT OR IGNORE INTO companion_excluded_posts (user_id, post_id) VALUES (?, ?)',
                (user_id, post_id),
            )
        else:
            conn.execute(
                'DELETE FROM companion_excluded_posts WHERE user_id = ? AND post_id = ?',
                (user_id, post_id),
            )
        _mark_profile_stale(conn, user_id)
    return True


def is_companion_post_excluded(user_id, post_id):
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT 1 FROM companion_excluded_posts WHERE user_id = ? AND post_id = ?',
                (user_id, post_id),
            ).fetchone()
    except sqlite3.OperationalError:
        return False
    return bool(row)


def list_companion_excluded_posts(user_id, limit=100):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT p.id, p.title, p.created_at, e.created_at AS excluded_at
            FROM companion_excluded_posts e
            JOIN posts p ON p.id = e.post_id
            WHERE e.user_id = ?
            ORDER BY e.created_at DESC, p.id DESC LIMIT ?
            ''',
            (user_id, min(max(int(limit), 1), 500)),
        ).fetchall()
    result = [dict(row) for row in rows]
    for item in result:
        item['url'] = f"/post/{item['id']}"
    return result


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


def get_companion_observation_meta(user_id, post_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_observation_posts WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        ).fetchone()
    return dict(row) if row else None


def get_companion_observation_meta_map(user_id):
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT * FROM companion_observation_posts WHERE user_id = ?', (user_id,),
        ).fetchall()
    return {row['post_id']: dict(row) for row in rows}


def save_companion_observations(user_id, post_id, content_hash, author_text, source_class,
                                noise_reason, importance, observations, observed_at):
    if source_class not in SOURCE_CLASSES:
        source_class = 'mixed'
    with get_db_context() as conn:
        owned = conn.execute(
            'SELECT id FROM posts WHERE id = ? AND author_id = ?',
            (post_id, user_id),
        ).fetchone()
        if not owned:
            raise ValueError('记录不存在或不属于当前用户')
        previous = conn.execute(
            'SELECT COUNT(*) AS cnt FROM companion_observations WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        ).fetchone()['cnt']
        conn.execute(
            'DELETE FROM companion_observations WHERE user_id = ? AND post_id = ?',
            (user_id, post_id),
        )
        inserted = 0
        for item in observations:
            kind = item.get('kind')
            summary = _clean(item.get('summary'), 500)
            quote = _clean(item.get('quote'), 500)
            situation = _clean(item.get('situation'), 300)
            if kind not in OBSERVATION_KINDS or not summary or not quote:
                continue
            if quote not in author_text:
                continue
            weight = item.get('weight', importance or 0.8)
            try:
                weight = min(max(float(weight), 0.05), 1.5)
            except (TypeError, ValueError):
                weight = 0.8
            cursor = conn.execute(
                '''
                INSERT OR IGNORE INTO companion_observations (
                    user_id, post_id, kind, summary, quote, situation,
                    source_class, weight, observed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''',
                (user_id, post_id, kind, summary, quote, situation, source_class, weight, observed_at),
            )
            inserted += cursor.rowcount
        status = 'noise' if source_class in ('technical', 'quote_repost', 'noise') and not inserted else 'done'
        conn.execute(
            '''
            INSERT INTO companion_observation_posts (
                user_id, post_id, content_hash, status, source_class,
                noise_reason, importance, force_include, error, analyzed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE((SELECT force_include FROM companion_observation_posts WHERE user_id = ? AND post_id = ?), 0), NULL, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id, post_id) DO UPDATE SET
                content_hash = excluded.content_hash,
                status = excluded.status,
                source_class = excluded.source_class,
                noise_reason = excluded.noise_reason,
                importance = excluded.importance,
                error = NULL,
                analyzed_at = CURRENT_TIMESTAMP
            ''',
            (
                user_id, post_id, content_hash, status, source_class,
                _clean(noise_reason, 300), float(importance or 0), user_id, post_id,
            ),
        )
        if inserted or previous:
            _mark_profile_stale(conn, user_id)
    return inserted, status


def mark_companion_observation_failed(user_id, post_id, content_hash, error):
    with get_db_context() as conn:
        conn.execute(
            '''
            INSERT INTO companion_observation_posts (
                user_id, post_id, content_hash, status, error, analyzed_at
            ) VALUES (?, ?, ?, 'failed', ?, CURRENT_TIMESTAMP)
            ON CONFLICT(user_id, post_id) DO UPDATE SET
                content_hash = excluded.content_hash,
                status = 'failed',
                error = excluded.error,
                analyzed_at = CURRENT_TIMESTAMP
            ''',
            (user_id, post_id, content_hash, str(error)[:500]),
        )


def force_reinclude_companion_post(user_id, post_id):
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT id FROM posts WHERE id = ? AND author_id = ? AND post_type = 'blog'",
            (post_id, user_id),
        ).fetchone()
        if not row:
            return False
        conn.execute(
            '''
            INSERT INTO companion_observation_posts (user_id, post_id, status, force_include, content_hash)
            VALUES (?, ?, 'pending', 1, '')
            ON CONFLICT(user_id, post_id) DO UPDATE SET
                status = 'pending', force_include = 1, content_hash = '', error = NULL
            ''',
            (user_id, post_id),
        )
    return True


def list_companion_observations(user_id, settings=None, limit=2000, post_ids=None):
    params = [user_id]
    if settings is not None:
        conditions, scope_params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
        where = ['o.user_id = ?'] + conditions
        params.extend(scope_params)
        sql_from = 'FROM companion_observations o JOIN posts p ON p.id = o.post_id'
    else:
        where = ['o.user_id = ?']
        sql_from = 'FROM companion_observations o'
    if post_ids is not None:
        ids = [int(value) for value in post_ids if isinstance(value, int) and value > 0][:1000]
        if not ids:
            return []
        placeholders = ', '.join('?' for _ in ids)
        column = 'o.post_id'
        where.append(f'{column} IN ({placeholders})')
        params.extend(ids)
    params.append(min(max(int(limit), 1), 10000))
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT o.* {sql_from} WHERE {' AND '.join(where)} ORDER BY o.observed_at DESC, o.id DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def list_noise_companion_posts(user_id, limit=50):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT m.post_id AS id, p.title, m.noise_reason, m.source_class, m.analyzed_at, m.force_include
            FROM companion_observation_posts m
            JOIN posts p ON p.id = m.post_id
            WHERE m.user_id = ? AND m.status = 'noise'
            ORDER BY m.analyzed_at DESC LIMIT ?
            ''',
            (user_id, min(max(int(limit), 1), 200)),
        ).fetchall()
    result = [dict(row) for row in rows]
    for item in result:
        item['url'] = f"/post/{item['id']}"
    return result


def save_companion_hypothesis(user_id, data):
    is_update = data.get('id') is not None
    fields = {}
    if 'basis_kind' in data or not is_update:
        fields['basis_kind'] = data.get('basis_kind') if data.get('basis_kind') in BASIS_KINDS else 'inferred'
    if 'horizon' in data or not is_update:
        fields['horizon'] = data.get('horizon') if data.get('horizon') in HYPOTHESIS_HORIZONS else 'stage'
    if 'hypothesis_kind' in data or not is_update:
        fields['hypothesis_kind'] = (
            data.get('hypothesis_kind') if data.get('hypothesis_kind') in HYPOTHESIS_KINDS else 'pattern')
    if 'statement' in data or not is_update:
        fields['statement'] = _clean(data.get('statement'), 600)
    if 'scope_condition' in data or not is_update:
        fields['scope_condition'] = _clean(data.get('scope_condition'), 400)
    if 'dimension' in data or not is_update:
        fields['dimension'] = _clean(data.get('dimension'), 60) or 'patterns'
    if 'loop' in data:
        fields['loop_json'] = json.dumps(_clean_loop(data.get('loop')), ensure_ascii=False)
    if not fields.get('statement') and not is_update:
        raise ValueError('假设表述不能为空')

    with get_db_context() as conn:
        hypothesis_id = data.get('id')
        if is_update:
            assignments = [f'{key} = ?' for key in fields]
            params = list(fields.values())
            assignments.append('updated_at = CURRENT_TIMESTAMP')
            params.extend((hypothesis_id, user_id))
            cursor = conn.execute(
                f"UPDATE companion_hypotheses SET {', '.join(assignments)} WHERE id = ? AND user_id = ?",
                params,
            )
            if not cursor.rowcount:
                raise ValueError('假设不存在')
        else:
            keys = list(fields.keys())
            cursor = conn.execute(
                f"INSERT INTO companion_hypotheses (user_id, {', '.join(keys)}) VALUES (?, {', '.join('?' for _ in keys)})",
                [user_id] + [fields[key] for key in keys],
            )
            hypothesis_id = cursor.lastrowid
        _mark_profile_stale(conn, user_id)
    return hypothesis_id


def link_companion_hypothesis_evidence(user_id, hypothesis_id, post_id, quote, polarity,
                                       situation='', weight=0.8, observed_at='', observation_id=None):
    if polarity not in EVIDENCE_POLARITIES:
        raise ValueError('无效的证据方向')
    quote = _clean(quote, 500)
    if not quote:
        return False
    try:
        weight = min(max(float(weight), 0.05), 2.0)
    except (TypeError, ValueError):
        weight = 0.8
    with get_db_context() as conn:
        owned = conn.execute(
            'SELECT id FROM companion_hypotheses WHERE id = ? AND user_id = ?',
            (hypothesis_id, user_id),
        ).fetchone()
        post = conn.execute(
            'SELECT id FROM posts WHERE id = ? AND author_id = ?', (post_id, user_id),
        ).fetchone()
        if not owned or not post:
            return False
        cursor = conn.execute(
            '''
            INSERT OR IGNORE INTO companion_hypothesis_evidence (
                hypothesis_id, user_id, post_id, observation_id, quote, situation,
                polarity, weight, observed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                hypothesis_id, user_id, post_id, observation_id, quote,
                _clean(situation, 300), polarity, weight, _clean(observed_at, 30),
            ),
        )
        conn.execute(
            'UPDATE companion_hypotheses SET updated_at = CURRENT_TIMESTAMP WHERE id = ?',
            (hypothesis_id,),
        )
        _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0


def _date_span_days(dates):
    parsed = []
    for value in dates:
        try:
            parsed.append(datetime.strptime(str(value)[:10], '%Y-%m-%d').date())
        except (TypeError, ValueError):
            continue
    if len(parsed) < 2:
        return 0
    return (max(parsed) - min(parsed)).days


def recalculate_companion_hypothesis(user_id, hypothesis_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_hypotheses WHERE id = ? AND user_id = ?',
            (hypothesis_id, user_id),
        ).fetchone()
        if not row:
            return None
        links = conn.execute(
            'SELECT polarity, weight, post_id, observed_at FROM companion_hypothesis_evidence WHERE hypothesis_id = ?',
            (hypothesis_id,),
        ).fetchall()
        is_chapter = row['hypothesis_kind'] == 'chapter'
        support_posts = {
            item['post_id'] for item in links
            if item['polarity'] == 'support' or (is_chapter and item['polarity'] == 'exception')
        }
        counter_posts = {item['post_id'] for item in links if item['polarity'] == 'counter'}
        exception_dates = {
            item['observed_at'][:10] for item in links
            if item['polarity'] == 'exception' and item['observed_at']
        }
        support_by_date = {}
        counter_by_date = {}
        for item in links:
            date_key = item['observed_at'][:10]
            if not date_key:
                continue
            if item['polarity'] == 'support' or (is_chapter and item['polarity'] == 'exception'):
                support_by_date[date_key] = max(support_by_date.get(date_key, 0.0), item['weight'])
            elif item['polarity'] == 'counter':
                counter_by_date[date_key] = max(counter_by_date.get(date_key, 0.0), item['weight'])
        support_dates = set(support_by_date)
        counter_dates = set(counter_by_date)
        # 同一日期摘多少句、写多少篇都只贡献一份权重；exception 是“另一条路的证据”，不算反例也不刷支持天数。
        support_weight = sum(support_by_date.values())
        counter_weight = sum(counter_by_date.values())
        days = sorted(d for d in (item['observed_at'][:10] for item in links
                                  if item['observed_at'] and (item['polarity'] in ('support', 'counter') or (is_chapter and item['polarity'] == 'exception'))) if d)
        span = _date_span_days(days)
        status = row['status']

        if status not in ('rejected', 'outdated'):
            strong_counter_for_confirmed = (
                counter_weight >= max(support_weight * 0.6, 1.2) and len(counter_dates) >= 2
            )
            contested = (
                counter_dates and support_posts and counter_weight >= max(support_weight * 0.45, 0.5)
            )
            if status == 'confirmed' and not strong_counter_for_confirmed:
                new_status = 'confirmed'
            elif strong_counter_for_confirmed or contested:
                new_status = 'contested'
            elif row['basis_kind'] == 'explicit' and support_posts:
                new_status = 'supported'
            elif (
                len(support_dates) >= 3 and span >= 14
                and support_weight >= max(counter_weight * 1.5, 1.5)
            ):
                new_status = 'supported'
            else:
                new_status = 'candidate'

            support_ratio = counter_weight / max(support_weight, 0.1)
            if new_status == 'confirmed' or (new_status == 'supported' and len(support_dates) >= 6 and span >= 45 and support_ratio < 0.25):
                confidence = 'high'
            elif new_status == 'supported':
                confidence = 'medium'
            else:
                confidence = 'low'
            status = new_status
        else:
            confidence = row['confidence_level']

        conn.execute(
            '''
            UPDATE companion_hypotheses
            SET status = ?, confidence_level = ?, support_count = ?, counter_count = ?,
                independent_days = ?, first_observed_at = ?, last_observed_at = ?,
                exception_count = ?, last_exception_at = ?,
                link_count_at_last_recalc = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''',
            (
                status, confidence, len(support_posts), len(counter_posts), len(support_dates),
                min(days) if days else None, max(days) if days else None,
                len(exception_dates), max(exception_dates) if exception_dates else None,
                len(links), hypothesis_id,
            ),
        )
        updated = conn.execute(
            'SELECT * FROM companion_hypotheses WHERE id = ?', (hypothesis_id,),
        ).fetchone()
        _mark_profile_stale(conn, user_id)
    return dict(updated)


def set_companion_hypothesis_status(user_id, hypothesis_id, status):
    if status not in HYPOTHESIS_STATUSES:
        raise ValueError('无效的假设状态')
    with get_db_context() as conn:
        cursor = conn.execute(
            'UPDATE companion_hypotheses SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
            (status, hypothesis_id, user_id),
        )
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0


def list_companion_hypotheses(user_id, statuses=None, limit=80, settings=None):
    params = [user_id]
    where = ['user_id = ?']
    if statuses:
        clean_statuses = [value for value in statuses if value in HYPOTHESIS_STATUSES]
        if not clean_statuses:
            return []
        placeholders = ', '.join('?' for _ in clean_statuses)
        where.append(f'status IN ({placeholders})')
        params.extend(clean_statuses)
    safe_limit = min(max(int(limit), 1), 500)
    params.append(safe_limit * 4 if settings is not None else safe_limit)
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM companion_hypotheses WHERE {' AND '.join(where)} ORDER BY CASE status WHEN 'contested' THEN 0 WHEN 'confirmed' THEN 1 WHEN 'supported' THEN 2 WHEN 'candidate' THEN 3 ELSE 4 END, updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
        hypotheses = [dict(row) for row in rows]
        if not hypotheses:
            return []
        ids = [item['id'] for item in hypotheses]
        placeholders = ', '.join('?' for _ in ids)
        evidence_rows = conn.execute(
            f'''
            SELECT e.*, p.title AS post_title, p.created_at AS post_created_at
            FROM companion_hypothesis_evidence e
            JOIN posts p ON p.id = e.post_id
            WHERE e.hypothesis_id IN ({placeholders}) AND e.user_id = ?
            ORDER BY CASE e.polarity WHEN 'counter' THEN 0 WHEN 'support' THEN 1 WHEN 'exception' THEN 2 ELSE 3 END, e.observed_at DESC, e.id DESC
            ''',
            (*ids, user_id),
        ).fetchall()
        if settings is not None:
            scope_conditions, scope_params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
            allowed_post_ids = {
                row[0] for row in conn.execute(
                    f"SELECT p.id FROM posts p WHERE {' AND '.join(scope_conditions)}",
                    scope_params,
                ).fetchall()
            }
        else:
            allowed_post_ids = None
    grouped = {hypothesis_id: [] for hypothesis_id in ids}
    exceptions_grouped = {hypothesis_id: [] for hypothesis_id in ids}
    totals = {hypothesis_id: 0 for hypothesis_id in ids}
    all_post_ids = {hypothesis_id: set() for hypothesis_id in ids}
    for row in evidence_rows:
        totals[row['hypothesis_id']] += 1
        all_post_ids[row['hypothesis_id']].add(row['post_id'])
        if allowed_post_ids is not None and row['post_id'] not in allowed_post_ids:
            continue
        item = dict(row)
        item['url'] = f"/post/{item['post_id']}"
        if item['polarity'] == 'exception' and len(exceptions_grouped[row['hypothesis_id']]) < 4:
            exceptions_grouped[row['hypothesis_id']].append(item)
        bucket = grouped[row['hypothesis_id']]
        if len(bucket) < 24:
            bucket.append(item)
    visible = []
    for item in hypotheses:
        if allowed_post_ids is not None and all_post_ids[item['id']] - allowed_post_ids:
            continue
        raw_loop = item.pop('loop_json', '{}')
        try:
            loop = json.loads(raw_loop or '{}')
        except ValueError:
            loop = {}
        item['loop'] = loop if isinstance(loop, dict) else {}
        item['evidence'] = grouped[item['id']]
        item['exception_evidence'] = exceptions_grouped[item['id']]
        item['evidence_total_count'] = totals[item['id']]
        visible.append(item)
        if len(visible) >= safe_limit:
            break
    return visible


def get_companion_hypothesis(user_id, hypothesis_id, settings=None):
    items = list_companion_hypotheses(user_id, statuses=list(HYPOTHESIS_STATUSES), limit=500, settings=settings)
    return next((item for item in items if item['id'] == hypothesis_id), None)


def retire_deleted_source_hypotheses(user_id):
    """软删除/硬删除来源消失后退休派生假设，并清理对应确认断言。"""
    retired = 0
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT DISTINCT e.hypothesis_id AS hid
            FROM companion_hypothesis_evidence e
            LEFT JOIN posts p ON p.id = e.post_id
            WHERE e.user_id = ? AND (p.id IS NULL OR p.deleted_at IS NOT NULL)
            ''',
            (user_id,),
        ).fetchall()
        for row in rows:
            hid = row['hid']
            conn.execute(
                '''
                DELETE FROM companion_hypothesis_evidence
                WHERE hypothesis_id = ? AND user_id = ? AND post_id IN (
                    SELECT e.post_id FROM companion_hypothesis_evidence e
                    LEFT JOIN posts p ON p.id = e.post_id
                    WHERE e.hypothesis_id = ? AND (p.id IS NULL OR p.deleted_at IS NOT NULL)
                )
                ''',
                (hid, user_id, hid),
            )
            conn.execute(
                "UPDATE companion_user_assertions SET status = 'superseded', updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND target_hypothesis_id = ? AND status = 'active'",
                (user_id, hid),
            )
            retired += conn.execute(
                "UPDATE companion_hypotheses SET status = 'outdated', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ? AND status != 'outdated'",
                (hid, user_id),
            ).rowcount
        if retired:
            _mark_profile_stale(conn, user_id)
    # 链接已清理后同步统计与 link_count，保留 outdated 状态。
    ids = [item['id'] for item in list_companion_hypotheses(user_id, statuses=['outdated'], limit=500)]
    for hid in ids:
        recalculate_companion_hypothesis(user_id, hid)
    return retired


def create_companion_understanding_run(user_id, days, total_posts):
    try:
        with get_db_context() as conn:
            cursor = conn.execute(
                '''
                INSERT INTO companion_understanding_runs (user_id, days, status, total_posts)
                VALUES (?, ?, 'pending', ?)
                ''',
                (user_id, int(days), int(total_posts)),
            )
            row = conn.execute(
                'SELECT * FROM companion_understanding_runs WHERE id = ?',
                (cursor.lastrowid,),
            ).fetchone()
        return dict(row)
    except sqlite3.IntegrityError:
        return None


def get_active_companion_understanding_run(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT * FROM companion_understanding_runs WHERE user_id = ? AND status IN ('pending', 'running') ORDER BY id DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def get_companion_understanding_run(user_id, run_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_understanding_runs WHERE id = ? AND user_id = ?',
            (run_id, user_id),
        ).fetchone()
    return dict(row) if row else None


def get_latest_companion_understanding_run(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_understanding_runs WHERE user_id = ? ORDER BY id DESC LIMIT 1',
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def update_companion_understanding_run(run_id, data):
    allowed = {'status', 'total_posts', 'error', 'days', 'cursor_id'}
    updates, params = [], []
    for key, value in data.items():
        if key in allowed:
            updates.append(f'{key} = ?')
            params.append(value)
    if not updates:
        return False
    updates.append('updated_at = CURRENT_TIMESTAMP')
    params.append(run_id)
    with get_db_context() as conn:
        cursor = conn.execute(
            f"UPDATE companion_understanding_runs SET {', '.join(updates)} WHERE id = ?",
            params,
        )
    return cursor.rowcount > 0


def add_companion_run_progress(run_id, processed=0, noise=0, failed=0, observations=0):
    with get_db_context() as conn:
        conn.execute(
            '''
            UPDATE companion_understanding_runs
            SET processed_posts = processed_posts + ?,
                noise_posts = noise_posts + ?,
                failed_posts = failed_posts + ?,
                observation_count = observation_count + ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            ''',
            (processed, noise, failed, observations, run_id),
        )


def get_companion_understanding_counts(user_id, settings):
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    where_scope = ' AND '.join(conditions)
    with get_db_context() as conn:
        observations = conn.execute(
            f'SELECT COUNT(*) FROM companion_observations o JOIN posts p ON p.id = o.post_id WHERE o.user_id = ? AND {where_scope}',
            [user_id, *params],
        ).fetchone()[0]
        meta_rows = conn.execute(
            'SELECT status, COUNT(*) AS cnt FROM companion_observation_posts WHERE user_id = ? GROUP BY status',
            (user_id,),
        ).fetchall()
        hyp_rows = conn.execute(
            'SELECT status, COUNT(*) AS cnt FROM companion_hypotheses WHERE user_id = ? GROUP BY status',
            (user_id,),
        ).fetchall()
        assertions = conn.execute(
            "SELECT COUNT(*) FROM companion_user_assertions WHERE user_id = ? AND status = 'active'",
            (user_id,),
        ).fetchone()[0]
    return {
        'observations': observations,
        'observation_posts': {row['status']: row['cnt'] for row in meta_rows},
        'hypotheses': {row['status']: row['cnt'] for row in hyp_rows},
        'assertions': assertions,
    }


def update_companion_conversation_summary(conversation_id, user_id, summary, until_id):
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            UPDATE companion_conversations
            SET summary_text = ?, summary_until_id = ?
            WHERE id = ? AND user_id = ?
            ''',
            (summary[:6000], int(until_id), conversation_id, user_id),
        )
    return cursor.rowcount > 0


def count_companion_messages(conversation_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT COUNT(*) AS cnt, MAX(id) AS max_id FROM companion_messages WHERE conversation_id = ?',
            (conversation_id,),
        ).fetchone()
    return row['cnt'], row['max_id'] or 0


def list_all_linked_observation_ids(user_id):
    """返回全部被现有假设引用的 observation_id，不受展示条数上限截断。"""
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT DISTINCT observation_id FROM companion_hypothesis_evidence WHERE user_id = ? AND observation_id IS NOT NULL',
            (user_id,),
        ).fetchall()
    return {row[0] for row in rows if row[0] is not None}


def merge_companion_hypotheses(user_id, source_id, target_id):
    """把 source 的证据并入 target（去重），source 标记为 outdated；不删除任何原始证据。"""
    source_id, target_id = int(source_id), int(target_id)
    if source_id == target_id:
        return False
    with get_db_context() as conn:
        owned = conn.execute(
            'SELECT COUNT(*) FROM companion_hypotheses WHERE user_id = ? AND id IN (?, ?)',
            (user_id, source_id, target_id),
        ).fetchone()[0]
        if owned != 2:
            raise ValueError('只能合并属于当前用户的假设')
        conn.execute(
            '''
            INSERT OR IGNORE INTO companion_hypothesis_evidence (
                hypothesis_id, user_id, post_id, observation_id, quote, situation,
                polarity, weight, observed_at
            )
            SELECT ?, user_id, post_id, observation_id, quote, situation,
                   polarity, weight, observed_at
            FROM companion_hypothesis_evidence
            WHERE hypothesis_id = ? AND user_id = ?
            ''',
            (target_id, source_id, user_id),
        )
        conn.execute(
            'DELETE FROM companion_hypothesis_evidence WHERE hypothesis_id = ? AND user_id = ?',
            (source_id, user_id),
        )
        conn.execute(
            "UPDATE companion_hypotheses SET status = 'outdated', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
            (source_id, user_id),
        )
        _mark_profile_stale(conn, user_id)
    recalculate_companion_hypothesis(user_id, target_id)
    return True
