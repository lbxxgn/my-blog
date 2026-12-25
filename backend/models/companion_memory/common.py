"""伴侣 Agentic 长期记忆、混合召回、审计日志与气泡反馈。 - common"""

import json
import math
from array import array
from datetime import datetime, timezone
from ..db import get_db_context


AGENT_MEMORY_CATEGORIES = {'fact', 'event', 'preference', 'relationship', 'style'}


AGENT_MEMORY_CATEGORY_LABELS = {
    'fact': '关于你',
    'event': '近况与计划',
    'preference': '喜好与雷点',
    'relationship': '我们的共同记忆',
    'style': '相处经验',
}


AGENT_MEMORY_SOURCES = {'chat_auto', 'agent_tool', 'feedback', 'manual', 'reflection', 'chat_explicit', 'dream'}


_PUBLIC_COLUMNS = (
    'id, user_id, category, content, keywords, salience, pinned, status, superseded_by, '
    'source, conversation_id, evidence_quote, example_user, example_reply, condition, '
    'helpful, harmful, related_ids, '
    'embedding_model, hit_count, last_used_at, last_confirmed_at, created_at, updated_at'
)


def _now_sql():
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')


def _age_days(value):
    if not value:
        return 0.0
    try:
        text = str(value).replace('T', ' ')[:19]
        dt = datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        return max(0.0, (now - dt).total_seconds() / 86400.0)
    except (TypeError, ValueError):
        return 0.0


def _clean(value, limit=300):
    text = ' '.join(str(value or '').split()).strip()
    return text[:limit]


def _clamp_salience(value, default=5):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(number, 1), 10)


def _pack_vector(vector):
    if not vector or not isinstance(vector, (list, tuple)):
        return None
    try:
        floats = [float(item) for item in vector[:4096]]
    except (TypeError, ValueError):
        return None
    if not floats:
        return None
    return array('f', floats).tobytes()


def _unpack_vector(blob):
    if not blob:
        return []
    arr = array('f')
    arr.frombytes(bytes(blob))
    return list(arr)


def _cosine(a, b):
    if not a or not b or len(a) != len(b):
        return None
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if not na or not nb:
        return None
    return dot / (math.sqrt(na) * math.sqrt(nb))


def _bigrams(text):
    """中英文混合特征：中文连续字符 2-gram + 英文/数字词，用于轻量词法召回。"""
    import re
    text = str(text or '').lower()
    words = re.findall(r'[a-z0-9]{2,}', text)
    cjk_runs = re.findall(r'[\u4e00-\u9fff]+', text)
    grams = set(words)
    for run in cjk_runs:
        if len(run) == 1:
            grams.add(run)
        for i in range(len(run) - 1):
            grams.add(run[i:i + 2])
    return grams


def _lexical_overlap(query_terms, doc_text):
    if not query_terms:
        return 0.0
    doc_terms = _bigrams(doc_text)
    if not doc_terms:
        return 0.0
    inter = len(query_terms & doc_terms)
    return inter / max(1.0, min(len(query_terms), len(doc_terms)))


def _parse_related(value):
    if isinstance(value, list):
        raw = value
    else:
        try:
            raw = json.loads(value or '[]')
        except (TypeError, ValueError):
            raw = []
    out = []
    if isinstance(raw, list):
        for item in raw:
            try:
                val = int(item)
            except (TypeError, ValueError):
                continue
            if val > 0 and val not in out:
                out.append(val)
    return out[:12]


def _row_to_dict(row, include_vector=False):
    if row is None:
        return None
    keys = row.keys() if hasattr(row, 'keys') else []
    data = {k: row[k] for k in keys if k not in ('embedding', 'snapshot_json')}
    if 'pinned' in data:
        data['pinned'] = bool(data['pinned'])
    if 'related_ids' in data:
        data['related_ids'] = _parse_related(data['related_ids'])
    data.setdefault('helpful', 0)
    data.setdefault('harmful', 0)
    data.setdefault('condition', '')
    data.setdefault('category_label', AGENT_MEMORY_CATEGORY_LABELS.get(data.get('category'), data.get('category', '')))
    if include_vector and 'embedding' in keys:
        data['_vector'] = _unpack_vector(row['embedding'])
    return data


def _fetch_full(conn, user_id, memory_id):
    row = conn.execute(
        f'SELECT {_PUBLIC_COLUMNS} FROM companion_agent_memories WHERE id = ? AND user_id = ?',
        (memory_id, user_id),
    ).fetchone()
    return _row_to_dict(row)


def _log_change(conn, user_id, memory_id, action, actor, content, reason,
                before=None, after=None, extra_snapshot=None, batch_id=''):
    snap = dict(extra_snapshot or {})
    if before is not None:
        snap['before'] = before
    if after is not None:
        snap['after'] = after
    snapshot_json = json.dumps(snap, ensure_ascii=False) if snap else ''
    cursor = conn.execute(
        '''
        INSERT INTO companion_agent_memory_logs
            (user_id, memory_id, action, actor, content, reason, snapshot_json, batch_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''',
        (
            user_id, memory_id, action, actor, _clean(content, 300), _clean(reason, 240),
            snapshot_json, str(batch_id or '')[:64],
        ),
    )
    return cursor.lastrowid


def _set_state_conn(conn, user_id, key, value):
    conn.execute(
        '''
        INSERT INTO companion_memory_state (user_id, key, value, updated_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(user_id, key) DO UPDATE SET value = excluded.value, updated_at = CURRENT_TIMESTAMP
        ''',
        (user_id, str(key)[:60], str(value or '')),
    )


def add_memory_audit_entry(user_id, action, content, reason='', actor='dream',
                           memory_id=None, extra_snapshot=None, batch_id=''):
    """写入一条带结构化快照的审计/批次摘要日志，供后台审计与一键回滚。"""
    with get_db_context() as conn:
        return _log_change(
            conn, user_id, memory_id, action, actor, content, reason,
            extra_snapshot=extra_snapshot, batch_id=batch_id,
        )


def get_memory_state(user_id, key, default=''):
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT value FROM companion_memory_state WHERE user_id = ? AND key = ?',
                (user_id, str(key)[:60]),
            ).fetchone()
    except Exception:
        return default
    return row['value'] if row else default


def set_memory_state(user_id, key, value):
    with get_db_context() as conn:
        _set_state_conn(conn, user_id, key, value)
    return True


def list_user_forget_tombstones(user_id, limit=200):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT content FROM companion_agent_memory_logs
            WHERE user_id = ? AND action = 'forget'
            ORDER BY id DESC LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [row['content'] for row in rows if row['content']]


def is_user_forgotten(user_id, content):
    content = _clean(content, 300)
    if not content:
        return False
    content_terms = _bigrams(content)
    for tomb in list_user_forget_tombstones(user_id):
        tomb_clean = _clean(tomb, 300)
        if not tomb_clean:
            continue
        if tomb_clean == content or (len(content) >= 8 and content in tomb_clean):
            return True
        if len(tomb_clean) >= 8 and tomb_clean in content:
            return True
        if len(content) >= 10 and _lexical_overlap(content_terms, tomb_clean) >= 0.72:
            return True
    return False
