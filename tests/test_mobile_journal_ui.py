"""简化后的日常随记页（标签页布局）与移动端入口、倒序时间线 API 测试。"""

import re

from backend.models.agent_platform import add_journal_entry


def _login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']
        sess['role'] = user.get('role', 'author')


def test_agent_page_is_simple_tabbed_mobile_first(client, test_user):
    _login(client, test_user)
    resp = client.get('/agent')
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert '日常随记' in html and '<title>日常随记' in html
    assert 'data-agent-tab="note"' in html and 'data-agent-tab="goals"' in html and 'data-agent-tab="settings"' in html

    m_note = re.search(r'<section[^>]*data-agent-panel="note"[^>]*>', html)
    m_goals = re.search(r'<section[^>]*data-agent-panel="goals"[^>]*>', html)
    m_settings = re.search(r'<section[^>]*data-agent-panel="settings"[^>]*>', html)
    assert m_note and 'hidden' not in m_note.group(0)
    assert m_goals and 'hidden' in m_goals.group(0)
    assert m_settings and 'hidden' in m_settings.group(0)

    assert 'id="journal-input"' in html and 'id="journal-voice-btn"' in html and 'id="journal-save-btn"' in html
    assert 'font-size: 16px' in html  # 防止 iOS 聚焦输入框自动放大


def test_home_mobile_quick_journal_entry_only_for_logged_in(client, test_user):
    anon_html = client.get('/').get_data(as_text=True)
    assert '随手记一句（私密随记）' not in anon_html

    _login(client, test_user)
    html = client.get('/').get_data(as_text=True)
    assert '随手记一句（私密随记）' in html and '/agent' in html


def test_journal_api_desc_order_and_today_field(client, test_user):
    _login(client, test_user)
    uid = test_user['id']
    first_id, _ = add_journal_entry(uid, '今天第一条记录', entry_date='2026-12-28')
    second_id, _ = add_journal_entry(uid, '今天第二条记录', entry_date='2026-12-28')

    r_desc = client.get('/api/agent/journal?date=2026-12-28&desc=1')
    assert r_desc.status_code == 200
    body = r_desc.get_json()
    assert body['today'] and len(body['today']) == 10
    ids_desc = [e['id'] for e in body['entries']]
    assert ids_desc.index(second_id) < ids_desc.index(first_id)

    r_asc = client.get('/api/agent/journal?date=2026-12-28')
    ids_asc = [e['id'] for e in r_asc.get_json()['entries']]
    assert ids_asc.index(first_id) < ids_asc.index(second_id)
