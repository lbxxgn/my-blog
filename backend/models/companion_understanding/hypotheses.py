"""深度理解引擎的数据访问：只写新证据层，不覆盖原始文章和旧记忆。 - hypotheses"""

from datetime import datetime
import json
from ..db import get_db_context
from ..companion import build_companion_scope, _mark_profile_stale

from .common import (
    BASIS_KINDS,
    EVIDENCE_POLARITIES,
    HYPOTHESIS_HORIZONS,
    HYPOTHESIS_KINDS,
    HYPOTHESIS_STATUSES,
    _clean,
    _clean_loop,
)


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
