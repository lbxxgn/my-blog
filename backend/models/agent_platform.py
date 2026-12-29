"""个人智能体平台数据访问：运行审计、日常事件流 journal_entries、目标 goals、提醒与偏好。"""

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta

from backend.models.db import get_db_context
from backend.utils.timezone import DEFAULT_FMT, local_now, local_to_utc, utc_now, utc_to_local

logger = logging.getLogger(__name__)

JOURNAL_KINDS = ('moment', 'daily', 'review', 'decision')
GOAL_HORIZONS = ('year', 'quarter', 'month')
GOAL_STATUSES = ('proposed', 'active', 'paused', 'done', 'dropped')
NOTIFY_PROVIDERS = ('', 'webhook', 'serverchan', 'telegram')


def _journal_dict(row):
    if row is None:
        return None
    item = dict(row)
    try:
        item['tags'] = json.loads(item.pop('tags_json', None) or '[]')
    except (TypeError, json.JSONDecodeError):
        item['tags'] = []
        item.pop('tags_json', None)
    item['recorded_local'] = utc_to_local(item.get('recorded_at'), fmt='%Y-%m-%d %H:%M')
    return item


def _goal_dict(row):
    if row is None:
        return None
    item = dict(row)
    try:
        item['notes'] = json.loads(item.pop('notes_json', None) or '[]')
    except (TypeError, json.JSONDecodeError):
        item['notes'] = []
        item.pop('notes_json', None)
    return item


# ---------------------------------------------------------------------------
# 运行审计 agent_runs
# ---------------------------------------------------------------------------

def record_agent_run(user_id, trace_id, run_type='chat', usage=None, latency_ms=0,
                     status='ok', error=None, tool_calls=None, model=None,
                     provider=None, meta=None):
    """写入一次运行审计；任何失败只告警，绝不阻断主链路。返回 run id 或 None。"""
    usage = usage or {}
    tool_calls = tool_calls or []
    try:
        payload_tools = []
        for call in tool_calls[:20]:
            if isinstance(call, dict):
                payload_tools.append({
                    'name': str(call.get('name') or '')[:80],
                    'ok': bool(call.get('ok', True)),
                    'summary': str(call.get('summary') or call.get('arguments') or '')[:200],
                })
        meta_clean = {}
        for k, v in (meta or {}).items():
            meta_clean[str(k)[:40]] = v if isinstance(v, (int, float, bool)) else str(v)[:300]
        tokens_used = usage.get('tokens_used') or 0
        in_tokens = usage.get('input_tokens') or 0
        out_tokens = usage.get('output_tokens') or max(0, tokens_used - in_tokens)
        with get_db_context() as conn:
            cur = conn.execute(
                '''INSERT INTO agent_runs
                   (user_id, trace_id, run_type, model, provider, input_tokens, output_tokens,
                    cached_tokens, reasoning_tokens, cost, currency, latency_ms, status, error,
                    tool_calls_json, meta_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (
                    int(user_id), str(trace_id or '')[:64], str(run_type or 'chat')[:50],
                    str(model or usage.get('model') or '')[:120],
                    str(provider or '')[:60],
                    int(in_tokens or 0), int(out_tokens or 0),
                    int(usage.get('cached_tokens') or 0), int(usage.get('reasoning_tokens') or 0),
                    usage.get('cost') if isinstance(usage.get('cost'), (int, float)) else None,
                    str(usage.get('currency') or 'CNY')[:10],
                    max(0, int(latency_ms or 0)), str(status or 'ok')[:20],
                    str(error or '')[:500] if error else None,
                    json.dumps(payload_tools, ensure_ascii=False),
                    json.dumps(meta_clean, ensure_ascii=False),
                ),
            )
            return cur.lastrowid
    except Exception as exc:
        logger.warning('记录 agent_runs 审计失败（已忽略不影响主流程）: %s', exc)
        return None


def list_agent_runs(user_id, limit=50, run_type=None):
    limit = min(max(int(limit or 50), 1), 200)
    conditions = ['user_id = ?']
    params = [user_id]
    if run_type:
        conditions.append('run_type = ?')
        params.append(str(run_type)[:50])
    params.append(limit)
    try:
        with get_db_context() as conn:
            rows = conn.execute(
                f"SELECT * FROM agent_runs WHERE {' AND '.join(conditions)} ORDER BY id DESC LIMIT ?",
                params,
            ).fetchall()
    except sqlite3.OperationalError as exc:
        logger.warning('读取 agent_runs 失败: %s', exc)
        return []
    result = []
    for row in rows:
        item = dict(row)
        for field, target in (('tool_calls_json', 'tool_calls'), ('meta_json', 'meta')):
            try:
                item[target] = json.loads(item.pop(field) or ('[]' if target == 'tool_calls' else '{}'))
            except (TypeError, json.JSONDecodeError):
                item[target] = [] if target == 'tool_calls' else {}
        result.append(item)
    return result


def get_agent_run_summary(user_id, days=7):
    days = min(max(int(days or 7), 1), 90)
    since = (utc_now() - timedelta(days=days)).strftime(DEFAULT_FMT)
    try:
        with get_db_context() as conn:
            row = conn.execute(
                '''SELECT COUNT(*) AS total_runs,
                          SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END) AS failed_runs,
                          COALESCE(SUM(input_tokens + output_tokens), 0) AS tokens,
                          COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                          COALESCE(SUM(cost), 0) AS cost,
                          COALESCE(AVG(latency_ms), 0) AS avg_latency_ms
                   FROM agent_runs WHERE user_id = ? AND created_at >= ?''',
                (user_id, since),
            ).fetchone()
    except sqlite3.OperationalError:
        return {'days': days, 'total_runs': 0, 'failed_runs': 0, 'tokens': 0, 'cost': 0.0, 'avg_latency_ms': 0}
    data = dict(row) if row else {}
    return {
        'days': days,
        'total_runs': int(data.get('total_runs') or 0),
        'failed_runs': int(data.get('failed_runs') or 0),
        'tokens': int(data.get('tokens') or 0),
        'cached_tokens': int(data.get('cached_tokens') or 0),
        'cost': round(float(data.get('cost') or 0), 4),
        'avg_latency_ms': int(data.get('avg_latency_ms') or 0),
    }


# ---------------------------------------------------------------------------
# 日常事件流 journal_entries
# ---------------------------------------------------------------------------

def _sync_journal_fts(conn, entry_id, text):
    try:
        conn.execute('DELETE FROM journal_fts WHERE rowid = ?', (entry_id,))
        if text:
            conn.execute('INSERT INTO journal_fts(rowid, content) VALUES (?, ?)', (entry_id, text))
    except sqlite3.OperationalError as exc:
        logger.warning('同步 journal_fts 跳过: %s', exc)


def add_journal_entry(user_id, content, entry_date=None, kind='moment', raw_text=None,
                      source='web', mood='', energy=None, tags=None, audio_path='',
                      duration_sec=None, visibility='private', transcript_status='done',
                      recorded_at=None):
    """写入一条日常记录；10 分钟内同来源同文本去重。返回 (id, created)。"""
    clean = str(content or '').strip()
    raw = str(raw_text if raw_text is not None else clean or '').strip()
    if not clean and not raw:
        raise ValueError('记录内容不能为空')
    if len(clean) > 50000 or len(raw) > 50000:
        raise ValueError('单条记录过长（上限 50000 字）')
    kind = kind if kind in JOURNAL_KINDS else 'moment'
    mood = str(mood or '').strip()[:40]
    if energy is not None:
        try:
            energy = min(5, max(1, int(energy)))
        except (TypeError, ValueError):
            energy = None
    tag_list = []
    for tag in (tags or []):
        text = str(tag or '').strip().lstrip('#')[:30]
        if text and text not in tag_list:
            tag_list.append(text)
    tag_list = tag_list[:12]
    entry_date = (entry_date or local_now().strftime('%Y-%m-%d'))[:10]
    datetime.strptime(entry_date, '%Y-%m-%d')
    recorded_sql = recorded_at or utc_now().strftime(DEFAULT_FMT)

    with get_db_context() as conn:
        if clean and transcript_status == 'done':
            dup = conn.execute(
                '''SELECT id FROM journal_entries
                   WHERE user_id = ? AND source = ? AND clean_text = ? AND recorded_at >= ?
                   ORDER BY id DESC LIMIT 1''',
                (user_id, str(source or 'web')[:20], clean,
                 (utc_now() - timedelta(minutes=10)).strftime(DEFAULT_FMT)),
            ).fetchone()
            if dup:
                return dup['id'], False
        cur = conn.execute(
            '''INSERT INTO journal_entries
               (user_id, entry_date, recorded_at, kind, raw_text, clean_text, mood, energy,
                tags_json, source, audio_path, duration_sec, visibility, transcript_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (user_id, entry_date, recorded_sql, kind, raw or clean, clean or raw, mood, energy,
             json.dumps(tag_list, ensure_ascii=False), str(source or 'web')[:20],
             str(audio_path or '')[:500], duration_sec, str(visibility or 'private')[:20],
             str(transcript_status or 'done')[:20]),
        )
        entry_id = cur.lastrowid
        _sync_journal_fts(conn, entry_id, clean or raw)

    from backend.tasks.embedding_task import enqueue_embedding
    enqueue_embedding('journal', entry_id)
    return entry_id, True


def get_journal_entry(user_id, entry_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM journal_entries WHERE id = ? AND user_id = ?',
            (entry_id, user_id),
        ).fetchone()
    return _journal_dict(row)


def update_journal_entry(user_id, entry_id, clean_text=None, mood=None, energy=None, tags=None, kind=None):
    existing = get_journal_entry(user_id, entry_id)
    if not existing:
        return None
    clean = str(clean_text if clean_text is not None else existing['clean_text']).strip()
    if not clean:
        raise ValueError('记录内容不能为空')
    mood_val = str(mood if mood is not None else existing.get('mood') or '').strip()[:40]
    energy_val = energy if energy is not None else existing.get('energy')
    if energy_val is not None:
        energy_val = min(5, max(1, int(energy_val)))
    tag_list = existing.get('tags') or []
    if tags is not None:
        tag_list = []
        for tag in tags:
            text = str(tag or '').strip().lstrip('#')[:30]
            if text and text not in tag_list:
                tag_list.append(text)
        tag_list = tag_list[:12]
    kind_val = kind if kind in JOURNAL_KINDS else existing['kind']
    now_sql = utc_now().strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        conn.execute(
            '''UPDATE journal_entries
               SET clean_text = ?, mood = ?, energy = ?, tags_json = ?, kind = ?, updated_at = ?
               WHERE id = ? AND user_id = ?''',
            (clean, mood_val, energy_val, json.dumps(tag_list, ensure_ascii=False),
             kind_val, now_sql, entry_id, user_id),
        )
        _sync_journal_fts(conn, entry_id, clean)
    from backend.tasks.embedding_task import enqueue_embedding
    enqueue_embedding('journal', entry_id)
    return get_journal_entry(user_id, entry_id)


def list_journal_entries(user_id, start_date=None, end_date=None, kind=None,
                         limit=100, offset=0, desc=False):
    conditions = ['user_id = ?']
    params = [user_id]
    if start_date:
        conditions.append('entry_date >= ?')
        params.append(str(start_date)[:10])
    if end_date:
        conditions.append('entry_date <= ?')
        params.append(str(end_date)[:10])
    if kind:
        conditions.append('kind = ?')
        params.append(str(kind))
    order = 'entry_date DESC, id DESC' if desc else 'entry_date ASC, id ASC'
    limit = min(max(int(limit or 100), 1), 500)
    offset = max(0, int(offset or 0))
    params.extend([limit, offset])
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM journal_entries WHERE {' AND '.join(conditions)} "
            f"ORDER BY {order} LIMIT ? OFFSET ?",
            params,
        ).fetchall()
    return [_journal_dict(row) for row in rows]


# ---------------------------------------------------------------------------
# 目标 goals
# ---------------------------------------------------------------------------

def add_goal(user_id, title, horizon='quarter', status='active', metric='',
             target_value=None, current_value=0, start_at=None, end_at=None, note=''):
    title = str(title or '').strip()
    if not title:
        raise ValueError('目标标题不能为空')
    title = title[:120]
    horizon = horizon if horizon in GOAL_HORIZONS else 'quarter'
    status = status if status in GOAL_STATUSES else 'active'
    notes = []
    if note:
        notes.append({'at': utc_now().strftime(DEFAULT_FMT), 'text': str(note)[:300]})
    now_sql = utc_now().strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        if status in ('proposed', 'active'):
            dup = conn.execute(
                '''SELECT id FROM goals
                   WHERE user_id = ? AND title = ? AND status IN ('proposed', 'active')
                   ORDER BY id DESC LIMIT 1''',
                (user_id, title),
            ).fetchone()
            if dup:
                return dup['id'], False
        cur = conn.execute(
            '''INSERT INTO goals
               (user_id, title, horizon, status, metric, target_value, current_value,
                start_at, end_at, notes_json, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (user_id, title, horizon, status, str(metric or '').strip()[:60], target_value,
             current_value or 0, start_at, end_at, json.dumps(notes, ensure_ascii=False),
             now_sql, now_sql),
        )
        return cur.lastrowid, True


def get_goal(user_id, goal_id):
    with get_db_context() as conn:
        row = conn.execute('SELECT * FROM goals WHERE id = ? AND user_id = ?',
                           (goal_id, user_id)).fetchone()
    return _goal_dict(row)


def list_goals(user_id, statuses=None, limit=50):
    conditions = ['user_id = ?']
    params = [user_id]
    if statuses:
        if isinstance(statuses, str):
            statuses = [statuses]
        statuses = [s for s in statuses if s in GOAL_STATUSES]
        if statuses:
            ph = ', '.join('?' for _ in statuses)
            conditions.append(f'status IN ({ph})')
            params.extend(statuses)
    else:
        conditions.append("status != 'dropped'")
    limit = min(max(int(limit or 50), 1), 200)
    params.append(limit)
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM goals WHERE {' AND '.join(conditions)} "
            "ORDER BY CASE status WHEN 'active' THEN 0 WHEN 'proposed' THEN 1 ELSE 2 END, updated_at DESC LIMIT ?",
            params,
        ).fetchall()
    return [_goal_dict(row) for row in rows]


def update_goal(user_id, goal_id, status=None, title=None, target_value=None,
                current_value=None, append_note=None, metric=None):
    existing = get_goal(user_id, goal_id)
    if not existing:
        return None
    if status is not None and status not in GOAL_STATUSES:
        raise ValueError('无效的目标状态')
    new_title = str(title if title is not None else existing['title']).strip()[:120]
    if not new_title:
        raise ValueError('目标标题不能为空')
    notes = existing.get('notes') or []
    if append_note:
        notes.append({'at': utc_now().strftime(DEFAULT_FMT), 'text': str(append_note).strip()[:400]})
        notes = notes[-60:]
    now_sql = utc_now().strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        conn.execute(
            '''UPDATE goals
               SET title = ?, status = ?, target_value = ?, current_value = ?,
                   metric = ?, notes_json = ?, updated_at = ?
               WHERE id = ? AND user_id = ?''',
            (new_title,
             status if status is not None else existing['status'],
             target_value if target_value is not None else existing['target_value'],
             current_value if current_value is not None else existing['current_value'],
             str(metric if metric is not None else existing.get('metric') or '').strip()[:60],
             json.dumps(notes, ensure_ascii=False), now_sql, goal_id, user_id),
        )
    return get_goal(user_id, goal_id)


# ---------------------------------------------------------------------------
# 提醒 agent_reminders 与调度幂等 agent_schedule_runs
# ---------------------------------------------------------------------------

def parse_local_datetime(raw):
    """把用户/模型给出的本地时间字符串解析为 naive UTC 存储字符串；失败抛 ValueError。"""
    text = str(raw or '').strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y/%m/%d %H:%M', '%Y-%m-%d'):
        try:
            dt = datetime.strptime(text[:19], fmt)
            return local_to_utc(dt).strftime(DEFAULT_FMT), dt.strftime('%Y-%m-%d %H:%M')
        except ValueError:
            continue
    raise ValueError('时间格式不正确，请使用 YYYY-MM-DD HH:MM（本地时间）')


REMINDER_REPEAT_TYPES = ('none', 'daily', 'weekly')
_WEEKDAY_CN = '一二三四五六日'


def _normalize_weekdays(raw):
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or '[]')
        except ValueError:
            raw = [int(x) for x in re.split(r'[,，\s]+', raw.strip()) if x.isdigit()]
    if not isinstance(raw, (list, tuple, set)):
        return []
    out = []
    for w in raw:
        try:
            wi = int(w)
        except (TypeError, ValueError):
            continue
        if 0 <= wi <= 6 and wi not in out:
            out.append(wi)
    return sorted(out)


def repeat_label_for(repeat_type, repeat_weekdays):
    if repeat_type == 'daily':
        return '每天'
    if repeat_type == 'weekly':
        wds = _normalize_weekdays(repeat_weekdays)
        if wds:
            return '每周' + '、'.join(_WEEKDAY_CN[w] for w in wds)
        return '每周'
    return ''


def compute_next_remind_utc(remind_at_utc, repeat_type, repeat_weekdays=None, now_utc=None):
    """计算周期提醒下一次触发的 UTC 字符串；非周期或无法计算时返回 None。"""
    if repeat_type not in ('daily', 'weekly'):
        return None
    try:
        first_local_str = utc_to_local(remind_at_utc, fmt='%Y-%m-%d %H:%M')
        first_local = datetime.strptime(first_local_str, '%Y-%m-%d %H:%M')
    except (ValueError, TypeError):
        return None
    now_local = local_now() if now_utc is None else (now_utc + (local_now() - utc_now()))
    hh, mm = first_local.hour, first_local.minute
    if repeat_type == 'daily':
        candidate = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        while candidate <= now_local or candidate <= first_local:
            candidate = candidate + timedelta(days=1)
        return local_to_utc(candidate).strftime(DEFAULT_FMT)

    wds = _normalize_weekdays(repeat_weekdays) or [first_local.weekday()]
    for offset in range(8):
        day = (now_local + timedelta(days=offset)).date()
        if day.weekday() not in wds:
            continue
        candidate = datetime.combine(day, datetime.min.time()).replace(hour=hh, minute=mm)
        if candidate > now_local and candidate > first_local:
            return local_to_utc(candidate).strftime(DEFAULT_FMT)
    return None


def _decorate_reminder(row):
    item = dict(row)
    item['remind_local'] = utc_to_local(item.get('remind_at'), fmt='%Y-%m-%d %H:%M')
    item['repeat_type'] = item.get('repeat_type') or 'none'
    item['repeat_weekdays'] = _normalize_weekdays(item.get('repeat_weekdays'))
    item['repeat_label'] = repeat_label_for(item['repeat_type'], item['repeat_weekdays'])
    return item


def add_agent_reminder(user_id, content, remind_at_local, source='chat', repeat_type='none', repeat_weekdays=None):
    clean = str(content or '').strip()[:300]
    if not clean:
        raise ValueError('提醒内容不能为空')
    repeat_type = str(repeat_type or 'none').strip().lower()
    if repeat_type not in REMINDER_REPEAT_TYPES:
        raise ValueError('无效的提醒重复周期（只能是 none / daily / weekly）')
    if isinstance(remind_at_local, str):
        remind_utc, local_str = parse_local_datetime(remind_at_local)
    else:
        remind_utc, local_str = remind_at_local.strftime(DEFAULT_FMT), remind_at_local.strftime('%Y-%m-%d %H:%M')
    wds = _normalize_weekdays(repeat_weekdays)
    if repeat_type == 'weekly' and not wds:
        wds = [datetime.strptime(local_str, '%Y-%m-%d %H:%M').weekday()]
    if repeat_type == 'none':
        wds = []
    weekdays_json = json.dumps(wds, ensure_ascii=False)
    now_sql = utc_now().strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        dup = conn.execute(
            '''SELECT id FROM agent_reminders
               WHERE user_id = ? AND content = ? AND remind_at = ? AND status = 'pending'
                 AND COALESCE(repeat_type, 'none') = ? LIMIT 1''',
            (user_id, clean, remind_utc, repeat_type),
        ).fetchone()
        if dup:
            return dup['id'], False
        cur = conn.execute(
            '''INSERT INTO agent_reminders
               (user_id, content, remind_at, status, source, repeat_type, repeat_weekdays, created_at, updated_at)
               VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?)''',
            (user_id, clean, remind_utc, str(source or 'chat')[:30], repeat_type, weekdays_json, now_sql, now_sql),
        )
        return cur.lastrowid, True


def get_agent_reminder(reminder_id):
    with get_db_context() as conn:
        row = conn.execute('SELECT * FROM agent_reminders WHERE id = ?', (reminder_id,)).fetchone()
    return _decorate_reminder(row) if row else None


def list_agent_reminders(user_id, status=None, limit=50):
    conditions = ['user_id = ?']
    params = [user_id]
    if status:
        statuses = [status] if isinstance(status, str) else list(status)
        ph = ', '.join('?' for _ in statuses)
        conditions.append(f'status IN ({ph})')
        params.extend(statuses)
    limit = min(max(int(limit or 50), 1), 200)
    params.append(limit)
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM agent_reminders WHERE {' AND '.join(conditions)} "
            "ORDER BY CASE WHEN status IN ('pending','sending') THEN 0 ELSE 1 END, remind_at ASC LIMIT ?",
            params,
        ).fetchall()
    return [_decorate_reminder(row) for row in rows]


def update_agent_reminder_status(user_id, reminder_id, status):
    if status not in ('pending', 'done', 'cancelled'):
        raise ValueError('无效的提醒状态')
    now_sql = utc_now().strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        cur = conn.execute(
            "UPDATE agent_reminders SET status = ?, updated_at = ? WHERE id = ? AND user_id = ? AND status IN ('pending', 'sending')",
            (status, now_sql, reminder_id, user_id),
        )
        return cur.rowcount > 0


def claim_due_reminders(limit=30, now_dt=None):
    """原子领取到期未发送的提醒（多进程安全），并把超时 sending 重置回 pending。"""
    now_dt = now_dt or utc_now()
    now_sql = now_dt.strftime(DEFAULT_FMT)
    stale_sql = (now_dt - timedelta(minutes=10)).strftime(DEFAULT_FMT)
    claimed = []
    with get_db_context() as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute(
            "UPDATE agent_reminders SET status='pending', updated_at=? WHERE status='sending' AND updated_at < ?",
            (now_sql, stale_sql),
        )
        rows = conn.execute(
            "SELECT * FROM agent_reminders WHERE status='pending' AND remind_at <= ? ORDER BY remind_at ASC LIMIT ?",
            (now_sql, max(1, int(limit))),
        ).fetchall()
        for row in rows:
            cur = conn.execute(
                "UPDATE agent_reminders SET status='sending', updated_at=? WHERE id=? AND status='pending'",
                (now_sql, row['id']),
            )
            if cur.rowcount:
                claimed.append(_decorate_reminder(row))
    return claimed


def finish_reminder_dispatch(reminder_id, ok=True, now_dt=None):
    now_dt = now_dt or utc_now()
    now_sql = now_dt.strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        if not ok:
            conn.execute(
                "UPDATE agent_reminders SET status='pending', updated_at=? WHERE id=?",
                (now_sql, reminder_id),
            )
            return
        row = conn.execute(
            'SELECT remind_at, repeat_type, repeat_weekdays FROM agent_reminders WHERE id = ?',
            (reminder_id,),
        ).fetchone()
        next_utc = compute_next_remind_utc(
            row['remind_at'], row['repeat_type'] if row else 'none',
            row['repeat_weekdays'] if row else '[]', now_utc=now_dt,
        ) if row else None
        if next_utc:
            conn.execute(
                "UPDATE agent_reminders SET status='pending', remind_at=?, last_sent_at=?, sent_at=?, updated_at=? WHERE id=?",
                (next_utc, now_sql, now_sql, now_sql, reminder_id),
            )
        else:
            conn.execute(
                "UPDATE agent_reminders SET status='sent', last_sent_at=?, sent_at=?, updated_at=? WHERE id=?",
                (now_sql, now_sql, now_sql, reminder_id),
            )


def claim_schedule_slot(user_id, schedule_type, run_key):
    """按 (user, schedule_type, run_key) 原子占位；True 表示本次进程赢得触发权。"""
    with get_db_context() as conn:
        cur = conn.execute(
            'INSERT OR IGNORE INTO agent_schedule_runs (user_id, schedule_type, run_key, status) VALUES (?, ?, ?, \'queued\')',
            (user_id, str(schedule_type)[:40], str(run_key)[:80]),
        )
        return cur.rowcount > 0


def update_schedule_run(user_id, schedule_type, run_key, status, detail=''):
    with get_db_context() as conn:
        conn.execute(
            '''UPDATE agent_schedule_runs SET status = ?, detail = ?, updated_at = ?
               WHERE user_id = ? AND schedule_type = ? AND run_key = ?''',
            (status[:20], str(detail or '')[:500], utc_now().strftime(DEFAULT_FMT),
             user_id, schedule_type, run_key),
        )


# ---------------------------------------------------------------------------
# companion_settings 上的智能体偏好（模型分层、通知与简报时间）
# ---------------------------------------------------------------------------

_PREFERENCE_COLUMNS = (
    'fast_model', 'reason_model', 'asr_model', 'asr_base_url', 'notify_provider', 'notify_webhook_url',
    'notify_telegram_chat_id', 'morning_briefing_enabled', 'morning_briefing_time',
    'evening_review_enabled', 'evening_review_time', 'weekly_audit_enabled',
)


def get_agent_preferences(user_id):
    defaults = {
        'fast_model': '', 'reason_model': '', 'asr_model': '', 'asr_base_url': '',
        'notify_provider': '', 'notify_webhook_url': '', 'notify_telegram_chat_id': '',
        'morning_briefing_enabled': False, 'morning_briefing_time': '07:30',
        'evening_review_enabled': False, 'evening_review_time': '22:00',
        'weekly_audit_enabled': False,
    }
    try:
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT * FROM companion_settings WHERE user_id = ?', (user_id,),
            ).fetchone()
    except sqlite3.OperationalError:
        return defaults
    if not row:
        return defaults
    keys = set(row.keys())
    result = dict(defaults)
    for col in _PREFERENCE_COLUMNS:
        if col in keys and row[col] is not None:
            if col.endswith('_enabled'):
                result[col] = bool(row[col])
            else:
                result[col] = str(row[col])
    return result


def _valid_hhmm(value):
    text = str(value or '').strip()
    try:
        dt = datetime.strptime(text, '%H:%M')
        return dt.strftime('%H:%M')
    except ValueError:
        raise ValueError('时间格式应为 HH:MM') from None


def update_agent_preferences(user_id, **fields):
    current = get_agent_preferences(user_id)
    updates = {}
    for key in ('fast_model', 'reason_model', 'asr_model', 'asr_base_url'):
        if key in fields and fields[key] is not None:
            val = str(fields[key]).strip()
            if len(val) > 120 or '\n' in val or '\r' in val:
                raise ValueError('模型名称格式不正确')
            updates[key] = val
    if 'notify_provider' in fields and fields['notify_provider'] is not None:
        val = str(fields['notify_provider']).strip()
        if val not in NOTIFY_PROVIDERS:
            raise ValueError('无效的通知渠道')
        updates['notify_provider'] = val
    if 'notify_webhook_url' in fields and fields['notify_webhook_url'] is not None:
        url = str(fields['notify_webhook_url']).strip()
        if url and not url.startswith(('https://', 'http://')):
            prov = updates.get('notify_provider', current['notify_provider'])
            is_serverchan_key = prov == 'serverchan' and re.fullmatch(r'[A-Za-z0-9_-]{10,120}', url) is not None
            is_telegram_token = prov == 'telegram' and re.fullmatch(r'\d+:[A-Za-z0-9_-]{5,120}', url) is not None
            if not (is_serverchan_key or is_telegram_token):
                raise ValueError('通知地址需为 http(s) URL（Server酱可填 SendKey，Telegram 可填 Bot Token）')
        updates['notify_webhook_url'] = url[:500]
    if 'notify_telegram_chat_id' in fields and fields['notify_telegram_chat_id'] is not None:
        updates['notify_telegram_chat_id'] = str(fields['notify_telegram_chat_id']).strip()[:100]
    for key in ('morning_briefing_enabled', 'evening_review_enabled', 'weekly_audit_enabled'):
        if key in fields and fields[key] is not None:
            updates[key] = 1 if fields[key] else 0
    for key in ('morning_briefing_time', 'evening_review_time'):
        if key in fields and fields[key] is not None:
            updates[key] = _valid_hhmm(fields[key])

    merged = dict(current)
    merged.update(updates)
    with get_db_context() as conn:
        conn.execute(
            '''INSERT INTO companion_settings (user_id, morning_briefing_time, evening_review_time)
               VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO NOTHING''',
            (user_id, merged['morning_briefing_time'], merged['evening_review_time']),
        )
        for col, val in updates.items():
            conn.execute(
                f'UPDATE companion_settings SET {col} = ? WHERE user_id = ?',
                (val, user_id),
            )
    return get_agent_preferences(user_id)


# ---------------------------------------------------------------------------
# 自定义周期任务 agent_scheduled_tasks 与敏感操作确认令牌 agent_confirmations
# ---------------------------------------------------------------------------

TASK_REPEAT_TYPES = ('daily', 'weekly')


def _task_dict(row):
    if row is None:
        return None
    item = dict(row)
    item['weekdays'] = _normalize_weekdays(item.pop('weekdays_json', '[]'))
    item['push_enabled'] = bool(item.get('push_enabled'))
    item['enabled'] = bool(item.get('enabled'))
    item['repeat_label'] = (
        '每天' if item.get('repeat_type') == 'daily'
        else ('每周' + '、'.join(_WEEKDAY_CN[w] for w in item['weekdays']))
    )
    return item


def add_scheduled_task(user_id, title, prompt, repeat_type='daily', time_of_day='09:00',
                       weekdays=None, push_enabled=True, enabled=True):
    clean_prompt = str(prompt or '').strip()[:2000]
    if not clean_prompt:
        raise ValueError('周期任务指令不能为空')
    clean_title = str(title or '').strip()[:80] or clean_prompt[:24]
    repeat_type = str(repeat_type or 'daily').strip().lower()
    if repeat_type not in TASK_REPEAT_TYPES:
        raise ValueError('任务频率只能是 daily（每天）或 weekly（每周）')
    hhmm = _valid_hhmm(time_of_day)
    wds = _normalize_weekdays(weekdays)
    if repeat_type == 'weekly' and not wds:
        wds = [local_now().weekday()]
    if repeat_type == 'daily':
        wds = []
    now_sql = utc_now().strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        cur = conn.execute(
            '''INSERT INTO agent_scheduled_tasks
               (user_id, title, prompt, repeat_type, time_of_day, weekdays_json,
                push_enabled, enabled, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
            (user_id, clean_title, clean_prompt, repeat_type, hhmm, json.dumps(wds),
             1 if push_enabled else 0, 1 if enabled else 0, now_sql, now_sql),
        )
        return cur.lastrowid


def get_scheduled_task(user_id, task_id):
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM agent_scheduled_tasks WHERE id = ? AND user_id = ?',
            (task_id, user_id),
        ).fetchone()
    return _task_dict(row)


def list_scheduled_tasks(user_id, enabled_only=False):
    sql = 'SELECT * FROM agent_scheduled_tasks WHERE user_id = ?'
    params = [user_id]
    if enabled_only:
        sql += ' AND enabled = 1'
    sql += ' ORDER BY enabled DESC, time_of_day ASC, id DESC'
    with get_db_context() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_task_dict(r) for r in rows]


def list_all_enabled_scheduled_tasks():
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT * FROM agent_scheduled_tasks WHERE enabled = 1 ORDER BY time_of_day ASC, id ASC'
        ).fetchall()
    return [_task_dict(r) for r in rows]


def update_scheduled_task(user_id, task_id, **fields):
    current = get_scheduled_task(user_id, task_id)
    if not current:
        return None
    merged = {**current, **{k: v for k, v in fields.items() if v is not None}}
    clean_prompt = str(merged.get('prompt') or '').strip()[:2000]
    if not clean_prompt:
        raise ValueError('周期任务指令不能为空')
    clean_title = str(merged.get('title') or '').strip()[:80] or clean_prompt[:24]
    repeat_type = str(merged.get('repeat_type') or 'daily').strip().lower()
    if repeat_type not in TASK_REPEAT_TYPES:
        raise ValueError('任务频率只能是 daily（每天）或 weekly（每周）')
    hhmm = _valid_hhmm(merged.get('time_of_day'))
    wds = _normalize_weekdays(merged.get('weekdays'))
    if repeat_type == 'weekly' and not wds:
        wds = [local_now().weekday()]
    if repeat_type == 'daily':
        wds = []
    now_sql = utc_now().strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        conn.execute(
            '''UPDATE agent_scheduled_tasks
               SET title = ?, prompt = ?, repeat_type = ?, time_of_day = ?, weekdays_json = ?,
                   push_enabled = ?, enabled = ?, updated_at = ?
               WHERE id = ? AND user_id = ?''',
            (clean_title, clean_prompt, repeat_type, hhmm, json.dumps(wds),
             1 if merged.get('push_enabled') else 0, 1 if merged.get('enabled') else 0,
             now_sql, task_id, user_id),
        )
    return get_scheduled_task(user_id, task_id)


def delete_scheduled_task(user_id, task_id):
    with get_db_context() as conn:
        cur = conn.execute(
            'DELETE FROM agent_scheduled_tasks WHERE id = ? AND user_id = ?',
            (task_id, user_id),
        )
        return cur.rowcount > 0


def touch_scheduled_task_run(user_id, task_id, when_sql=None):
    with get_db_context() as conn:
        conn.execute(
            'UPDATE agent_scheduled_tasks SET last_run_at = ?, updated_at = ? WHERE id = ? AND user_id = ?',
            (when_sql or utc_now().strftime(DEFAULT_FMT), utc_now().strftime(DEFAULT_FMT), task_id, user_id),
        )


def create_agent_confirmation(user_id, action, target_id, ttl_minutes=30):
    import secrets
    token = secrets.token_urlsafe(24)
    now_dt = utc_now()
    now_sql = now_dt.strftime(DEFAULT_FMT)
    expires_sql = (now_dt + timedelta(minutes=max(1, min(int(ttl_minutes or 30), 1440)))).strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        conn.execute(
            '''INSERT INTO agent_confirmations (user_id, action, target_id, token, status, expires_at, created_at)
               VALUES (?, ?, ?, ?, 'pending', ?, ?)''',
            (user_id, str(action)[:40], int(target_id), token, expires_sql, now_sql),
        )
    return token


def get_agent_confirmation(user_id, token):
    clean = str(token or '').strip()
    if not clean or len(clean) > 120:
        return None
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM agent_confirmations WHERE user_id = ? AND token = ?',
            (user_id, clean),
        ).fetchone()
    return dict(row) if row else None


def consume_agent_confirmation(user_id, token):
    """原子把 pending 且未过期的令牌标为 consumed；成功返回令牌行，否则返回 None。"""
    clean = str(token or '').strip()
    if not clean or len(clean) > 120:
        return None
    now_dt = utc_now()
    now_sql = now_dt.strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        cur = conn.execute(
            "UPDATE agent_confirmations SET status = 'consumed', consumed_at = ? "
            "WHERE user_id = ? AND token = ? AND status = 'pending' AND expires_at > ?",
            (now_sql, user_id, clean, now_sql),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            'SELECT * FROM agent_confirmations WHERE user_id = ? AND token = ?',
            (user_id, clean),
        ).fetchone()
    return dict(row) if row else None
