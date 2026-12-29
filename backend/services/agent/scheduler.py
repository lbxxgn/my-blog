"""个人智能体定时调度器：多进程原子占位触发简报与到期提醒。

支持两种运行方式：
1. Web 进程内守护线程（默认随后台任务 worker 启动，每分钟 tick 一次）；
2. 外部 cron 每分钟执行 `python scripts/agent_scheduler.py --once --drain`（适合 systemd timer / crontab）。
"""

import logging
import threading

from backend.models.agent_platform import claim_due_reminders, claim_schedule_slot
from backend.models.db import get_db_context
from backend.utils.timezone import utc_now, local_now

logger = logging.getLogger(__name__)

_SCHEDULER_THREAD = None
_SCHEDULER_LOCK = threading.Lock()
WEEKLY_AUDIT_HHMM = '20:00'


def _hhmm_reached(now_local, hhmm_str):
    try:
        hh, mm = [int(x) for x in str(hhmm_str or '').split(':')[:2]]
        target = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except (ValueError, TypeError):
        return False
    return now_local >= target


def _eligible_user_ids():
    try:
        with get_db_context() as conn:
            rows = conn.execute(
                "SELECT user_id FROM companion_settings WHERE enabled = 1"
            ).fetchall()
        return [int(r['user_id']) for r in rows]
    except Exception as exc:
        logger.info('定时调度读取伴侣用户跳过: %s', exc)
        return []


def tick_due_jobs(now_local=None, now_utc=None):
    """执行一轮到点扫描：把到点任务原子占位后投递到 background_tasks 队列。"""
    from backend.models.agent_platform import finish_reminder_dispatch
    from backend.services.task_queue import enqueue

    now_local = now_local or local_now()
    now_utc = now_utc or utc_now()
    today_str = now_local.strftime('%Y-%m-%d')
    counts = {
        'reminders_queued': 0, 'briefings_queued': 0,
        'custom_tasks_queued': 0, 'proactive_queued': 0,
    }

    for rem in claim_due_reminders(limit=30, now_dt=now_utc):
        task_id = enqueue(
            'agent_reminder', {'reminder_id': rem['id']},
            dedupe_key=f"agent-reminder:{rem['id']}", max_attempts=3, priority=9,
        )
        if task_id is None:
            # 已有同 key 任务在队列中（说明已被其它进程接管），或队列表异常；
            # 若是异常则将提醒退回 pending 稍后重试（正在 pending 执行中的由 running/pending 任务继续处理）。
            with get_db_context() as conn:
                row = conn.execute('SELECT status FROM background_tasks WHERE kind=? AND dedupe_key=?',
                                   ('agent_reminder', f"agent-reminder:{rem['id']}")).fetchone()
            if not row:
                finish_reminder_dispatch(rem['id'], ok=False)
            else:
                finish_reminder_dispatch(rem['id'], ok=True)
        else:
            counts['reminders_queued'] += 1

    for user_id in _eligible_user_ids():
        from backend.models.agent_platform import get_agent_preferences
        prefs = get_agent_preferences(user_id)
        jobs = []
        if prefs.get('morning_briefing_enabled') and _hhmm_reached(now_local, prefs.get('morning_briefing_time')):
            jobs.append(('morning', today_str, prefs.get('morning_briefing_time')))
        if prefs.get('evening_review_enabled') and _hhmm_reached(now_local, prefs.get('evening_review_time')):
            jobs.append(('evening', today_str, prefs.get('evening_review_time')))
        if (prefs.get('weekly_audit_enabled') and now_local.weekday() == 6
                and _hhmm_reached(now_local, WEEKLY_AUDIT_HHMM)):
            iso = now_local.isocalendar()
            jobs.append(('weekly', f'{iso[0]}-W{iso[1]:02d}', WEEKLY_AUDIT_HHMM))

        for kind, run_key, _label in jobs:
            if not claim_schedule_slot(user_id, kind, run_key):
                continue
            task_id = enqueue(
                'agent_briefing',
                {'user_id': user_id, 'kind': kind, 'run_key': run_key},
                dedupe_key=f'agent-briefing:{user_id}:{kind}:{run_key}',
                max_attempts=2, priority=5,
            )
            if task_id is not None:
                counts['briefings_queued'] += 1
            else:
                # 入队失败（例如同 key 已在队列）：保留占位由已存在的任务执行；
                # 若队列表里确实没有对应行则释放占位以便下一分钟重试。
                with get_db_context() as conn:
                    row = conn.execute(
                        "SELECT id FROM background_tasks WHERE dedupe_key=? AND status IN ('pending','running')",
                        (f'agent-briefing:{user_id}:{kind}:{run_key}',),
                    ).fetchone()
                if not row:
                    with get_db_context() as conn:
                        conn.execute(
                            'DELETE FROM agent_schedule_runs WHERE user_id=? AND schedule_type=? AND run_key=?',
                            (user_id, kind, run_key),
                        )

    # 自定义自然语言周期任务
    from backend.models.agent_platform import list_all_enabled_scheduled_tasks
    try:
        custom_tasks = list_all_enabled_scheduled_tasks()
    except Exception as exc:
        logger.info('周期任务扫描跳过: %s', exc)
        custom_tasks = []
    for task in custom_tasks:
        if not _hhmm_reached(now_local, task.get('time_of_day')):
            continue
        if task.get('repeat_type') == 'weekly':
            weekdays = task.get('weekdays') or []
            if weekdays and now_local.weekday() not in weekdays:
                continue
        uid = task['user_id']
        run_key = f"{task['id']}:{today_str}"
        if not claim_schedule_slot(uid, 'custom_task', run_key):
            continue
        dedupe = f'agent-sched-task:{task["id"]}:{today_str}'
        task_id = enqueue(
            'agent_scheduled_task',
            {'user_id': uid, 'task_id': task['id'], 'run_key': run_key},
            dedupe_key=dedupe, max_attempts=2, priority=5,
        )
        if task_id is not None:
            counts['custom_tasks_queued'] += 1
        else:
            with get_db_context() as conn:
                row = conn.execute(
                    "SELECT id FROM background_tasks WHERE dedupe_key=? AND status IN ('pending','running')",
                    (dedupe,),
                ).fetchone()
            if not row:
                with get_db_context() as conn:
                    conn.execute(
                        'DELETE FROM agent_schedule_runs WHERE user_id=? AND schedule_type=? AND run_key=?',
                        (uid, 'custom_task', run_key),
                    )

    # 低频主动接话：不再依赖打开对话页才触发，定时器按小时限频预检，过门槛才入队（低优先级）
    for user_id in _eligible_user_ids():
        try:
            from backend.services.companion.living.proactive import pre_check_proactive_gate
            ok, _reason = pre_check_proactive_gate(user_id, now_local)
            if not ok:
                continue
        except Exception:
            continue
        hour_key = f'{today_str}-{now_local.hour:02d}'
        if not claim_schedule_slot(user_id, 'proactive_check', hour_key):
            continue
        dedupe = f'companion-proactive:{user_id}'
        task_id = enqueue(
            'companion_proactive', {'user_id': user_id},
            dedupe_key=dedupe, delay_seconds=5, priority=2,
        )
        if task_id is not None:
            counts['proactive_queued'] += 1
        else:
            with get_db_context() as conn:
                row = conn.execute(
                    "SELECT id FROM background_tasks WHERE dedupe_key=? AND status IN ('pending','running')",
                    (dedupe,),
                ).fetchone()
            if not row:
                with get_db_context() as conn:
                    conn.execute(
                        'DELETE FROM agent_schedule_runs WHERE user_id=? AND schedule_type=? AND run_key=?',
                        (user_id, 'proactive_check', hour_key),
                    )
    return counts


def run_due_and_drain_inline(app, max_tasks=50):
    """供 cron --once --drain 使用：扫描后同步执行到期后台任务（不依赖常驻 worker）。"""
    result = tick_due_jobs()
    from backend.services.task_queue import run_pending_tasks
    run_pending_tasks(app, max_tasks=max_tasks)
    return result


def _scheduler_loop(app, stop_event, interval):
    while not stop_event.is_set():
        try:
            tick_due_jobs()
        except Exception as exc:
            logger.warning('智能体定时调度 tick 失败: %s', exc)
        stop_event.wait(interval)


def start_agent_scheduler(app, interval=60):
    """在 Web 进程内启动每分钟调度守护线程（测试环境不启动）。"""
    import os
    import sys
    if os.environ.get('TESTING') == '1' or 'pytest' in sys.modules:
        return None
    global _SCHEDULER_THREAD
    with _SCHEDULER_LOCK:
        if _SCHEDULER_THREAD and _SCHEDULER_THREAD.is_alive():
            return _SCHEDULER_THREAD
        stop_event = threading.Event()
        t = threading.Thread(
            target=_scheduler_loop, args=(app, stop_event, interval),
            name='agent-scheduler', daemon=True,
        )
        t.start()
        _SCHEDULER_THREAD = t
        return t
