"""--live 评测默认快照隔离、伴侣自动开启、失败早停与任务去重日志降噪测试。"""

import logging

from backend.models import (
    get_companion_settings,
    update_companion_settings,
)
from backend.models.db import get_db_context
from backend.services.agent.eval import run_live_eval
from backend.services.task_queue import enqueue


class _OkProvider:
    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000, **kw):
        return {'text': '我没有查到相关记录，不确定。', 'tokens_used': 20, 'model': 'fake-live', 'cost': 0.001}


class _FailProvider:
    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000, **kw):
        raise RuntimeError('401 Unauthorized bad API key')


def test_live_eval_on_snapshot_does_not_touch_real_db_and_auto_enables_companion(test_user):
    uid = test_user['id']
    update_companion_settings(uid, enabled=False)

    report = run_live_eval(uid, limit=3, provider=_OkProvider())
    assert report['aborted_early'] is False
    assert report['snapshot'] == 'isolated_temp_copy'
    assert report['total_cases'] == 3
    for r in report['results']:
        assert all('开启功能' not in reason for reason in r['reasons']), r

    # 原真实库未被写入任何对话消息，伴侣开关状态也未被改动
    assert get_companion_settings(uid)['enabled'] is False
    with get_db_context() as conn:
        cnt = conn.execute('SELECT COUNT(*) FROM companion_messages').fetchone()[0]
        sched = conn.execute('SELECT COUNT(*) FROM background_tasks WHERE kind=\'companion_memory_reflect\'').fetchone()[0]
    assert cnt == 0 and sched == 0


def test_live_eval_missing_ai_config_fails_fast_without_30_failures(test_user):
    report = run_live_eval(test_user['id'], limit=30, provider=None)
    assert report['aborted_early'] is True and report['total_cases'] == 0
    assert 'AI 设置' in report['abort_reason']


def test_live_eval_aborts_after_three_consecutive_provider_errors(test_user):
    report = run_live_eval(test_user['id'], limit=15, provider=_FailProvider())
    assert report['aborted_early'] is True
    assert report['total_cases'] == 3
    assert '401' in report['abort_reason']


def test_enqueue_duplicate_dedupe_does_not_emit_warning(temp_db, caplog):
    first = enqueue('test_kind', {'a': 1}, dedupe_key='dup-key-noise-1')
    assert first is not None
    with caplog.at_level(logging.WARNING, logger='backend.services.task_queue'):
        second = enqueue('test_kind', {'a': 1}, dedupe_key='dup-key-noise-1')
    assert second is None
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]

    # 真实异常仍保留 WARNING（例如不存在的表名导致的数据库结构错误场景由 Exception 分支覆盖）
