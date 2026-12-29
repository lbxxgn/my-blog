"""持久化后台任务队列：入队与去重。"""
from backend.models import get_db_context
from backend.services.task_queue import enqueue


def test_enqueue_dedupes_pending_task(temp_db):
    first = enqueue('embedding', {'source_type': 'post', 'source_id': 1}, dedupe_key='test:1')
    second = enqueue('embedding', {'source_type': 'post', 'source_id': 1}, dedupe_key='test:1')

    assert first
    assert second is None

    with get_db_context() as conn:
        conn.execute("DELETE FROM background_tasks WHERE dedupe_key = 'test:1'")


def _row(task_id):
    with get_db_context() as conn:
        return dict(conn.execute(
            'SELECT * FROM background_tasks WHERE id = ?', (task_id,)
        ).fetchone())


class TestTaskLifecycle:
    """入队 → 领取 → 完成/重试/失败。"""

    def test_enqueue_persists_payload_and_schedule(self, temp_db):
        import json

        task_id = enqueue('review_weekly', {'user_id': 7}, delay_seconds=3600)
        row = _row(task_id)

        assert row['status'] == 'pending'
        assert row['attempts'] == 0
        assert json.loads(row['payload']) == {'user_id': 7}
        assert row['run_after'] > row['created_at']

    def test_delayed_task_is_not_claimable(self, temp_db):
        from backend.services.task_queue import _claim_next

        enqueue('review_weekly', {'user_id': 7}, delay_seconds=3600)

        assert _claim_next() is None

    def test_claim_marks_running_and_increments_attempts(self, temp_db):
        from backend.services.task_queue import _claim_next

        task_id = enqueue('review_weekly', {'user_id': 7})

        task = _claim_next()

        assert task['id'] == task_id
        assert task['status'] == 'running'
        assert task['attempts'] == 1
        assert _row(task_id)['status'] == 'running'
        assert _claim_next() is None

    def test_finish_success_marks_done(self, temp_db):
        from backend.services.task_queue import _claim_next, _finish

        task_id = enqueue('review_weekly', {'user_id': 7})
        task = _claim_next()

        _finish(task)

        row = _row(task_id)
        assert row['status'] == 'done'
        assert row['last_error'] is None

    def test_failure_below_limit_schedules_retry(self, temp_db):
        from backend.services.task_queue import _claim_next, _finish

        task_id = enqueue('review_weekly', {'user_id': 7}, max_attempts=3)
        task = _claim_next()

        _finish(task, RuntimeError('temporary failure'))

        row = _row(task_id)
        assert row['status'] == 'pending'
        assert row['attempts'] == 1
        assert row['last_error'] == 'temporary failure'
        assert row['run_after'] > row['updated_at']

    def test_failure_at_limit_marks_failed(self, temp_db):
        from backend.services.task_queue import _claim_next, _finish

        task_id = enqueue('review_weekly', {'user_id': 7}, max_attempts=1)
        task = _claim_next()

        _finish(task, RuntimeError('permanent failure'))

        row = _row(task_id)
        assert row['status'] == 'failed'
        assert row['attempts'] == 1
        assert row['last_error'] == 'permanent failure'


class TestRunPendingTasks:
    """同步排空队列的辅助函数。"""

    def test_executes_task_and_marks_done(self, temp_db, monkeypatch):
        from backend.services import task_queue

        executed = []
        monkeypatch.setattr(task_queue, '_run_task', lambda app, task: executed.append(task['id']))
        task_id = enqueue('review_weekly', {'user_id': 7})

        task_queue.run_pending_tasks(app=None)

        assert executed == [task_id]
        assert _row(task_id)['status'] == 'done'

    def test_empty_queue_is_noop(self, temp_db):
        from backend.services import task_queue

        task_queue.run_pending_tasks(app=None)

    def test_unknown_kind_is_recorded_as_failure(self, temp_db):
        from backend.services.task_queue import run_pending_tasks

        task_id = enqueue('mystery_kind', {}, max_attempts=1)

        run_pending_tasks(app=None)

        row = _row(task_id)
        assert row['status'] == 'failed'
        assert 'unknown task kind' in row['last_error']
