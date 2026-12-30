"""P1-2 回归：AI 流式 SSE 并发限额与释放，避免慢模型流耗尽全部 gthread 线程。"""
import threading
import time

import pytest

from backend.models import update_companion_settings
from backend.services.ai_stream_limit import AIStreamLimiter, ai_stream_limiter


@pytest.fixture
def isolated_limiter(monkeypatch):
    """替换模块级单例为独立限流器，测试结束自动还原，避免污染同进程其它用例。"""
    limiter = AIStreamLimiter(max_total=16, max_per_user=4)
    monkeypatch.setattr('backend.routes.companion.chat.ai_stream_limiter', limiter)
    return limiter


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']


class TestAIStreamLimiter:
    def test_per_user_and_total_caps(self):
        limiter = AIStreamLimiter(max_total=3, max_per_user=2)
        assert limiter.try_acquire(1) is True
        assert limiter.try_acquire(1) is True
        # 用户 1 达到单用户上限 2
        assert limiter.try_acquire(1) is False
        # 用户 2 还能占最后 1 个全局名额
        assert limiter.try_acquire(2) is True
        # 全局上限 3 已满
        assert limiter.try_acquire(3) is False
        assert limiter.active_count == 3

        limiter.release(1)
        assert limiter.try_acquire(3) is True
        # 重复释放安全，不会把计数减成负数
        limiter.release(99)
        limiter.release(3)
        assert limiter.active_count == 2


class TestSSEStreamLimitRoute:
    def test_over_limit_returns_429_without_spawning_worker(
        self, client, test_user, isolated_limiter, monkeypatch
    ):
        # 为流式请求使用独立 test_client（不带 with 常驻上下文），避免 Flask 请求上下文栈交错
        client = client.application.test_client()
        uid = test_user['id']
        update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)
        _login(client, test_user)

        isolated_limiter.max_per_user = 1
        started_calls = []
        gate = threading.Event()

        def fake_chat(*args, on_event=None, **kwargs):
            started_calls.append(args)
            gate.wait(timeout=5)
            return {'answer': 'done'}

        monkeypatch.setattr('backend.routes.companion.chat.chat_general', fake_chat)

        r1 = client.post(
            '/api/companion/chat/stream', json={'message': '第一条'}, buffered=False
        )
        try:
            # 读取首行 : connected，确认流已建立且仍挂起占用中
            first_chunk = next(iter(r1.response))
            assert b': connected' in first_chunk
            assert isolated_limiter.active_count == 1

            # 同用户第二条并发流立即 429，且不会启动新的模型调用 worker
            t0 = time.time()
            r2 = client.post('/api/companion/chat/stream', json={'message': '第二条'})
            elapsed = time.time() - t0
            assert r2.status_code == 429
            assert r2.is_json and r2.get_json()['success'] is False
            assert r2.headers.get('Retry-After') == '5'
            assert elapsed < 1.0
            assert isolated_limiter.active_count == 1
        finally:
            gate.set()
            r1.close()

        # 关闭第一条流后名额释放，可以再次发起
        deadline = time.time() + 3
        while isolated_limiter.active_count > 0 and time.time() < deadline:
            time.sleep(0.02)
        assert isolated_limiter.active_count == 0
        assert len(started_calls) == 1, '第二条请求不应启动模型 worker'

    def test_global_cap_protects_headroom_for_other_users(
        self, client, test_user, isolated_limiter, monkeypatch
    ):
        uid = test_user['id']
        update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)
        _login(client, test_user)

        isolated_limiter.max_total = 2
        isolated_limiter.max_per_user = 2

        # 预先占满全局限额，模拟系统已有其它慢 AI 流在跑
        assert isolated_limiter.try_acquire(999) is True
        assert isolated_limiter.try_acquire(1000) is True
        try:
            resp = client.post('/api/companion/chat/stream', json={'message': 'hi'})
            assert resp.status_code == 429
        finally:
            isolated_limiter.release(999)
            isolated_limiter.release(1000)

    def test_normal_completed_stream_releases_slot(
        self, client, test_user, isolated_limiter, monkeypatch
    ):
        uid = test_user['id']
        update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)
        _login(client, test_user)

        monkeypatch.setattr(
            'backend.routes.companion.chat.chat_general',
            lambda *a, **k: {'answer': 'ok'},
        )
        resp = client.post('/api/companion/chat/stream', json={'message': 'hi'})
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert '"type": "done"' in body
        assert isolated_limiter.active_count == 0


def test_default_limits_leave_thread_headroom():
    """默认配置应保证 gthread=32 时至少留出 16 个线程给普通请求。"""
    assert ai_stream_limiter.max_total <= 16
    assert ai_stream_limiter.max_per_user <= 4
