"""任务队列注册表、共享迁移状态与抽取后兼容层的回归测试。"""

import pytest

EXPECTED_BUILTIN_TASK_KINDS = {
    'review_weekly',
    'ai_title',
    'embedding',
    'companion_monthly',
    'companion_profile',
    'companion_summary',
    'companion_observe',
    'companion_consolidate',
    'companion_backfill_batch',
    'companion_proactive',
    'companion_memory_reflect',
    'companion_memory_dream',
    'agent_briefing',
    'agent_reminder',
    'agent_scheduled_task',
}


def test_builtin_task_kind_contract_unchanged():
    from backend.services.task_queue import TASK_HANDLERS

    assert set(TASK_HANDLERS) == EXPECTED_BUILTIN_TASK_KINDS
    assert all(callable(fn) for fn in TASK_HANDLERS.values())


def test_custom_task_registration_and_dispatch_contract(client, monkeypatch):
    from backend.services import task_queue

    calls = []

    def custom_handler(app, payload, task):
        calls.append((app, payload, task['attempts']))

    monkeypatch.setitem(task_queue.TASK_HANDLERS, 'custom_test_kind', custom_handler)
    with pytest.raises(ValueError, match='already registered'):
        task_queue.register_task_handler('custom_test_kind', custom_handler)

    # 测试 monkeypatch 设置好的临时 handler 不被覆盖，replace=True 才允许替换
    def replacement(app, payload, task):
        calls.append(('replaced', payload))

    task_queue.register_task_handler('custom_test_kind', replacement, replace=True)
    task = {'kind': 'custom_test_kind', 'payload': '{"value": 42}', 'attempts': 2}
    task_queue._run_task(client.application, task)
    assert calls == [('replaced', {'value': 42})]

    with pytest.raises(ValueError, match='unknown task kind: no_such_kind'):
        task_queue._run_task(client.application, {'kind': 'no_such_kind', 'payload': '{}'})

    with pytest.raises(TypeError):
        task_queue.register_task_handler('bad_handler_kind', 'not-callable')

    brand_new = 'brand_new_kind_registration_test'
    try:
        task_queue.register_task_handler(brand_new, custom_handler)
        assert task_queue.TASK_HANDLERS[brand_new] is custom_handler
    finally:
        task_queue.TASK_HANDLERS.pop(brand_new, None)


def test_ai_title_handler_resolves_canonical_service_patch(client, temp_db, monkeypatch):
    """队列通过局部导入调用 post_ai.run_ai_title，测试可直接 patch 服务入口。"""
    from backend.services import post_ai, task_queue

    calls = []
    monkeypatch.setattr(post_ai, 'run_ai_title', lambda *args: calls.append(args))
    task_queue._run_task(client.application, {
        'kind': 'ai_title',
        'payload': '{"post_id": 7, "content": "正文", "user_id": 3}',
        'attempts': 1,
    })
    assert len(calls) == 1
    assert calls[0][1:] == (7, '正文', 3)


def test_pending_versions_shared_between_companion_and_agent(temp_db):
    from backend.migrations import pending_versions
    from backend.models.db import get_db_context
    from backend.routes import agent as agent_routes
    from backend.routes.companion import pages as companion_pages

    assert pending_versions() == []
    with get_db_context() as conn:
        conn.execute("DELETE FROM schema_migrations WHERE version = '018_companion'")
        conn.commit()

    expected = ['018_companion']
    assert pending_versions() == expected
    assert companion_pages._pending_migration_versions() == expected
    assert agent_routes._migration_warning() == expected


def test_compatibility_reexports_point_to_canonical_implementations():
    from backend.ai_services import structured_prompt
    from backend.routes import ai as ai_routes
    from backend.routes import blog as blog_routes
    from backend.routes import search_helpers
    from backend.services import post_media, web_search

    assert blog_routes.build_post_card_payload is post_media.build_post_card_payload
    assert blog_routes.rewrite_post_image_sources is post_media.rewrite_post_image_sources
    assert ai_routes._run_structured_prompt is structured_prompt._run_structured_prompt
    assert search_helpers.unified_search is web_search.unified_search
    assert search_helpers.EmbeddingApiError is web_search.EmbeddingApiError
