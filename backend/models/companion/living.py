"""伴侣“活着的理解地图”数据访问：相处规则、AI 误读笔记、长期问题与主动回看频控。"""

from datetime import datetime, timedelta, timezone
import json

from backend.models.db import get_db_context

__all__ = [
    'add_companion_rule',
    'list_companion_rules',
    'set_companion_rule_status',
    'update_companion_rule_text',
    'record_companion_rule_feedback',
    'list_active_rules_for_prompt',
    'upsert_companion_misread',
    'list_companion_misreads',
    'set_companion_misread_status',
    'create_companion_thread',
    'list_companion_threads',
    'update_companion_thread',
    'get_companion_nudge_settings',
    'get_companion_nudge_topic',
    'list_companion_nudge_topics',
    'record_companion_nudge_sent',
    'snooze_companion_nudge_topic',
    'set_companion_nudge_topic_feedback',
]

RULE_STATUSES = {'active', 'proposed', 'superseded'}
RULE_SOURCE_TYPES = {'explicit', 'inferred'}
MISREAD_STATUSES = {'active', 'archived'}
THREAD_STATUSES = {'active', 'paused', 'resolved'}
MAX_ACTIVE_THREADS = 3


def _clean(value, limit=1000):
    return ' '.join(str(value or '').split()).strip()[:limit]


def _date_str(value):
    value = _clean(value, 20)
    if not value:
        return ''
    try:
        datetime.strptime(value[:10], '%Y-%m-%d')
    except ValueError:
        raise ValueError('日期格式应为 YYYY-MM-DD') from None
    return value[:10]


def _utc_now_sql():
    # naive UTC，与 SQLite CURRENT_TIMESTAMP 的存储口径一致
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')


def add_companion_rule(user_id, rule, condition='', source_type='explicit',
                       evidence_text='', status=None, priority=0):
    if source_type not in RULE_SOURCE_TYPES:
        raise ValueError('无效的规则来源')
    rule = _clean(rule, 600)
    if not rule:
        raise ValueError('规则内容不能为空')
    status = status or ('active' if source_type == 'explicit' else 'proposed')
    if status not in RULE_STATUSES:
        raise ValueError('无效的规则状态')
    condition = _clean(condition, 300)
    priority = min(max(int(priority or 0), -100), 100)
    with get_db_context() as conn:
        existing = conn.execute(
            "SELECT id, status FROM companion_interaction_rules WHERE user_id = ? AND status IN ('active', 'proposed') AND rule = ? ORDER BY id DESC LIMIT 1",
            (user_id, rule),
        ).fetchone()
        if existing:
            if status == 'active' and existing['status'] != 'active':
                conn.execute(
                    "UPDATE companion_interaction_rules SET status = 'active', condition = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?",
                    (condition, existing['id'], user_id),
                )
            row = conn.execute('SELECT * FROM companion_interaction_rules WHERE id = ?', (existing['id'],)).fetchone()
            return dict(row)
        cursor = conn.execute(
            '''
            INSERT INTO companion_interaction_rules (
                user_id, rule, condition, source_type, evidence_text, status, priority
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ''',
            (user_id, rule, condition, source_type, _clean(evidence_text, 600), status, priority),
        )
        row = conn.execute('SELECT * FROM companion_interaction_rules WHERE id = ?', (cursor.lastrowid,)).fetchone()
    return dict(row)


def list_companion_rules(user_id, status=None, limit=100):
    params = [user_id]
    where = ['user_id = ?']
    if status:
        raw_statuses = [status] if isinstance(status, str) else status
        statuses = [s for s in raw_statuses if s in RULE_STATUSES]
        if not statuses:
            return []
        where.append(f"status IN ({', '.join('?' for _ in statuses)})")
        params.extend(statuses)
    params.append(min(max(int(limit), 1), 500))
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM companion_interaction_rules WHERE {' AND '.join(where)} ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'proposed' THEN 1 ELSE 2 END, priority DESC, updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def list_active_rules_for_prompt(user_id, limit=12):
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT * FROM companion_interaction_rules WHERE user_id = ? AND status = 'active' ORDER BY priority DESC, updated_at DESC, id DESC LIMIT ?",
            (user_id, min(max(int(limit), 1), 40)),
        ).fetchall()
    return [dict(row) for row in rows]


def _owned_rule(conn, user_id, rule_id):
    row = conn.execute(
        'SELECT id FROM companion_interaction_rules WHERE id = ? AND user_id = ?',
        (rule_id, user_id),
    ).fetchone()
    if not row:
        raise ValueError('这条相处规则不存在')


def set_companion_rule_status(user_id, rule_id, status):
    if status not in RULE_STATUSES:
        raise ValueError('无效的规则状态')
    with get_db_context() as conn:
        _owned_rule(conn, user_id, rule_id)
        conn.execute(
            'UPDATE companion_interaction_rules SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
            (status, rule_id, user_id),
        )
    return True


def update_companion_rule_text(user_id, rule_id, rule, condition=None):
    rule = _clean(rule, 600)
    if not rule:
        raise ValueError('规则内容不能为空')
    with get_db_context() as conn:
        _owned_rule(conn, user_id, rule_id)
        if condition is None:
            conn.execute(
                'UPDATE companion_interaction_rules SET rule = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
                (rule, rule_id, user_id),
            )
        else:
            conn.execute(
                'UPDATE companion_interaction_rules SET rule = ?, condition = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
                (rule, _clean(condition, 300), rule_id, user_id),
            )
    return True


def record_companion_rule_feedback(user_id, rule_id, helpful=True):
    column = 'helpful_count' if helpful else 'harmful_count'
    with get_db_context() as conn:
        _owned_rule(conn, user_id, rule_id)
        conn.execute(
            f'UPDATE companion_interaction_rules SET {column} = {column} + 1, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
            (rule_id, user_id),
        )
        row = conn.execute('SELECT * FROM companion_interaction_rules WHERE id = ?', (rule_id,)).fetchone()
    return dict(row)


def upsert_companion_misread(user_id, mistaken_frame, corrected_frame, user_correction_quote='',
                             condition='', source_type='correction'):
    mistaken_frame = _clean(mistaken_frame, 600)
    corrected_frame = _clean(corrected_frame, 600)
    if not mistaken_frame or not corrected_frame:
        return None
    with get_db_context() as conn:
        existing = conn.execute(
            "SELECT * FROM companion_misreads WHERE user_id = ? AND mistaken_frame = ? ORDER BY id DESC LIMIT 1",
            (user_id, mistaken_frame),
        ).fetchone()
        if existing:
            conn.execute(
                '''
                UPDATE companion_misreads
                SET corrected_frame = ?, user_correction_quote = ?,
                    condition = CASE WHEN ? != '' THEN ? ELSE condition END,
                    occurrences = occurrences + 1, status = 'active',
                    source_type = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND user_id = ?
                ''',
                (
                    corrected_frame, _clean(user_correction_quote, 600),
                    _clean(condition, 300), _clean(condition, 300),
                    source_type if source_type in ('correction', 'bubble', 'inferred') else 'correction',
                    existing['id'], user_id,
                ),
            )
            row = conn.execute('SELECT * FROM companion_misreads WHERE id = ?', (existing['id'],)).fetchone()
            return dict(row)
        cursor = conn.execute(
            '''
            INSERT INTO companion_misreads (
                user_id, mistaken_frame, corrected_frame, user_correction_quote, condition, source_type
            ) VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (
                user_id, mistaken_frame, corrected_frame, _clean(user_correction_quote, 600),
                _clean(condition, 300), source_type if source_type in ('correction', 'bubble', 'inferred') else 'correction',
            ),
        )
        row = conn.execute('SELECT * FROM companion_misreads WHERE id = ?', (cursor.lastrowid,)).fetchone()
    return dict(row)


def list_companion_misreads(user_id, active_only=False, limit=60):
    where = ['user_id = ?']
    params = [user_id]
    if active_only:
        where.append("status = 'active'")
    params.append(min(max(int(limit), 1), 200))
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM companion_misreads WHERE {' AND '.join(where)} ORDER BY updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
    return [dict(row) for row in rows]


def set_companion_misread_status(user_id, misread_id, status):
    if status not in MISREAD_STATUSES:
        raise ValueError('无效的误读笔记状态')
    with get_db_context() as conn:
        cursor = conn.execute(
            'UPDATE companion_misreads SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ?',
            (status, misread_id, user_id),
        )
        if not cursor.rowcount:
            return False
    return True


def _owned_hypothesis_ids(conn, user_id, ids):
    clean = []
    for value in ids or []:
        if isinstance(value, bool):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in clean:
            clean.append(number)
    if not clean:
        return []
    rows = conn.execute(
        f"SELECT id FROM companion_hypotheses WHERE user_id = ? AND id IN ({', '.join('?' for _ in clean)})",
        [user_id, *clean],
    ).fetchall()
    owned = {row[0] for row in rows}
    return [number for number in clean if number in owned][:30]


def create_companion_thread(user_id, question, hypothesis_ids=None, next_follow_up_at='', status='active'):
    question = _clean(question, 300)
    if not question:
        raise ValueError('长期问题不能为空')
    if status not in THREAD_STATUSES:
        raise ValueError('无效的问题状态')
    follow_up = _date_str(next_follow_up_at)
    with get_db_context() as conn:
        if status == 'active':
            active_count = conn.execute(
                "SELECT COUNT(*) FROM companion_inquiry_threads WHERE user_id = ? AND status = 'active'",
                (user_id,),
            ).fetchone()[0]
            if active_count >= MAX_ACTIVE_THREADS:
                raise ValueError(f'最多同时推进 {MAX_ACTIVE_THREADS} 个长期问题；先把其中一个放一放或标记已有答案')
        owned_ids = _owned_hypothesis_ids(conn, user_id, hypothesis_ids)
        cursor = conn.execute(
            '''
            INSERT INTO companion_inquiry_threads (
                user_id, question, status, hypothesis_ids_json, next_follow_up_at, last_touched_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ''',
            (user_id, question, status, json.dumps(owned_ids, ensure_ascii=False), follow_up, _utc_now_sql()),
        )
        row = conn.execute('SELECT * FROM companion_inquiry_threads WHERE id = ?', (cursor.lastrowid,)).fetchone()
    return _thread_dict(row)


def _thread_dict(row):
    item = dict(row)
    try:
        ids = json.loads(item.pop('hypothesis_ids_json') or '[]')
    except ValueError:
        ids = []
    item['hypothesis_ids'] = ids if isinstance(ids, list) else []
    return item


def list_companion_threads(user_id, status=None, limit=30):
    where = ['user_id = ?']
    params = [user_id]
    if status:
        raw_statuses = [status] if isinstance(status, str) else status
        statuses = [s for s in raw_statuses if s in THREAD_STATUSES]
        if not statuses:
            return []
        where.append(f"status IN ({', '.join('?' for _ in statuses)})")
        params.extend(statuses)
    params.append(min(max(int(limit), 1), 100))
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM companion_inquiry_threads WHERE {' AND '.join(where)} ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END, updated_at DESC, id DESC LIMIT ?",
            params,
        ).fetchall()
    return [_thread_dict(row) for row in rows]


def update_companion_thread(user_id, thread_id, data):
    if not isinstance(data, dict):
        raise ValueError('请求格式不正确')
    updates = {}
    if 'question' in data:
        question = _clean(data.get('question'), 300)
        if not question:
            raise ValueError('长期问题不能为空')
        updates['question'] = question
    if 'status' in data:
        status = data.get('status')
        if status not in THREAD_STATUSES:
            raise ValueError('无效的问题状态')
        updates['status'] = status
    if 'next_follow_up_at' in data:
        updates['next_follow_up_at'] = _date_str(data.get('next_follow_up_at'))
    with get_db_context() as conn:
        current = conn.execute(
            'SELECT * FROM companion_inquiry_threads WHERE id = ? AND user_id = ?',
            (thread_id, user_id),
        ).fetchone()
        if not current:
            return None
        if updates.get('status') == 'active' and current['status'] != 'active':
            active_count = conn.execute(
                "SELECT COUNT(*) FROM companion_inquiry_threads WHERE user_id = ? AND status = 'active' AND id != ?",
                (user_id, thread_id),
            ).fetchone()[0]
            if active_count >= MAX_ACTIVE_THREADS:
                raise ValueError(f'最多同时推进 {MAX_ACTIVE_THREADS} 个长期问题')
        if 'hypothesis_ids' in data:
            updates['hypothesis_ids_json'] = json.dumps(
                _owned_hypothesis_ids(conn, user_id, data.get('hypothesis_ids')), ensure_ascii=False)
        if not updates:
            return _thread_dict(current)
        updates['last_touched_at'] = _utc_now_sql()
        assignments = [f'{key} = ?' for key in updates] + ['updated_at = CURRENT_TIMESTAMP']
        params = list(updates.values()) + [thread_id, user_id]
        conn.execute(
            f"UPDATE companion_inquiry_threads SET {', '.join(assignments)} WHERE id = ? AND user_id = ?",
            params,
        )
        row = conn.execute('SELECT * FROM companion_inquiry_threads WHERE id = ?', (thread_id,)).fetchone()
    return _thread_dict(row)


def get_companion_nudge_settings(user_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT proactive_enabled, last_proactive_at FROM companion_settings WHERE user_id = ?',
            (user_id,),
        ).fetchone()
    return {
        'proactive_enabled': bool(row['proactive_enabled']) if row and row['proactive_enabled'] is not None else True,
        'last_proactive_at': (row['last_proactive_at'] or '') if row else '',
    }


def get_companion_nudge_topic(user_id, topic_key):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_nudge_topics WHERE user_id = ? AND topic_key = ?',
            (user_id, _clean(topic_key, 200)),
        ).fetchone()
    return dict(row) if row else None


def list_companion_nudge_topics(user_id, limit=100):
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT * FROM companion_nudge_topics WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?',
            (user_id, min(max(int(limit), 1), 300)),
        ).fetchall()
    return [dict(row) for row in rows]


def _upsert_topic(conn, user_id, topic_key, topic_label=''):
    topic_key = _clean(topic_key, 200)
    conn.execute(
        'INSERT OR IGNORE INTO companion_nudge_topics (user_id, topic_key, topic_label) VALUES (?, ?, ?)',
        (user_id, topic_key, _clean(topic_label, 200)),
    )
    if topic_label:
        conn.execute(
            'UPDATE companion_nudge_topics SET topic_label = ? WHERE user_id = ? AND topic_key = ?',
            (_clean(topic_label, 200), user_id, topic_key),
        )


def record_companion_nudge_sent(user_id, topic_key, topic_label=''):
    now_sql = _utc_now_sql()
    with get_db_context() as conn:
        _upsert_topic(conn, user_id, topic_key, topic_label)
        conn.execute(
            "UPDATE companion_nudge_topics SET last_sent_at = ?, muted_until = '', updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND topic_key = ?",
            (now_sql, user_id, topic_key),
        )
        conn.execute(
            '''
            INSERT INTO companion_settings (user_id, enabled, last_proactive_at)
            VALUES (?, 0, ?)
            ON CONFLICT(user_id) DO UPDATE SET last_proactive_at = excluded.last_proactive_at
            ''',
            (user_id, now_sql),
        )
        if topic_key.startswith('thread_followup:'):
            try:
                thread_id = int(topic_key.split(':', 1)[1])
            except ValueError:
                thread_id = None
            if thread_id:
                conn.execute(
                    "UPDATE companion_inquiry_threads SET next_follow_up_at = '', last_touched_at = ? WHERE id = ? AND user_id = ?",
                    (now_sql, thread_id, user_id),
                )


def snooze_companion_nudge_topic(user_id, topic_key, days=3, topic_label=''):
    until_date = (datetime.now() + timedelta(days=int(days))).strftime('%Y-%m-%d')
    with get_db_context() as conn:
        _upsert_topic(conn, user_id, topic_key, topic_label)
        conn.execute(
            "UPDATE companion_nudge_topics SET muted_until = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND topic_key = ? AND muted = 0",
            (until_date, user_id, topic_key),
        )


def set_companion_nudge_topic_feedback(user_id, topic_key, action, topic_label=''):
    if action not in ('less', 'mute', 'unmute'):
        raise ValueError('无效的反馈动作')
    with get_db_context() as conn:
        _upsert_topic(conn, user_id, topic_key, topic_label)
        if action == 'less':
            until_date = (datetime.now() + timedelta(days=60)).strftime('%Y-%m-%d')
            conn.execute(
                "UPDATE companion_nudge_topics SET muted_until = ?, updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND topic_key = ?",
                (until_date, user_id, topic_key),
            )
        elif action == 'mute':
            conn.execute(
                "UPDATE companion_nudge_topics SET muted = 1, updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND topic_key = ?",
                (user_id, topic_key),
            )
        else:
            conn.execute(
                "UPDATE companion_nudge_topics SET muted = 0, muted_until = '', updated_at = CURRENT_TIMESTAMP WHERE user_id = ? AND topic_key = ?",
                (user_id, topic_key),
            )
        row = conn.execute(
            'SELECT * FROM companion_nudge_topics WHERE user_id = ? AND topic_key = ?',
            (user_id, topic_key),
        ).fetchone()
    return dict(row)
