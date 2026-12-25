"""伴侣 Agentic 长期记忆、混合召回、审计日志与气泡反馈。 - rollback"""

import json
from ..db import get_db_context

from .common import (
    _log_change,
    _parse_related,
    _set_state_conn,
)


def _public_log_row(row):
    data = {
        'id': row['id'], 'memory_id': row['memory_id'], 'action': row['action'],
        'actor': row['actor'], 'content': row['content'], 'reason': row['reason'],
        'created_at': row['created_at'], 'category': row['category'],
        'memory_status': row['memory_status'], 'batch_id': row['batch_id'] or '',
    }
    try:
        snap = json.loads(row['snapshot_json'] or '{}')
    except (TypeError, ValueError):
        snap = {}
    data['has_snapshot'] = bool(snap)
    return data


def list_agent_memory_logs(user_id, limit=40):
    limit = min(max(int(limit or 40), 1), 200)
    with get_db_context() as conn:
        rows = conn.execute(
            '''
            SELECT l.id, l.memory_id, l.action, l.actor, l.content, l.reason, l.created_at,
                   l.snapshot_json, l.batch_id,
                   m.category, m.status AS memory_status
            FROM companion_agent_memory_logs l
            LEFT JOIN companion_agent_memories m ON m.id = l.memory_id
            WHERE l.user_id = ?
            ORDER BY l.id DESC LIMIT ?
            ''',
            (user_id, limit),
        ).fetchall()
    return [_public_log_row(row) for row in rows]


def _restore_row_fields(conn, user_id, before):
    """按 before 快照恢复一行记忆的可变与状态字段。"""
    if not before or not before.get('id'):
        return
    conn.execute(
        '''
        UPDATE companion_agent_memories
        SET content = ?, category = ?, salience = ?, pinned = ?, status = ?,
            superseded_by = ?, condition = ?, helpful = ?, harmful = ?,
            related_ids = ?, evidence_quote = ?, example_user = ?, example_reply = ?,
            updated_at = CURRENT_TIMESTAMP
        WHERE id = ? AND user_id = ?
        ''',
        (
            before['content'], before['category'], before.get('salience', 5),
            int(bool(before.get('pinned'))), before.get('status', 'active'),
            before.get('superseded_by'), before.get('condition') or '',
            before.get('helpful') or 0, before.get('harmful') or 0,
            json.dumps(_parse_related(before.get('related_ids')), ensure_ascii=False),
            before.get('evidence_quote') or '',
            before.get('example_user') or '', before.get('example_reply') or '',
            before['id'], user_id,
        ),
    )


def _apply_snapshot_to_conn(conn, user_id, snap):
    """在给定事务内应用单个快照回滚（恢复 before / before_map，软归档 created_ids，恢复 core_before）。"""
    if not isinstance(snap, dict):
        return False
    applied = False
    before_map = snap.get('before_map')
    if isinstance(before_map, dict):
        for row in before_map.values():
            if isinstance(row, dict) and row.get('id'):
                _restore_row_fields(conn, user_id, row)
                applied = True
    elif isinstance(snap.get('before'), dict) and snap['before'].get('id'):
        _restore_row_fields(conn, user_id, snap['before'])
        applied = True

    created_ids = snap.get('created_ids') or []
    if isinstance(created_ids, list) and created_ids:
        clean_ids = []
        for i in created_ids:
            try:
                val = int(i)
            except (TypeError, ValueError):
                continue
            if val > 0:
                clean_ids.append(val)
        if clean_ids:
            ph = ', '.join('?' for _ in clean_ids)
            conn.execute(
                f"UPDATE companion_agent_memories SET status = 'archived', pinned = 0, updated_at = CURRENT_TIMESTAMP "
                f'WHERE user_id = ? AND id IN ({ph})',
                [user_id, *clean_ids],
            )
            applied = True

    if 'core_before' in snap:
        _set_state_conn(conn, user_id, 'core_profile', snap.get('core_before') or '')
        applied = True
    return applied


def rollback_agent_memory_log(user_id, log_id):
    """撤销某一条审计日志对应的变更（dream_batch 摘要日志自动整批回滚）。返回是否成功。"""
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT id, memory_id, action, batch_id, snapshot_json, content FROM companion_agent_memory_logs '
            'WHERE id = ? AND user_id = ?',
            (log_id, user_id),
        ).fetchone()
        if not row or row['action'] == 'rollback':
            return False
        if row['action'] == 'dream_batch' and row['batch_id']:
            # 转交整批回滚（在同事务内做：先把 dream_batch 快照和其余同批次行日志合并处理）
            return _rollback_batch_in_conn(conn, user_id, row['batch_id'], row)
        try:
            snap = json.loads(row['snapshot_json'] or '{}')
        except (TypeError, ValueError):
            snap = {}
        if not snap or snap.get('reverted'):
            return False
        if not _apply_snapshot_to_conn(conn, user_id, snap):
            return False
        snap['reverted'] = True
        conn.execute('UPDATE companion_agent_memory_logs SET snapshot_json = ? WHERE id = ? AND user_id = ?',
                     (json.dumps(snap, ensure_ascii=False), log_id, user_id))
        _log_change(conn, user_id, row['memory_id'], 'rollback', 'user', row['content'],
                    f'撤销了第 {log_id} 次记忆变更')
    return True


def _rollback_batch_in_conn(conn, user_id, batch_id, summary_row=None):
    """按 before_map 精确恢复整批改动，或按同批次子日志的 before 逆序恢复。"""
    batch_rows = conn.execute(
        "SELECT id, memory_id, action, snapshot_json FROM companion_agent_memory_logs "
        "WHERE user_id = ? AND batch_id = ? AND action != 'rollback' ORDER BY id DESC",
        (user_id, batch_id),
    ).fetchall()
    if summary_row is None:
        for r in batch_rows:
            if r['action'] == 'dream_batch':
                summary_row = r
                break
    restored_any = False
    if summary_row and summary_row['snapshot_json']:
        try:
            snap = json.loads(summary_row['snapshot_json'])
        except (TypeError, ValueError):
            snap = {}
        if snap and not snap.get('reverted') and _apply_snapshot_to_conn(conn, user_id, snap):
            snap['reverted'] = True
            conn.execute(
                'UPDATE companion_agent_memory_logs SET snapshot_json = ? WHERE id = ? AND user_id = ?',
                (json.dumps(snap, ensure_ascii=False), summary_row['id'], user_id),
            )
            restored_any = True
    else:
        for r in batch_rows:
            try:
                snap = json.loads(r['snapshot_json'] or '{}')
            except (TypeError, ValueError):
                snap = {}
            if snap and _apply_snapshot_to_conn(conn, user_id, snap):
                restored_any = True
    if not restored_any:
        return False
    _log_change(conn, user_id, None, 'rollback', 'user', f'回滚整理批次 {batch_id}',
                '撤销了这一批记忆自动整理的全部改动')
    return True


def rollback_memory_batch(user_id, batch_id):
    batch_id = str(batch_id or '').strip()[:64]
    if not batch_id:
        return False
    with get_db_context() as conn:
        return _rollback_batch_in_conn(conn, user_id, batch_id)
