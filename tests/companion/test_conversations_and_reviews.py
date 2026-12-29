"""个人成长伴侣第二期：连续对话、检索、变化时间线与月度回顾。"""

import json
import re
import sqlite3

import pytest
from werkzeug.security import generate_password_hash

from backend.models import (
    add_agent_memory,
    create_post,
    create_user,
    get_companion_review,
    get_db_context,
    get_general_conversation,
    list_companion_messages,
    update_companion_settings,
    update_user_ai_config,
)
from backend.services.companion.conversation import chat_general
from backend.services.companion.conversation import find_related_records
from backend.services.companion.review import current_companion_period
from backend.services.companion.review import list_period_posts
from backend.services.companion.review import request_monthly_review
from backend.services.task_queue import run_pending_tasks
from backend.services.companion.llm.understanding import CHAT_RESPONSE_MARKER

pytestmark = pytest.mark.integration


class FakeProvider:
    def __init__(self):
        self.calls = []

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
        self.calls.append({'prompt': prompt, 'system_prompt': system_prompt})
        if '自我理解回顾' in prompt:
            text = (
                '## 本月反复出现的主题\n\n时间分配（来源：记录 ID 1）。\n\n'
                '## 矛盾与变化\n\n现有记录还不足以判断。\n\n'
                '## 对自己的新理解\n\n你正在辨认真正重要的事。\n\n'
                '## 继续观察的问题\n\n什么值得继续投入？\n\n'
                '<script>alert("xss")</script>'
            )
        elif '当前问题证据重排' in prompt:
            match = re.search(r'记录 ID (\d+)[^\n]*\n作者原文候选片段：([^\n]+)', prompt)
            selected = ([{'post_id': int(match.group(1)), 'excerpt': match.group(2)[:350], 'reason': '直接相关'}]
                        if match else [])
            text = json.dumps({'selected': selected}, ensure_ascii=False)
        elif CHAT_RESPONSE_MARKER in prompt:
            block_match = re.search(r'<related_evidence>(.*?)</related_evidence>', prompt, re.DOTALL)
            ids = [int(value) for value in re.findall(r'记录 ID (\d+)', block_match.group(1) if block_match else '')][:2]
            text = json.dumps({
                'reply': '这是基于现有记录的回应，我们继续把问题看清楚。',
                'used_post_ids': ids, 'used_hypothesis_ids': [], 'used_assertion_ids': [],
            }, ensure_ascii=False)
        else:
            text = '这是基于现有记录的回应，我们继续把问题看清楚。'
        return {
            'text': text,
            'tokens_used': 30,
            'input_tokens': 20,
            'output_tokens': 10,
            'model': 'fake-model',
            'cost': 0,
            'currency': 'CNY',
        }


def _login(client, user):
    return client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _enable(user_id, **kwargs):
    settings = {
        'enabled': True,
        'include_private': False,
        'include_unpublished': False,
    }
    settings.update(kwargs)
    return update_companion_settings(user_id, **settings)


def _post(user_id, title, content=None, **kwargs):
    values = {
        'title': title,
        'content': content or f'<p>{title}的具体日常记录内容。</p>',
        'is_published': True,
        'author_id': user_id,
        'access_level': 'public',
        'post_type': 'blog',
        'type': 'post',
    }
    values.update(kwargs)
    return create_post(**values)


def _set_created_at(post_id, created_at):
    with get_db_context() as conn:
        conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (created_at, post_id))


def test_general_chat_keeps_one_continuous_thread_and_sources(test_user):
    user_id = test_user['id']
    first_post = _post(user_id, '关于时间分配的记录')
    second_post = _post(user_id, '关于自主选择的记录')
    _enable(user_id)
    provider = FakeProvider()

    first = chat_general(user_id, '我最近在犹豫怎样安排时间', provider=provider)
    second = chat_general(user_id, '那我真正害怕的是什么', mode='clarify', provider=provider)

    assert first['conversation_id'] == second['conversation_id']
    conversation = get_general_conversation(user_id)
    assert conversation['id'] == first['conversation_id']
    assert conversation['post_id'] is None
    assert [message['role'] for message in second['messages']] == [
        'user', 'assistant', 'user', 'assistant',
    ]
    answer_calls = [call for call in provider.calls if CHAT_RESPONSE_MARKER in call['prompt']]
    assert len(answer_calls) == 2
    assert '我最近在犹豫怎样安排时间' in answer_calls[1]['prompt']
    assert '这是基于现有记录的回应' in answer_calls[1]['prompt']
    assert second['messages'][1]['sources']
    assert second['sources'][0]['id'] in {first_post, second_post}
    assert all(source['url'].startswith('/post/') for source in second['sources'])

    messages = list_companion_messages(conversation['id'])
    assert messages[0]['sources'] == []
    assert messages[-1]['sources'] == second['sources']
    with get_db_context() as conn:
        usage = conn.execute(
            "SELECT post_id, generated_tags FROM ai_tag_history WHERE prompt = 'companion_deep_chat'"
        ).fetchall()
    assert len(usage) == 2
    assert all(row['post_id'] is None for row in usage)
    assert json.loads(usage[0]['generated_tags'])['model'] == 'fake-model'


def test_related_records_semantic_and_fallback_respect_scope(test_user, monkeypatch):
    user_id = test_user['id']
    allowed = _post(user_id, '允许读取的相关记录')
    newer_allowed = _post(user_id, '最近记录兜底')
    private_post = _post(user_id, '私密记录', access_level='private')
    draft = _post(user_id, '未发布记录', is_published=False)
    knowledge = _post(user_id, '知识库记录', post_type='knowledge')
    deleted = _post(user_id, '已删除记录')
    other_id = create_user('phase2_other', generate_password_hash('OtherPassword123!'))
    other_post = _post(other_id, '其他人的记录')
    with get_db_context() as conn:
        conn.execute("UPDATE posts SET deleted_at = CURRENT_TIMESTAMP WHERE id = ?", (deleted,))
    _enable(user_id)

    calls = {}

    def fake_search(vector, top_k=10, source_types=None, model=None):
        calls['source_types'] = source_types
        calls['model'] = model
        return [
            ('post', knowledge, 0.99),
            ('post', private_post, 0.98),
            ('post', other_post, 0.97),
            ('post', draft, 0.96),
            ('post', deleted, 0.95),
            ('post', allowed, 0.94),
        ]

    monkeypatch.setattr('backend.ai_services.embeddings.get_embedding_config', lambda _user_id: {
        'enabled': True, 'api_key': 'sk-test', 'model': 'fake-embedding',
    })
    monkeypatch.setattr('backend.ai_services.embeddings.embed_text', lambda _text, _config: [1.0])
    monkeypatch.setattr('backend.models.embeddings.search_similar', fake_search)

    related = find_related_records(user_id, '时间', limit=2)
    related_ids = {post['id'] for post in related}
    assert related_ids == {allowed, newer_allowed}
    assert calls['source_types'] == ['post']
    assert calls['model'] == 'fake-embedding'
    assert {private_post, draft, knowledge, deleted, other_post}.isdisjoint(related_ids)

    monkeypatch.setattr('backend.ai_services.embeddings.get_embedding_config', lambda _user_id: None)
    fallback_ids = {post['id'] for post in find_related_records(user_id, '没有向量时', limit=10)}
    assert fallback_ids == {allowed, newer_allowed}


def test_monthly_scope_uses_local_month_and_current_permissions(test_user):
    user_id = test_user['id']
    period = '2026-12'
    first = _post(user_id, '本地月开始')
    last = _post(user_id, '本地月结束')
    before = _post(user_id, '上月最后瞬间')
    after = _post(user_id, '下月开始')
    private_post = _post(user_id, '本月私密', access_level='private')
    draft = _post(user_id, '本月草稿', is_published=False)
    knowledge = _post(user_id, '本月知识库', post_type='knowledge')
    other_id = create_user('monthly_other', generate_password_hash('OtherPassword123!'))
    other_post = _post(other_id, '他人本月记录')
    inside = '2026-12-15 12:00:00'
    _set_created_at(first, '2026-11-30 16:00:00')
    _set_created_at(last, '2026-12-31 15:59:59')
    _set_created_at(before, '2026-11-30 15:59:59')
    _set_created_at(after, '2026-12-31 16:00:00')
    for post_id in (private_post, draft, knowledge, other_post):
        _set_created_at(post_id, inside)
    _enable(user_id)

    assert {post['id'] for post in list_period_posts(user_id, period)} == {first, last}

    _enable(user_id, include_private=True, include_unpublished=True)
    expanded = {post['id'] for post in list_period_posts(user_id, period)}
    assert expanded == {first, last, private_post, draft}
    assert {before, after, knowledge, other_post}.isdisjoint(expanded)


def test_monthly_review_persistent_queue_route_and_safe_rendering(
        client, app_with_aliases, test_user, monkeypatch):
    user_id = test_user['id']
    _post(user_id, '本月的一篇日常记录')
    _enable(user_id)
    update_user_ai_config(user_id, {'ai_api_key': 'sk-test'})
    provider = FakeProvider()
    monkeypatch.setattr(
        'backend.services.companion.llm.create_companion_provider', lambda _user_id: provider)
    period = current_companion_period()
    _login(client, test_user)

    response = client.post(f'/api/companion/reviews/{period}/generate', json={})
    assert response.status_code == 202
    assert response.get_json()['requested'] is True
    assert get_companion_review(user_id, period)['status'] == 'pending'

    run_pending_tasks(app_with_aliases)
    review = get_companion_review(user_id, period)
    assert review['status'] == 'done'
    assert review['source_count'] == 1
    assert review['sources'][0]['title'] == '本月的一篇日常记录'
    assert len(provider.calls) == 1

    status = client.get(f'/api/companion/reviews/{period}')
    assert status.status_code == 200
    assert status.get_json()['review']['status'] == 'done'
    page = client.get('/admin/companion').get_data(as_text=True)
    assert '<h2>本月反复出现的主题</h2>' in page
    assert '旧版候选线索' not in page
    assert '它记住的正式事实与纠正' in page
    assert '理解变化记录' not in page
    assert '<script>alert("xss")</script>' not in page

    studio = client.get('/companion').get_data(as_text=True)
    assert 'companion-studio' in studio
    assert 'companion-settings-form' not in studio

    regenerated = client.post(f'/api/companion/reviews/{period}/generate', json={})
    assert regenerated.status_code == 202
    assert regenerated.get_json()['requested'] is True
    run_pending_tasks(app_with_aliases)
    assert get_companion_review(user_id, period)['status'] == 'done'
    assert len(provider.calls) == 2


def test_monthly_review_uses_profile_card_and_current_agent_memories(
        app_with_aliases, test_user, monkeypatch):
    user_id = test_user['id']
    _post(user_id, '本月的一篇日常记录')
    _enable(
        user_id,
        preferred_name='乐乐',
        about_user='我在深圳做后端开发',
    )
    add_agent_memory(user_id, 'preference', '喜欢先厘清边界再行动', source='manual')
    add_agent_memory(user_id, 'style', '少用反问句', source='manual')
    provider = FakeProvider()
    monkeypatch.setattr(
        'backend.services.companion.llm.create_companion_provider', lambda _user_id: provider)

    request_monthly_review(user_id, current_companion_period())
    run_pending_tasks(app_with_aliases)

    prompt = provider.calls[-1]['prompt']
    assert '希望被称呼：乐乐' in prompt
    assert '关于我：我在深圳做后端开发' in prompt
    assert '喜欢先厘清边界再行动' in prompt
    assert '少用反问句' not in prompt
    assert '<memory_events>' not in prompt


def test_monthly_review_without_records_uses_persistent_fallback(
        app_with_aliases, test_user):
    user_id = test_user['id']
    _enable(user_id)
    review, requested = request_monthly_review(user_id, '2025-01')
    assert requested is True
    assert review['status'] == 'pending'

    run_pending_tasks(app_with_aliases)
    review = get_companion_review(user_id, '2025-01')
    assert review['status'] == 'done'
    assert review['source_count'] == 0
    assert review['sources'] == []
    assert '没有日常记录' in review['content']
    with get_db_context() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM ai_tag_history WHERE prompt = 'companion_monthly_review'"
        ).fetchone()[0] == 0


def test_general_and_review_routes_require_login_and_enabled_scope(client, test_user):
    assert client.get('/api/companion/general-conversation').status_code in (302, 401)
    assert client.post('/api/companion/reviews/2026-12/generate', json={}).status_code in (302, 401)

    _login(client, test_user)
    disabled = client.get('/api/companion/general-conversation')
    assert disabled.status_code == 400
    assert '开启' in disabled.get_json()['error']


def test_general_and_review_routes_require_csrf(csrf_client, test_user):
    _enable(test_user['id'])
    login_page = csrf_client.get('/login').get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', login_page).group(1)
    csrf_client.post('/login', data={
        'username': test_user['username'],
        'password': test_user['password'],
        'csrf_token': token,
    })
    assert csrf_client.post('/api/companion/general-conversation', json={
        'message': '没有 CSRF token',
    }).status_code == 400
    assert csrf_client.post('/api/companion/reviews/2026-12/generate', json={}).status_code == 400


def test_phase2_migration_preserves_phase1_conversations_and_ai_history(tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_phase2 import migrate

    db_path = tmp_path / 'phase1.db'
    conn = sqlite3.connect(db_path)
    conn.executescript('''
        CREATE TABLE users (id INTEGER PRIMARY KEY);
        CREATE TABLE posts (id INTEGER PRIMARY KEY);
        CREATE TABLE companion_memories (id INTEGER PRIMARY KEY);
        INSERT INTO users VALUES (1);
        INSERT INTO posts VALUES (7);
        CREATE TABLE ai_tag_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            prompt TEXT,
            generated_tags TEXT,
            model_used TEXT,
            tokens_used INTEGER,
            cost DECIMAL(10, 6),
            currency TEXT DEFAULT 'USD',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        );
        CREATE TABLE companion_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            post_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (post_id) REFERENCES posts(id) ON DELETE CASCADE,
            UNIQUE(user_id, post_id)
        );
        CREATE TABLE companion_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (conversation_id) REFERENCES companion_conversations(id) ON DELETE CASCADE
        );
        INSERT INTO ai_tag_history
            (id, post_id, user_id, prompt, generated_tags, model_used, tokens_used, currency)
            VALUES (3, 7, 1, 'companion_chat', '{}', 'old-model', 12, 'CNY');
        INSERT INTO companion_conversations (id, user_id, post_id, title)
            VALUES (5, 1, 7, '旧对话');
        INSERT INTO companion_messages (id, conversation_id, role, content)
            VALUES (9, 5, 'assistant', '旧回应');
    ''')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    migrate()
    migrate()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        conversation = conn.execute('SELECT * FROM companion_conversations WHERE id = 5').fetchone()
        message = conn.execute('SELECT * FROM companion_messages WHERE id = 9').fetchone()
        history = conn.execute('SELECT * FROM ai_tag_history WHERE id = 3').fetchone()
        assert conversation['post_id'] == 7
        assert message['content'] == '旧回应'
        assert message['sources_json'] == '[]'
        assert history['post_id'] == 7
        assert history['model_used'] == 'old-model'
        conn.execute(
            "INSERT INTO companion_conversations (user_id, post_id, title) VALUES (1, NULL, '和自己聊聊')")
        conn.execute(
            "INSERT INTO ai_tag_history (post_id, user_id, prompt) VALUES (NULL, 1, 'companion_general_chat')")
        conn.commit()
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
    finally:
        conn.close()


def test_conversation_summary_is_enqueued_not_blocking_chat(app_with_aliases, test_user, monkeypatch):
    from backend.models import add_companion_message, get_or_create_general_conversation
    from backend.services.companion.understanding import deep_chat

    user_id = test_user['id']
    conv = get_or_create_general_conversation(user_id)
    cid = conv['id']
    for i in range(30):
        add_companion_message(cid, 'user' if i % 2 == 0 else 'assistant', f'第 {i} 条对话内容')

    calls = []

    def _fake_summary(uid, rows, prev, provider=None):
        calls.append((uid, len(rows), prev))
        return '后台生成的新摘要', {
            'model': 'fake-summary', 'tokens_used': 12, 'input_tokens': 8, 'output_tokens': 4, 'cost': 0,
        }

    monkeypatch.setattr(deep_chat, 'summarize_conversation_context', _fake_summary)
    monkeypatch.setattr(
        'backend.services.agent.models.resolve_role_provider',
        lambda _uid, role='fast', provider=None: object(),
    )

    usage_results = []
    text = deep_chat._prepare_conversation_summary(user_id, cid, None, usage_results)
    assert text == ''
    assert calls == [] and usage_results == []

    run_pending_tasks(app_with_aliases, max_tasks=5)

    assert len(calls) == 1 and calls[0][1] == 22
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT summary_text, summary_until_id FROM companion_conversations WHERE id = ?', (cid,)
        ).fetchone()
    assert row['summary_text'] == '后台生成的新摘要'
    assert row['summary_until_id'] > 0
