"""P1-9 回归：定时发布由后台周期驱动、保留预定发布时间并触发发布副作用。"""
import threading
import time

from backend.models import create_post, get_db_context, get_post_by_id, publish_due_posts
from backend.services.task_queue import _worker_loop


def _set_schedule(post_id, publish_at_sql, created_at_sql=None):
    with get_db_context() as conn:
        conn.execute('UPDATE posts SET publish_at = ? WHERE id = ?', (publish_at_sql, post_id))
        if created_at_sql:
            conn.execute('UPDATE posts SET created_at = ?, updated_at = ? WHERE id = ?',
                         (created_at_sql, created_at_sql, post_id))
        conn.commit()


def _clear_queue_rows():
    with get_db_context() as conn:
        conn.execute('DELETE FROM background_tasks')
        conn.commit()


def test_due_post_published_with_scheduled_time_not_trigger_time(test_admin_user, temp_db):
    post_id = create_post('活动预告定时稿', '<p>今晚八点准时开始</p>', False, None, test_admin_user['id'])
    _clear_queue_rows()
    # 3 天前写的草稿，预定 10 分钟前（UTC）发布
    old_draft_time = '2026-12-27 03:00:00'
    scheduled_time = '2026-12-30 03:00:00'
    # 把预定时间设为相对当前时间的 5 分钟前，确保一定已到期
    with get_db_context() as conn:
        sched_row = conn.execute("SELECT datetime('now', '-5 minutes')").fetchone()
        due_time = sched_row[0]
    _set_schedule(post_id, due_time, created_at_sql=old_draft_time)

    before_ts = get_post_by_id(post_id)
    assert before_ts['is_published'] == 0
    assert before_ts['created_at'] == old_draft_time

    count = publish_due_posts()
    assert count == 1

    post = get_post_by_id(post_id)
    assert post['is_published'] == 1
    assert post['publish_at'] is None, '发布后应清空 publish_at，避免下次编辑误弹警告'
    assert post['created_at'] == due_time, '公开排序/展示日期应为原定发布时间，而非草稿创建时间'
    assert post['updated_at'] == due_time, 'updated_at 应为原定发布时间，而非延迟触发时刻'
    # 未被修改的正文保持原样
    assert '今晚八点准时开始' in post['content']


def test_due_post_triggers_embedding_and_companion_side_effects_once(
    test_admin_user, temp_db, monkeypatch
):
    from backend.tasks import companion_task, embedding_task

    emb_calls = []
    comp_calls = []
    monkeypatch.setattr(embedding_task, 'enqueue_embedding',
                        lambda kind, pid: emb_calls.append((kind, pid)))
    monkeypatch.setattr(companion_task, 'enqueue_companion_analysis',
                        lambda pid, user_id=None: comp_calls.append((pid, user_id)))

    post_id = create_post('定时向量测试', '<p>正文</p>', False, None, test_admin_user['id'])
    _clear_queue_rows()
    emb_calls.clear()
    comp_calls.clear()

    with get_db_context() as conn:
        due_time = conn.execute("SELECT datetime('now', '-2 minutes')").fetchone()[0]
    _set_schedule(post_id, due_time)

    assert publish_due_posts() == 1
    assert ('post', post_id) in emb_calls, f'定时发布未触发向量更新: {emb_calls}'
    assert (post_id, test_admin_user['id']) in comp_calls, f'定时发布未触发伴侣分析: {comp_calls}'

    # 再次调用不会重复发布/重复触发
    emb_calls.clear()
    comp_calls.clear()
    assert publish_due_posts() == 0
    assert emb_calls == [] and comp_calls == []


def test_future_scheduled_post_not_published_early(test_admin_user, temp_db):
    post_id = create_post('未来定时稿', '<p>明天才发</p>', False, None, test_admin_user['id'])
    _clear_queue_rows()
    with get_db_context() as conn:
        future_time = conn.execute("SELECT datetime('now', '+2 hours')").fetchone()[0]
    _set_schedule(post_id, future_time)

    assert publish_due_posts() == 0
    post = get_post_by_id(post_id)
    assert post['is_published'] == 0 and post['publish_at'] == future_time


def test_background_worker_publishes_due_posts_without_any_http_request(
    test_admin_user, temp_db
):
    """无人访问首页/详情页/后台时，常驻 worker 也会在周期检查中把到期文章发出去。"""
    post_id = create_post('无人访问也应发布', '<p>离线补偿</p>', False, None, test_admin_user['id'])
    _clear_queue_rows()
    with get_db_context() as conn:
        due_time = conn.execute("SELECT datetime('now', '-1 minutes')").fetchone()[0]
    _set_schedule(post_id, due_time)
    assert get_post_by_id(post_id)['is_published'] == 0

    stop_event = threading.Event()
    t = threading.Thread(
        target=_worker_loop,
        args=(None, stop_event, 0.05, 0.2),  # 小间隔仅用于测试加速；生产默认 60 秒
        daemon=True,
    )
    t.start()
    try:
        deadline = time.time() + 4
        while get_post_by_id(post_id)['is_published'] == 0 and time.time() < deadline:
            time.sleep(0.05)
    finally:
        stop_event.set()
        t.join(timeout=3)

    assert get_post_by_id(post_id)['is_published'] == 1
    assert not t.is_alive()


def test_worker_loop_survives_due_posts_errors(monkeypatch, temp_db):
    import backend.models as models

    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError('simulated due publish failure')

    monkeypatch.setattr(models, 'publish_due_posts', boom)
    _clear_queue_rows()
    stop_event = threading.Event()
    t = threading.Thread(target=_worker_loop, args=(None, stop_event, 0.02, 0.05), daemon=True)
    t.start()
    time.sleep(0.2)
    try:
        assert t.is_alive(), '定时发布异常不应打挂任务队列 worker 循环'
        assert len(calls) >= 1
    finally:
        stop_event.set()
        t.join(timeout=3)
