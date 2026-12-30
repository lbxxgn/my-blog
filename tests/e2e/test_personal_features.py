"""端到端：回顾页、统一搜索、日常随记与扩展采集 API。"""

import uuid

import pytest

from .harness import login

pytestmark = pytest.mark.e2e


def test_review_page_and_apis(page, seed):
    login(page, seed['admin_username'], seed['admin_password'])

    page.goto('/review')
    page.wait_body_contains('回顾')

    today = page.fetch_json('/api/review/today')
    assert today['status'] == 200
    assert today['data']['success'] is True

    activity = page.fetch_json('/api/review/activity?days=30')
    assert activity['status'] == 200
    assert activity['data']['success'] is True
    assert 'activity' in activity['data']


def test_unified_search_api(page, seed):
    login(page, seed['admin_username'], seed['admin_password'])
    payload = page.fetch_json('/api/search/all?q=e2e-marker')

    assert payload['status'] == 200
    titles = [post['title'] for post in payload['data'].get('posts', [])]
    assert seed['post_title'] in titles


def test_quick_note_and_extension_capture_apis(page, seed):
    """随记与扩展采集各归其位：随记进 posts(note)，采集进知识库默认分类，卡片接口下线。"""
    login(page, seed['admin_username'], seed['admin_password'])

    marker = uuid.uuid4().hex[:8]
    note = page.fetch_json(
        '/knowledge_base/quick-note',
        method='POST',
        payload={'title': f'E2E 日常随记 {marker}', 'content': f'E2E 日常随记内容 {marker}'},
    )
    assert note['status'] == 200
    assert note['data']['success'] is True and note['data']['type'] == 'note'

    capture = page.fetch_json(
        '/api/plugin/submit',
        method='POST',
        payload={
            'title': f'E2E 外部采集 {marker}',
            'content': f'E2E 外部采集内容 {marker}',
            'source_url': f'https://example.com/capture/{marker}',
        },
    )
    assert capture['status'] == 200 and capture['data']['success'] is True
    assert capture['data']['type'] == 'knowledge'

    recent = page.fetch_json('/api/plugin/recent?limit=10')
    assert recent['status'] == 200 and recent['data']['success'] is True
    assert any(item['id'] == capture['data']['doc_id'] for item in recent['data']['items'])

    # 已废弃的卡片接口返回 404
    retired = page.fetch_json('/knowledge_base/api/cards')
    assert retired['status'] == 404
