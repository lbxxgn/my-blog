"""个人伴侣：设置、长期线索、完整画像、连续对话、决策卡片与月度回顾。 - decisions"""

import json
from ..db import get_db_context

from .profile import (
    _mark_profile_stale,
)


DECISION_STATUSES = {'exploring', 'decided', 'reviewed'}


def _json_value(value, fallback):
    try:
        return json.loads(value or '')
    except (TypeError, json.JSONDecodeError):
        return fallback


def _decision_dict(row):
    decision = dict(row)
    decision['options'] = _json_value(decision.pop('options_json', '[]'), [])
    decision['analysis'] = _json_value(decision.pop('analysis_json', '{}'), {})
    decision['sources'] = _json_value(decision.pop('sources_json', '[]'), [])
    decision['blind_analysis'] = _json_value(decision.pop('blind_analysis_json', '{}'), {})
    decision.setdefault('falsifier_signal', '')
    decision.setdefault('prediction_confidence', 50)
    decision.setdefault('perspective_diff', '')
    return decision


def create_companion_decision(user_id, data):
    confidence = min(max(int(data.get('prediction_confidence', 50) or 50), 0), 100)
    with get_db_context() as conn:
        cursor = conn.execute(
            '''
            INSERT INTO companion_decisions (
                user_id, title, situation, options_json, status, analysis_json,
                sources_json, expected_outcome, risks, review_at, model, tokens_used,
                falsifier_signal, prediction_confidence, blind_analysis_json, perspective_diff
            ) VALUES (?, ?, ?, ?, 'exploring', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''',
            (
                user_id,
                data['title'],
                data['situation'],
                json.dumps(data['options'], ensure_ascii=False),
                json.dumps(data['analysis'], ensure_ascii=False),
                json.dumps(data.get('sources', []), ensure_ascii=False),
                data.get('expected_outcome', ''),
                data.get('risks', ''),
                data.get('review_at', ''),
                data.get('model'),
                data.get('tokens_used', 0),
                data.get('falsifier_signal', ''),
                confidence,
                json.dumps(data.get('blind_analysis', {}), ensure_ascii=False),
                data.get('perspective_diff', ''),
            ),
        )
        decision_id = cursor.lastrowid
        _mark_profile_stale(conn, user_id)
    return get_companion_decision(user_id, decision_id)


def get_companion_decision(user_id, decision_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM companion_decisions WHERE id = ? AND user_id = ?',
            (decision_id, user_id),
        ).fetchone()
    return _decision_dict(row) if row else None


def list_companion_decisions(user_id, status=None, limit=50):
    conditions = ['user_id = ?']
    params = [user_id]
    if status:
        conditions.append('status = ?')
        params.append(status)
    params.append(min(max(int(limit), 1), 200))
    with get_db_context() as conn:
        rows = conn.execute(
            f'''
            SELECT * FROM companion_decisions
            WHERE {' AND '.join(conditions)}
            ORDER BY CASE status
                WHEN 'decided' THEN 0 WHEN 'exploring' THEN 1 ELSE 2 END,
                CASE WHEN review_at = '' THEN 1 ELSE 0 END,
                review_at, updated_at DESC, id DESC
            LIMIT ?
            ''',
            params,
        ).fetchall()
    return [_decision_dict(row) for row in rows]


def list_companion_decisions_for_context(user_id, limit=12):
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT * FROM companion_decisions
            WHERE user_id = ? AND final_choice != ''
            ORDER BY CASE WHEN outcome != '' THEN 0 ELSE 1 END,
                     COALESCE(reviewed_at, updated_at) DESC, id DESC
            LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [_decision_dict(row) for row in rows]


def update_companion_decision(user_id, decision_id, data):
    allowed = {
        'title', 'situation', 'final_choice', 'choice_reason', 'expected_outcome',
        'risks', 'review_at', 'outcome', 'outcome_reflection', 'outcome_insight',
        'review_error', 'reviewed_at', 'status', 'falsifier_signal',
        'prediction_confidence', 'perspective_diff',
    }
    updates = []
    params = []
    for key, value in data.items():
        if key in allowed:
            updates.append(f'{key} = ?')
            params.append(value)
    if 'status' in data and data['status'] not in DECISION_STATUSES:
        raise ValueError('无效的决策状态')
    if not updates:
        return False
    updates.append('updated_at = CURRENT_TIMESTAMP')
    params.extend((decision_id, user_id))
    with get_db_context() as conn:
        cursor = conn.execute(
            f"UPDATE companion_decisions SET {', '.join(updates)} WHERE id = ? AND user_id = ?",
            params,
        )
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0


def delete_companion_decision(user_id, decision_id):
    with get_db_context() as conn:
        cursor = conn.execute(
            'DELETE FROM companion_decisions WHERE id = ? AND user_id = ?',
            (decision_id, user_id),
        )
        if cursor.rowcount:
            _mark_profile_stale(conn, user_id)
    return cursor.rowcount > 0
