"""个人成长伴侣：范围、记忆证据、纠正、对话与权限测试。"""

import json

import pytest

from backend.models import (
    create_post,
    create_user,
    get_companion_settings,
    get_memory_context,
    update_companion_memory,
    update_companion_settings,
    update_user_ai_config,
    list_companion_memories,
    save_memory_candidate,
)
from backend.services.companion import (
    CompanionContentError,
    analyze_post,
    chat_about_post,
    get_companion_post,
    list_companion_posts,
)
from werkzeug.security import generate_password_hash

pytestmark = pytest.mark.integration


class FakeProvider:
    def __init__(self, quote='最近总觉得时间不够用'):
        self.quote = quote
        self.calls = []

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
        self.calls.append({
            'prompt': prompt,
            'system_prompt': system_prompt,
        })
        if '提取少量' in prompt:
            text = json.dumps({
                'memories': [
                    {
                        'kind': 'theme',
                        'content': '作者近期关注时间分配问题',
                        'quote': self.quote,
                    },
                    {
                        'kind': 'pattern',
                        'content': '这条不应保存，因为引用并非原文',
                        'quote': '一句没有出现在记录里的话',
                    },
                ],
            }, ensure_ascii=False)
        elif '证据约束的自然回应' in prompt:
            text = json.dumps({
                'reply': '你记录里的矛盾值得继续看看。你真正担心的是时间不够，还是事情并不符合你的期待？',
                'used_post_ids': [], 'used_hypothesis_ids': [], 'used_assertion_ids': [],
            }, ensure_ascii=False)
        else:
            text = '你记录里的矛盾值得继续看看。你真正担心的是时间不够，还是事情并不符合你的期待？'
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


def _post(user_id, title='今天的时间', content='<p>最近总觉得时间不够用，想弄清楚到底花在了哪里。</p>', **kwargs):
    values = {
        'title': title,
        'content': content,
        'is_published': True,
        'author_id': user_id,
        'access_level': 'public',
        'post_type': 'blog',
        'type': 'post',
    }
    values.update(kwargs)
    return create_post(**values)


def test_content_scope_excludes_knowledge_and_other_users(test_user):
    user_id = test_user['id']
    public_post = _post(user_id)
    note = _post(user_id, title='一条随记', type='note')
    private_post = _post(user_id, title='私密记录', access_level='private')
    draft = _post(user_id, title='未发布记录', is_published=False)
    knowledge = _post(user_id, title='不应读取的知识库', post_type='knowledge')
    other_id = create_user('someone_else', generate_password_hash('OtherPassword123!'))
    other_post = _post(other_id, title='他人的记录')

    _enable(user_id)
    visible = list_companion_posts(user_id)
    visible_ids = {post['id'] for post in visible}
    assert visible_ids == {public_post, note}
    assert {private_post, draft, knowledge, other_post}.isdisjoint(visible_ids)

    with pytest.raises(CompanionContentError):
        get_companion_post(user_id, knowledge)
    with pytest.raises(CompanionContentError):
        get_companion_post(user_id, other_post)

    _enable(user_id, include_private=True, include_unpublished=True)
    expanded_ids = {post['id'] for post in list_companion_posts(user_id)}
    assert {public_post, note, private_post, draft} <= expanded_ids
    assert knowledge not in expanded_ids
    assert other_post not in expanded_ids


def test_analysis_requires_verbatim_evidence_and_skips_unchanged(test_user):
    user_id = test_user['id']
    post_id = _post(user_id)
    _enable(user_id)
    provider = FakeProvider()

    first = analyze_post(user_id, post_id, provider=provider)
    assert first['success'] is True
    assert first['created'] == 1
    assert len(provider.calls) == 1

    memories = list_companion_memories(user_id)
    assert len(memories) == 1
    assert memories[0]['status'] == 'candidate'
    assert memories[0]['content'] == '作者近期关注时间分配问题'
    assert memories[0]['evidence'][0]['quote'] == '最近总觉得时间不够用'
    assert memories[0]['evidence'][0]['post_id'] == post_id

    second = analyze_post(user_id, post_id, provider=provider)
    assert second['skipped'] is True
    assert len(provider.calls) == 1


def test_chat_uses_only_confirmed_legacy_memory_and_persists_post_thread(test_user):
    user_id = test_user['id']
    post_id = _post(user_id)
    knowledge_id = _post(
        user_id,
        title='知识库秘密标题',
        content='知识库正文不应进入提示词',
        post_type='knowledge',
    )
    _enable(user_id)
    memory_id = save_memory_candidate(
        user_id, 'preference', '作者重视自主安排时间', post_id, '最近总觉得时间不够用')

    provider = FakeProvider()
    chat_about_post(user_id, post_id, '帮我理清这件事', mode='clarify', provider=provider)
    assert '作者重视自主安排时间' not in provider.calls[-1]['prompt']

    update_companion_memory(user_id, memory_id, status='confirmed')
    result = chat_about_post(user_id, post_id, '这次确认过了，再帮我理清', mode='clarify', provider=provider)
    assert result['conversation_id']
    assert [message['role'] for message in result['messages']] == [
        'user', 'assistant', 'user', 'assistant',
    ]
    assert '时间不够' in result['answer']

    prompt = provider.calls[-1]['prompt']
    assert '最近总觉得时间不够用' in prompt
    assert '作者重视自主安排时间' in prompt
    assert '你曾确认过的理解' in prompt
    assert '知识库秘密标题' not in prompt
    assert '知识库正文不应进入提示词' not in prompt

    with pytest.raises(CompanionContentError):
        chat_about_post(user_id, knowledge_id, provider=provider)
    with pytest.raises(ValueError):
        chat_about_post(user_id, post_id, mode='unknown', provider=provider)


def test_memory_feedback_and_cross_user_protection(client, test_user):
    user_id = test_user['id']
    post_id = _post(user_id)
    _enable(user_id)
    memory_id = save_memory_candidate(
        user_id, 'theme', '作者近期关注时间分配', post_id, '最近总觉得时间不够用')

    _login(client, test_user)
    response = client.patch(f'/api/companion/memories/{memory_id}', json={'status': 'confirmed'})
    assert response.status_code == 200
    assert list_companion_memories(user_id)[0]['status'] == 'confirmed'

    client.post('/logout')
    other_id = create_user('other_reader', generate_password_hash('OtherPassword123!'))
    _login(client, {
        'username': 'other_reader',
        'password': 'OtherPassword123!',
    })
    response = client.patch(f'/api/companion/memories/{memory_id}', json={'status': 'rejected'})
    assert response.status_code == 404
    assert list_companion_memories(user_id)[0]['status'] == 'confirmed'


def test_companion_page_and_conversation_api(client, test_user, monkeypatch):
    user_id = test_user['id']
    post_id = _post(user_id)
    knowledge_id = _post(user_id, title='知识库不可见', post_type='knowledge')
    _enable(user_id)
    update_user_ai_config(user_id, {'ai_api_key': 'sk-test'})
    provider = FakeProvider()
    monkeypatch.setattr(
        'backend.ai_services.companion.create_companion_provider',
        lambda _user_id: provider,
    )

    _login(client, test_user)
    page = client.get(f'/companion?post_id={post_id}')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'companion-studio' in html
    assert f'data-selected-post-id="{post_id}"' in html
    assert '和一篇记录聊聊' not in html
    assert '知识库不可见' not in html

    response = client.post('/api/companion/conversation', json={
        'post_id': post_id,
        'message': '',
        'mode': 'understand',
    })
    assert response.status_code == 200
    data = response.get_json()
    assert data['success'] is True
    assert data['conversation_id']
    assert len(data['messages']) == 1
    assert data['messages'][0]['role'] == 'assistant'

    response = client.post('/api/companion/conversation', json={
        'post_id': post_id,
        'message': '我更在意的是自由',
        'mode': 'clarify',
    })
    assert response.status_code == 200
    assert [m['role'] for m in response.get_json()['messages']] == [
        'assistant', 'user', 'assistant',
    ]
    assert response.get_json()['sources'] == []

    response = client.post('/api/companion/conversation', json={
        'post_id': knowledge_id,
        'message': '分析知识库',
    })
    assert response.status_code == 400


def test_bootstrap_and_persistent_worker_end_to_end(client, app_with_aliases, test_user, monkeypatch):
    user_id = test_user['id']
    post_id = _post(user_id)
    _post(user_id, title='私密不分析', access_level='private')
    _post(user_id, title='知识库不分析', post_type='knowledge')
    _enable(user_id)
    update_user_ai_config(user_id, {'ai_api_key': 'sk-test'})
    provider = FakeProvider()
    monkeypatch.setattr(
        'backend.ai_services.companion.create_companion_provider',
        lambda _user_id: provider,
    )

    _login(client, test_user)
    response = client.post('/api/companion/bootstrap', json={})
    assert response.status_code == 202
    assert response.get_json()['queued'] == 1

    from backend.services.task_queue import run_pending_tasks
    run_pending_tasks(app_with_aliases)

    memories = list_companion_memories(user_id)
    assert len(memories) == 1
    assert memories[0]['evidence'][0]['post_id'] == post_id
    assert len(provider.calls) == 1


def test_companion_requires_login_and_disabled_scope(client, test_user):
    post_id = _post(test_user['id'])
    response = client.get('/companion')
    assert response.status_code in (302, 401)

    _login(client, test_user)
    assert get_companion_settings(test_user['id'])['enabled'] is False
    response = client.post('/api/companion/conversation', json={'post_id': post_id})
    assert response.status_code == 400
    assert '开启' in response.get_json()['error']


def test_rejected_memory_does_not_reappear(test_user):
    user_id = test_user['id']
    first_post = _post(user_id)
    second_post = _post(user_id, title='同样的新记录')
    _enable(user_id)
    provider = FakeProvider()

    analyze_post(user_id, first_post, provider=provider)
    memory_id = list_companion_memories(user_id)[0]['id']
    update_companion_memory(user_id, memory_id, status='rejected')
    analyze_post(user_id, second_post, provider=provider)

    assert list_companion_memories(user_id) == []
    assert get_memory_context(user_id) == []


def test_private_memory_leaves_ai_context_when_scope_is_revoked(test_user):
    user_id = test_user['id']
    private_post = _post(user_id, title='私密时间记录', access_level='private')
    _enable(user_id, include_private=True)
    analyze_post(user_id, private_post, provider=FakeProvider())
    memory_id = list_companion_memories(user_id)[0]['id']
    update_companion_memory(user_id, memory_id, status='confirmed')
    assert len(get_memory_context(user_id, settings=get_companion_settings(user_id))) == 1

    settings = _enable(user_id, include_private=False)
    assert get_memory_context(user_id, settings=settings) == []
