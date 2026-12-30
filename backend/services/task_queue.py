"""轻量持久化后台任务队列（SQLite）。

用于替代进程内临时线程：任务落库，多 worker 通过 SQLite 事务抢占，
进程重启后可继续；失败的任务按指数退避重试。
"""
import json
import logging
import os
import sqlite3
import socket
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from backend.models import get_db_context

logger = logging.getLogger(__name__)

_worker_lock = threading.Lock()
_worker_thread = None
_WORKER_ID = f'{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}'
# 默认 15 分钟租约（大于 gunicorn --timeout 300s，避免存活长任务被重复领取）
LEASE_TIMEOUT_SECONDS = int(os.environ.get('TASK_LEASE_TIMEOUT_SECONDS', '900'))
# 定时发布后台检查间隔（秒）：由常驻任务队列 worker 驱动，不依赖页面访问
DUE_POSTS_CHECK_INTERVAL_SECONDS = float(os.environ.get('DUE_POSTS_CHECK_INTERVAL_SECONDS', '60'))


def _utcnow_naive():
    """当前 UTC 时间（naive，与 SQLite CURRENT_TIMESTAMP 的存储口径一致）。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _now_sql():
    return _utcnow_naive().strftime('%Y-%m-%d %H:%M:%S')


def enqueue(kind, payload, dedupe_key=None, delay_seconds=0, max_attempts=3, priority=5):
    """写入任务；重复 dedupe_key 返回 None。表不存在时返回 None。"""
    run_after = (_utcnow_naive() + timedelta(seconds=delay_seconds)).strftime('%Y-%m-%d %H:%M:%S')
    try:
        with get_db_context() as conn:
            cur = conn.execute(
                '''
                INSERT INTO background_tasks (kind, dedupe_key, payload, max_attempts, run_after, priority)
                VALUES (?, ?, ?, ?, ?, ?)
                ''',
                (kind, dedupe_key, json.dumps(payload, ensure_ascii=False), max_attempts, run_after, int(priority)),
            )
            return cur.lastrowid
    except sqlite3.IntegrityError as e:
        # 部分唯一索引拦截重复入队属于预期的合并控制流，不打 WARNING 误导排查
        logger.debug('跳过重复后台任务入队 kind=%s dedupe_key=%s: %s', kind, dedupe_key, e)
        return None
    except Exception as e:
        logger.warning('enqueue background task failed: %s', e)
        return None


def _reclaim_stale_running(conn):
    """回收租约超时的 running 任务；未超重试上限的重新排队，其余标记 failed 释放去重键。"""
    now = _now_sql()
    cutoff = (_utcnow_naive() - timedelta(seconds=LEASE_TIMEOUT_SECONDS)).strftime('%Y-%m-%d %H:%M:%S')
    conn.execute(
        '''UPDATE background_tasks
           SET status='failed', last_error='任务租约超时且已达最大重试次数',
               locked_at=NULL, locked_by=NULL, updated_at=?
           WHERE status='running' AND locked_at < ? AND attempts >= max_attempts''',
        (now, cutoff),
    )
    conn.execute(
        '''UPDATE background_tasks
           SET status='pending', run_after=?, last_error='任务租约超时，重新排队',
               locked_at=NULL, locked_by=NULL, updated_at=?
           WHERE status='running' AND locked_at < ? AND attempts < max_attempts''',
        (now, now, cutoff),
    )


def _has_work_or_stale_tasks(conn):
    """只读预检：队列空闲时不开启 BEGIN IMMEDIATE 写事务，避免每秒空抢写锁。"""
    now = _now_sql()
    cutoff = (_utcnow_naive() - timedelta(seconds=LEASE_TIMEOUT_SECONDS)).strftime('%Y-%m-%d %H:%M:%S')
    row = conn.execute(
        '''SELECT 1 FROM background_tasks
           WHERE (status = 'pending' AND run_after <= ? AND attempts < max_attempts)
              OR (status = 'running' AND locked_at < ?)
           LIMIT 1''',
        (now, cutoff),
    ).fetchone()
    return row is not None


def _claim_next():
    with get_db_context() as conn:
        if not _has_work_or_stale_tasks(conn):
            return None
    with get_db_context() as conn:
        conn.execute('BEGIN IMMEDIATE')
        _reclaim_stale_running(conn)
        row = conn.execute(
            '''
            SELECT * FROM background_tasks
            WHERE status = 'pending' AND run_after <= ? AND attempts < max_attempts
            ORDER BY priority DESC, run_after ASC, id ASC LIMIT 1
            ''',
            (_now_sql(),),
        ).fetchone()
        if not row:
            return None
        updated = conn.execute(
            '''
            UPDATE background_tasks
            SET status = 'running', attempts = attempts + 1,
                locked_at = ?, locked_by = ?, updated_at = ?
            WHERE id = ? AND status = 'pending'
            ''',
            (_now_sql(), _WORKER_ID, _now_sql(), row['id']),
        ).rowcount
        if not updated:
            return None
        task = dict(row)
        task['attempts'] += 1
        task['status'] = 'running'
        return task


def _finish(task, error=None):
    with get_db_context() as conn:
        if error is None:
            conn.execute(
                "UPDATE background_tasks SET status='done', last_error=NULL, locked_at=NULL, locked_by=NULL, updated_at=? WHERE id=?",
                (_now_sql(), task['id']),
            )
            return
        attempts = task['attempts']
        max_attempts = task['max_attempts']
        if attempts >= max_attempts:
            conn.execute(
                "UPDATE background_tasks SET status='failed', last_error=?, locked_at=NULL, locked_by=NULL, updated_at=? WHERE id=?",
                (str(error)[:2000], _now_sql(), task['id']),
            )
        else:
            delay = min(300, 2 ** attempts)
            run_after = (_utcnow_naive() + timedelta(seconds=delay)).strftime('%Y-%m-%d %H:%M:%S')
            conn.execute(
                '''UPDATE background_tasks
                   SET status='pending', last_error=?, run_after=?, locked_at=NULL, locked_by=NULL, updated_at=?
                   WHERE id=?''',
                (str(error)[:2000], run_after, _now_sql(), task['id']),
            )


def _handle_review_weekly(app, payload, task):
    from backend.services.weekly_review import run_weekly_review
    return run_weekly_review(app, payload['user_id'])


def _handle_ai_title(app, payload, task):
    from backend.services.post_ai import run_ai_title
    return run_ai_title(
        app, payload['post_id'], payload.get('content', ''), payload['user_id']
    )


def _handle_embedding(app, payload, task):
    from backend.tasks.embedding_task import process_embedding
    return process_embedding(payload['source_type'], payload['source_id'])


def _handle_companion_monthly(app, payload, task):
    from backend.services.companion.review import process_monthly_review
    return process_monthly_review(payload['user_id'], payload['period'])


def _handle_companion_profile(app, payload, task):
    from backend.services.companion.profile import process_companion_profile
    return process_companion_profile(payload['user_id'])


def _handle_companion_summary(app, payload, task):
    from backend.services.companion.understanding.deep_chat import process_conversation_summary
    return process_conversation_summary(payload['user_id'], payload['conversation_id'])


def _handle_companion_observe(app, payload, task):
    from backend.tasks.companion_understanding_task import process_observation_task
    return process_observation_task(payload['user_id'], payload['post_id'])


def _handle_companion_consolidate(app, payload, task):
    from backend.tasks.companion_understanding_task import process_consolidation_task
    return process_consolidation_task(payload['user_id'])


def _handle_companion_backfill_batch(app, payload, task):
    from backend.tasks.companion_understanding_task import process_backfill_batch_task
    return process_backfill_batch_task(
        payload['run_id'], attempts=task['attempts'], max_attempts=task['max_attempts']
    )


def _handle_companion_proactive(app, payload, task):
    from backend.tasks.companion_understanding_task import process_proactive_task
    return process_proactive_task(payload['user_id'])


def _handle_companion_memory_reflect(app, payload, task):
    from backend.services.companion.memory import run_memory_reflection_task
    return run_memory_reflection_task(
        payload['user_id'], payload.get('user_message', ''),
        payload.get('assistant_reply', ''), payload.get('conversation_id'),
        prior_tool_actions=payload.get('prior_tool_actions'))


def _handle_companion_memory_dream(app, payload, task):
    from backend.services.companion.dream import run_memory_dream_task
    return run_memory_dream_task(payload['user_id'])


def _handle_agent_briefing(app, payload, task):
    from backend.services.agent.briefings import run_scheduled_briefing_task
    return run_scheduled_briefing_task(payload['user_id'], payload['kind'], payload.get('run_key'))


def _handle_agent_reminder(app, payload, task):
    from backend.services.agent.notify import dispatch_reminder_by_id
    return dispatch_reminder_by_id(payload['reminder_id'])


def _handle_agent_scheduled_task(app, payload, task):
    from backend.services.agent.autonomy import run_scheduled_task_background
    return run_scheduled_task_background(
        payload['user_id'], payload['task_id'], run_key=payload.get('run_key'))


# kind -> handler(app, payload, task)。处理器内使用局部 import，方便测试 monkeypatch 目标模块属性，
# 也避免队列模块在 import 阶段拉起全部 AI / 智能体依赖。队列层只调 services 与 tasks，绝不反向 import routes。
TASK_HANDLERS = {
    'review_weekly': _handle_review_weekly,
    'ai_title': _handle_ai_title,
    'embedding': _handle_embedding,
    'companion_monthly': _handle_companion_monthly,
    'companion_profile': _handle_companion_profile,
    'companion_summary': _handle_companion_summary,
    'companion_observe': _handle_companion_observe,
    'companion_consolidate': _handle_companion_consolidate,
    'companion_backfill_batch': _handle_companion_backfill_batch,
    'companion_proactive': _handle_companion_proactive,
    'companion_memory_reflect': _handle_companion_memory_reflect,
    'companion_memory_dream': _handle_companion_memory_dream,
    'agent_briefing': _handle_agent_briefing,
    'agent_reminder': _handle_agent_reminder,
    'agent_scheduled_task': _handle_agent_scheduled_task,
}


def register_task_handler(kind, handler, *, replace=False):
    """注册后台任务处理器；默认不允许覆盖已有 kind，避免意外顶掉内置任务。"""
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError('task kind must be a non-empty string')
    if not callable(handler):
        raise TypeError('task handler must be callable')
    if not replace and kind in TASK_HANDLERS:
        raise ValueError(f'task handler already registered: {kind}')
    TASK_HANDLERS[kind] = handler


def _run_task(app, task):
    kind = task['kind']
    handler = TASK_HANDLERS.get(kind)
    if handler is None:
        raise ValueError(f'unknown task kind: {kind}')
    payload = json.loads(task['payload'])
    return handler(app, payload, task)


def _worker_loop(app, stop_event, interval, due_posts_interval=None):
    due_interval = (
        DUE_POSTS_CHECK_INTERVAL_SECONDS if due_posts_interval is None else due_posts_interval
    )
    last_due_check = None  # None 使 worker 启动后立刻补偿检查一次停机期间到期的文章
    while not stop_event.is_set():
        now_mono = time.monotonic()
        if last_due_check is None or (now_mono - last_due_check) >= due_interval:
            last_due_check = now_mono
            try:
                from backend.models import publish_due_posts
                publish_due_posts()
            except Exception as exc:
                logger.warning('scheduled posts check failed: %s', exc)

        task = None
        try:
            task = _claim_next()
            if task is None:
                stop_event.wait(interval)
                continue
            try:
                _run_task(app, task)
                _finish(task)
            except Exception as e:
                logger.warning('background task %s failed: %s', task['id'], e)
                _finish(task, e)
        except Exception as e:
            logger.warning('background task worker loop error: %s', e)
            stop_event.wait(interval)


def run_pending_tasks(app, max_tasks=100):
    """同步执行当前可领取的任务（测试/运维手动排空队列用）。"""
    for _ in range(max_tasks):
        task = _claim_next()
        if task is None:
            return
        try:
            _run_task(app, task)
            _finish(task)
        except Exception as e:
            _finish(task, e)


def start_worker(app, interval=1.0):
    """每个进程启动一个 worker；多进程通过 SQLite 抢占保证只执行一次。"""
    global _worker_thread
    try:
        with get_db_context() as conn:
            ready = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='background_tasks'"
            ).fetchone()
        if not ready:
            logger.info('background_tasks 表不存在，跳过任务 worker')
            return None
    except Exception as e:
        logger.warning('检查 background_tasks 失败，跳过任务 worker: %s', e)
        return None
    with _worker_lock:
        if _worker_thread and _worker_thread.is_alive():
            return _worker_thread
        stop_event = threading.Event()
        thread = threading.Thread(
            target=_worker_loop, args=(app, stop_event, interval),
            name='background-task-worker', daemon=True,
        )
        thread.start()
        _worker_thread = thread
        return thread
