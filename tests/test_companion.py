"""个人成长伴侣：范围、单篇对话、页面入口与旧候选记忆清理测试。"""

import json

import pytest

from backend.models import (
    create_post,
    create_user,
    get_companion_settings,
    update_companion_settings,
    update_user_ai_config,
)
from backend.services.companion.conversation import CompanionContentError
from backend.services.companion.conversation import chat_about_post
from backend.services.companion.conversation import get_companion_post
from backend.services.companion.conversation import list_companion_posts
from backend.services.companion.llm.understanding import CHAT_RESPONSE_MARKER
from werkzeug.security import generate_password_hash

pytestmark = pytest.mark.integration


class FakeProvider:
    def __init__(self):
        self.calls = []

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
        self.calls.append({
            'prompt': prompt,
            'system_prompt': system_prompt,
        })
        if '当前问题证据重排' in prompt:
            selected = []
            for part in prompt.split('<candidates>\n', 1)[1].split('\n</candidates>', 1)[0].split('\n\n'):
                if not part.startswith('记录 ID '):
                    continue
                post_id = int(part.split(' ', 2)[1])
                snippet = part.split('作者原文候选片段：', 1)[1]
                selected.append({
                    'post_id': post_id,
                    'excerpt': ' '.join(snippet.split())[:120],
                    'reason': '与当前问题相关',
                })
            text = json.dumps({'selected': selected[:2]}, ensure_ascii=False)
        elif CHAT_RESPONSE_MARKER in prompt:
            text = json.dumps({
                'reply': '你记录里的矛盾值得继续看看。你真正担心的是时间不够，还是事情并不符合你的期待？',
                'used_post_ids': [], 'used_hypothesis_ids': [], 'used_assertion_ids': [],
                'uncertainties': [],
            }, ensure_ascii=False)
        else:
            text = '你记录里的矛盾值得继续看看。'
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


def test_chat_about_post_persists_thread_and_excludes_knowledge(test_user):
    user_id = test_user['id']
    post_id = _post(user_id)
    knowledge_id = _post(
        user_id,
        title='知识库秘密标题',
        content='知识库正文不应进入提示词',
        post_type='knowledge',
    )
    _enable(user_id)
    provider = FakeProvider()

    first = chat_about_post(user_id, post_id, '帮我理清这件事', mode='clarify', provider=provider)
    assert first['conversation_id']
    assert [message['role'] for message in first['messages']] == ['user', 'assistant']

    second = chat_about_post(user_id, post_id, '再帮我理清一下', mode='clarify', provider=provider)
    assert [message['role'] for message in second['messages']] == [
        'user', 'assistant', 'user', 'assistant',
    ]
    assert '时间不够' in second['answer']

    prompt = provider.calls[-1]['prompt']
    assert '最近总觉得时间不够用' in prompt
    assert '知识库秘密标题' not in prompt
    assert '知识库正文不应进入提示词' not in prompt

    with pytest.raises(CompanionContentError):
        chat_about_post(user_id, knowledge_id, provider=provider)
    with pytest.raises(ValueError):
        chat_about_post(user_id, post_id, mode='unknown', provider=provider)


def test_legacy_memory_endpoints_are_removed(client, test_user):
    _enable(test_user['id'])
    _login(client, test_user)

    assert client.get('/api/companion/memories').status_code == 404
    assert client.patch('/api/companion/memories/1', json={'status': 'confirmed'}).status_code == 404
    assert client.delete('/api/companion/memories/1').status_code == 404
    assert client.post('/api/companion/bootstrap', json={}).status_code == 404


def test_companion_page_and_conversation_api(client, test_user, monkeypatch):
    user_id = test_user['id']
    post_id = _post(user_id)
    knowledge_id = _post(user_id, title='知识库不可见', post_type='knowledge')
    _enable(user_id)
    update_user_ai_config(user_id, {'ai_api_key': 'sk-test'})
    provider = FakeProvider()
    monkeypatch.setattr(
        'backend.services.companion.llm.create_companion_provider',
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


def test_companion_requires_login_and_disabled_scope(client, test_user):
    post_id = _post(test_user['id'])
    response = client.get('/companion')
    assert response.status_code in (302, 401)

    _login(client, test_user)
    assert get_companion_settings(test_user['id'])['enabled'] is False
    response = client.post('/api/companion/conversation', json={'post_id': post_id})
    assert response.status_code == 400
    assert '开启' in response.get_json()['error']