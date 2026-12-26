"""个人伴侣第三期：入口重构、完整画像、决策卡片闭环与迁移。"""

import json
import re
import sqlite3
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

from backend.models import (
    create_post,
    create_user,
    get_companion_decision,
    get_companion_profile,
    get_db_context,
    save_memory_candidate,
    update_companion_settings,
    update_user_ai_config,
)
from backend.services.companion import chat_general
from backend.services.companion_profile import get_profile_ai_context
from backend.services.task_queue import run_pending_tasks
from backend.ai_services.companion_understanding import CHAT_RESPONSE_MARKER

pytestmark = pytest.mark.integration


PROFILE_TEXT = (
    '你一边很看重自己能不能掌控生活的节奏，一边又需要稳定带来的踏实。'
    '这两种需要并不矛盾，它们只是希望你在变化里不要丢掉安全感。\n\n'
    '最近的你似乎比过去更愿意说出真正不满意的地方，也开始把选择放回自己的价值里衡量，而不只是问别人怎么看。'
)


class Phase3Provider:
    def __init__(self):
        self.calls = []
        self.fail_review = False

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
        self.calls.append({'prompt': prompt, 'system_prompt': system_prompt})
        if '作者原文细读与噪声分离' in prompt:
            author = prompt.split('<author_text>\n', 1)[1].split('\n</author_text>', 1)[0]
            quote = '我需要更多可以自主安排的时间' if '我需要更多可以自主安排的时间' in author else ' '.join(author.split())[:40]
            text = json.dumps({
                'source_class': 'self_reflection', 'noise_reason': '',
                'observations': [{
                    'kind': 'explicit_value', 'summary': '作者明确表达重视自主安排的时间',
                    'quote': quote, 'situation': '工作安排',
                }],
            }, ensure_ascii=False)
        elif '跨时间证据模式提案' in prompt:
            obs_block = prompt.split('<observations>\n', 1)[1].split('\n</observations>', 1)[0]
            ids = [int(value) for value in re.findall(r'^ID (\d+)', obs_block, re.MULTILINE)][:3]
            text = json.dumps({'updates': [{
                'existing_id': None, 'basis_kind': 'explicit', 'dimension': 'values',
                'statement': '作者明确重视自主安排的节奏', 'scope_condition': '工作安排',
                'horizon': 'long_term', 'observation_ids': ids,
                'support_queries': ['自主 节奏'], 'counter_queries': ['被迫 安排'],
            }]}, ensure_ascii=False)
        elif '支持证据与反例核验' in prompt:
            text = json.dumps({'reviews': []}, ensure_ascii=False)
        elif '当前问题证据重排' in prompt:
            match = re.search(r'记录 ID (\d+)[^\n]*\n作者原文候选片段：([^\n]+)', prompt)
            selected = ([{'post_id': int(match.group(1)), 'excerpt': match.group(2)[:350], 'reason': '相关'}]
                        if match else [])
            text = json.dumps({'selected': selected}, ensure_ascii=False)
        elif CHAT_RESPONSE_MARKER in prompt:
            block_match = re.search(r'<related_evidence>(.*?)</related_evidence>', prompt, re.DOTALL)
            pids = [int(value) for value in re.findall(r'记录 ID (\d+)', block_match.group(1) if block_match else '')][:1]
            aids = [int(value) for value in re.findall(r'断言 ID (\d+)', prompt)][:2]
            text = json.dumps({
                'reply': '我听见你既想往前走，又不愿丢掉心里那份踏实。我们先不急着选边。',
                'used_post_ids': pids, 'used_hypothesis_ids': [], 'used_assertion_ids': aids,
            }, ensure_ascii=False)
        elif '提取少量' in prompt:
            text = json.dumps({
                'memories': [{
                    'kind': 'preference',
                    'content': '作者重视可以自主安排的节奏',
                    'quote': '我需要更多可以自主安排的时间',
                }],
            }, ensure_ascii=False)
        elif '请为这个人写一篇完整的自我画像' in prompt:
            suffix = '\n\n私密线索标记 PRIVATE_PORTRAIT_MARKER。' if '私密需要绝对自主' in prompt else ''
            text = PROFILE_TEXT + suffix
        elif '个人决策分析卡' in prompt:
            block = prompt.split('候选选项（必须逐项分析）：\n', 1)[1].split('\n\n对方自己', 1)[0]
            options = [line[2:] for line in block.splitlines() if line.startswith('- ')]
            match = re.search(r'记录 ID (\d+)', prompt)
            source_id = int(match.group(1)) if match else 999
            text = json.dumps({
                'core_question': '要在稳定生活与长期成长之间怎样安排主动权',
                'underlying_question': '既怕失去保障，又怕继续压抑真正在意的事',
                'criteria': [{
                    'name': '自主与成长空间',
                    'reason': '你在日常记录里多次提到希望按自己的节奏做事',
                    'source_ids': [source_id, 999999],
                }],
                'options': [{
                    'name': option,
                    'satisfies': ['满足一部分安全感或成长需要'],
                    'sacrifices': ['也会放弃另一部分即时收益'],
                    'unknowns': ['新环境是否真的允许自主安排'],
                } for option in options],
                'missing_facts': ['换环境后实际的决策权限有多大'],
                'smallest_test': '用一周时间约两位经历过类似选择的人聊聊，并记录实际工作内容。',
                'reflection_question': '如果暂时不考虑别人期待，你最想保留什么？',
            }, ensure_ascii=False)
        elif '请做一次温和的“决策结果回看”' in prompt:
            if self.fail_review:
                raise RuntimeError('模型暂时不可用')
            text = json.dumps({
                'reflection': '当时最担心的收入中断并没有马上发生，反而第一次尝试让你看见了新的节奏。\n\n这也说明当初对未知的估计偏重了一点。<script>alert("xss")</script>',
                'understanding_update': '以后理解你时，可以稍微降低对未知风险的权重，更重视你实际尝试后的适应力。',
            }, ensure_ascii=False)
        else:
            text = '我听见你既想往前走，又不愿丢掉心里那份踏实。我们先不急着选边。'

        return {
            'text': text,
            'tokens_used': 40,
            'input_tokens': 25,
            'output_tokens': 15,
            'model': 'phase3-fake',
            'cost': 0,
            'currency': 'CNY',
        }


def _login(client, user):
    return client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _enable(user_id, **kwargs):
    values = {'enabled': True, 'include_private': False, 'include_unpublished': False}
    values.update(kwargs)
    return update_companion_settings(user_id, **values)


def _post(user_id, title='日常记录', content='<p>我需要更多可以自主安排的时间，也想把事情做好。</p>', **kwargs):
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


def _configure_ai(user_id):
    update_user_ai_config(user_id, {
        'ai_api_key': 'sk-test',
        'ai_tag_generation_enabled': True,
    })


def _use_provider(monkeypatch, provider):
    monkeypatch.setattr(
        'backend.ai_services.companion.create_companion_provider', lambda _user_id: provider)


def test_home_studio_admin_and_article_entry_placement(client, test_user):
    post_id = _post(test_user['id'], '自己的记录')
    knowledge_id = _post(test_user['id'], '知识库记录', post_type='knowledge')
    other_id = create_user('phase3_other', generate_password_hash('OtherPassword123!'))
    other_post = _post(other_id, '别人的公开记录')

    anonymous_home = client.get('/').get_data(as_text=True)
    assert 'companion-home-widget' not in anonymous_home
    assert client.get('/companion').status_code in (302, 401)

    _login(client, test_user)
    home = client.get('/').get_data(as_text=True)
    assert 'companion-home-widget' in home
    assert 'data-compact="1"' in home
    assert 'data-default-mode="chat"' in home
    assert 'companion-home-chips' not in home
    assert 'data-chat-prompt' not in home
    assert 'data-chat-mode' not in home

    index_template = Path('templates/index.html').read_text(encoding='utf-8')
    assert (
        index_template.index('id="review-sidebar-widget"')
        < index_template.index('companion-home-widget')
        < index_template.index('{% if popular_tags %}')
    )

    studio = client.get('/companion').get_data(as_text=True)
    assert 'companion-studio' in studio
    assert 'data-studio-tab="chat"' in studio
    assert 'data-studio-tab="decisions"' in studio
    assert 'data-studio-tab="profile"' in studio
    assert 'companion-settings-form' not in studio
    assert 'companion-post-select' not in studio
    assert '和一篇记录聊聊' not in studio

    admin_response = client.get('/admin/companion')
    assert admin_response.status_code == 200
    admin = admin_response.get_data(as_text=True)
    assert 'companion-settings-form' in admin
    assert '旧版候选线索' not in admin
    assert '它记住的正式事实与纠正' in admin
    assert '每月自我理解' in admin
    assert '和一篇记录聊聊' not in admin

    post_html = client.get(f'/post/{post_id}').get_data(as_text=True)
    assert 'id="companion-post-toggle"' in post_html
    assert 'post-companion-action-row' in post_html
    post_header_html = post_html.split('<header class="post-header">', 1)[1].split('</header>', 1)[0]
    assert 'id="companion-post-toggle"' not in post_header_html
    assert '和这条聊聊' in post_html
    assert 'id="companion-post-panel"' in post_html
    assert '和伴侣聊聊这篇' not in post_html
    assert '和一篇记录聊聊' not in post_html

    other_html = client.get(f'/post/{other_post}').get_data(as_text=True)
    knowledge_html = client.get(f'/post/{knowledge_id}').get_data(as_text=True)
    assert 'id="companion-post-toggle"' not in other_html
    assert 'id="companion-post-toggle"' not in knowledge_html


def test_profile_is_cohesive_and_stale_profile_never_bypasses_scope(test_user, monkeypatch):
    user_id = test_user['id']
    public_post = _post(user_id, '公开节奏')
    private_quote = '私密需要绝对自主'
    private_post = _post(
        user_id, '私密记录', f'<p>{private_quote}，这件事只写在这里。</p>', access_level='private')
    _enable(user_id, include_private=True)
    provider = Phase3Provider()

    from backend.models import (
        save_companion_hypothesis, link_companion_hypothesis_evidence,
        recalculate_companion_hypothesis,
    )
    hid = save_companion_hypothesis(user_id, {
        'basis_kind': 'explicit', 'statement': '作者明确重视自主节奏', 'horizon': 'long_term',
    })
    link_companion_hypothesis_evidence(
        user_id, hid, public_post, '我需要更多可以自主安排的时间', 'support',
        observed_at='2026-12-01', weight=1.0)
    link_companion_hypothesis_evidence(
        user_id, hid, private_post, private_quote, 'support',
        observed_at='2026-12-10', weight=1.0)
    recalculate_companion_hypothesis(user_id, hid)

    from backend.services.companion_profile import process_companion_profile
    profile = process_companion_profile(user_id, provider=provider)
    assert profile['status'] == 'ready'
    assert profile['is_stale'] is False
    assert '\n\n' in profile['content']
    assert 'PRIVATE_PORTRAIT_MARKER' in profile['content']
    assert '<ul>' not in profile['content_html']
    first_profile_prompt = provider.calls[-1]['prompt']
    assert private_quote in first_profile_prompt
    assert '我需要更多可以自主安排的时间' in first_profile_prompt

    chat_general(user_id, '我最近在想工作的节奏', provider=provider)
    # 完整画像只给用户阅读，不再作为背景文本进入模型对话上下文，避免画像自我复读锚定。
    assert 'PRIVATE_PORTRAIT_MARKER' not in provider.calls[-1]['prompt']
    assert '<self_portrait_background>' not in provider.calls[-1]['prompt']

    _enable(user_id, include_private=False)
    assert get_companion_profile(user_id)['is_stale'] is True
    assert get_profile_ai_context(user_id) == ''
    chat_general(user_id, '现在再说说我的节奏', provider=provider)
    latest_prompt = provider.calls[-1]['prompt']
    assert private_quote not in latest_prompt
    assert 'PRIVATE_PORTRAIT_MARKER' not in latest_prompt


def test_post_permission_change_invalidates_profile_for_ai_without_flag(test_user):
    user_id = test_user['id']
    secret_quote = '这篇记录转为私密后不能继续送给模型'
    post_id = _post(user_id, '后来转私密的记录', f'<p>{secret_quote}。</p>')
    _enable(user_id, include_private=False)
    from backend.models import (
        save_companion_hypothesis, link_companion_hypothesis_evidence,
        recalculate_companion_hypothesis,
    )
    hid = save_companion_hypothesis(user_id, {
        'basis_kind': 'explicit', 'statement': '作者明确关注这个主题', 'horizon': 'long_term',
    })
    link_companion_hypothesis_evidence(
        user_id, hid, post_id, secret_quote, 'support', observed_at='2026-12-01', weight=1.0)
    recalculate_companion_hypothesis(user_id, hid)
    provider = Phase3Provider()

    from backend.services.companion_profile import process_companion_profile
    profile = process_companion_profile(user_id, provider=provider)
    assert profile['is_stale'] is False
    assert secret_quote in provider.calls[-1]['prompt']

    with get_db_context() as conn:
        conn.execute("UPDATE posts SET access_level = 'private' WHERE id = ?", (post_id,))

    assert get_companion_profile(user_id)['is_stale'] is False
    assert get_profile_ai_context(user_id) == ''
    chat_general(user_id, '继续聊聊我以前的节奏', provider=provider)
    assert secret_quote not in provider.calls[-1]['prompt']


def test_new_record_worker_schedules_profile_synthesis(test_user, app_with_aliases, monkeypatch):
    user_id = test_user['id']
    _enable(user_id)
    provider = Phase3Provider()
    _use_provider(monkeypatch, provider)
    post_id = _post(user_id)

    run_pending_tasks(app_with_aliases)
    with get_db_context() as conn:
        tasks = conn.execute(
            "SELECT kind, status FROM background_tasks WHERE payload LIKE ? ORDER BY id",
            (f'%{user_id}%',),
        ).fetchall()
    consolidate_tasks = [dict(row) for row in tasks if row['kind'] == 'companion_consolidate']
    assert post_id
    assert len(consolidate_tasks) == 1
    assert consolidate_tasks[0]['status'] == 'pending'

    with get_db_context() as conn:
        conn.execute(
            "UPDATE background_tasks SET run_after = '2000-01-01 00:00:00' WHERE kind = 'companion_consolidate'"
        )
    run_pending_tasks(app_with_aliases)
    profile = get_companion_profile(user_id)
    assert profile['status'] == 'ready'
    assert profile['content'] == PROFILE_TEXT
    assert profile['source_count'] == 1


def test_decision_card_full_lifecycle_updates_future_understanding(client, test_user, monkeypatch):
    user_id = test_user['id']
    _post(user_id, '自主选择的价值', '<p>过去几次自己安排节奏时，我反而做得更投入。</p>')
    _enable(user_id)
    _configure_ai(user_id)
    provider = Phase3Provider()
    _use_provider(monkeypatch, provider)
    _login(client, test_user)

    created = client.post('/api/companion/decisions', json={
        'title': '要不要换工作方式',
        'situation': '现在的工作稳定，但越来越没有成长感，我在犹豫要不要换个方向。',
        'options': ['留下并争取内部调整', '离职尝试新的方向'],
        'risks': '担心收入突然中断',
        'expected_outcome': '希望每天做事更有投入感',
        'review_at': '2027-01-31',
    })
    assert created.status_code == 201
    card = created.get_json()['decision']
    assert card['status'] == 'exploring'
    assert card['final_choice'] == ''
    assert card['due'] is False
    assert len(card['options']) == 2
    assert card['analysis']['smallest_test']
    assert card['analysis']['criteria'][0]['source_ids']
    assert 999999 not in card['analysis']['criteria'][0]['source_ids']
    assert all(source['url'].startswith('/post/') for source in card['sources'])

    updated = client.patch(f"/api/companion/decisions/{card['id']}", json={
        'final_choice': '留下并争取内部调整',
        'choice_reason': '先试一个更小成本、还能保留安全感的办法',
        'expected_outcome': '三个月后内部职责有真实变化',
        'review_at': '2000-01-01',
    })
    assert updated.status_code == 200
    assert updated.get_json()['decision']['status'] == 'decided'
    assert updated.get_json()['decision']['due'] is True

    from backend.services.companion_profile import process_companion_profile
    process_companion_profile(user_id, provider=provider)
    reviewed = client.post(f"/api/companion/decisions/{card['id']}/review", json={
        'outcome': '主管后来真的让我独立负责一个小项目，收入也没有变化。',
    })
    assert reviewed.status_code == 200
    assert PROFILE_TEXT not in provider.calls[-1]['prompt']
    assert 'prediction_vs_reality' in provider.calls[-1]['prompt']
    reviewed_card = reviewed.get_json()['decision']
    assert reviewed_card['status'] == 'reviewed'
    assert reviewed_card['outcome_insight']
    assert '<script>' not in reviewed_card['outcome_html']

    decision_chat = chat_general(user_id, '我又有点犹豫下一步了', mode='decision', provider=provider)
    assert decision_chat['answer']
    chat_prompt = provider.calls[-1]['prompt']
    assert '<decision_history>' in chat_prompt
    assert '主管后来真的让我独立负责一个小项目' in chat_prompt
    assert reviewed_card['outcome_insight'] in chat_prompt
    assert '不替对方做决定' in chat_prompt

    refreshed_profile = process_companion_profile(user_id, provider=provider)
    assert refreshed_profile['is_stale'] is False
    assert '主管后来真的让我独立负责一个小项目' in provider.calls[-1]['prompt']
    assert reviewed_card['outcome_insight'] in provider.calls[-1]['prompt']

    create_user('phase3_thief', generate_password_hash('OtherPassword123!'))
    client.post('/logout')
    _login(client, {'username': 'phase3_thief', 'password': 'OtherPassword123!'})
    assert client.patch(f"/api/companion/decisions/{card['id']}", json={'final_choice': '篡改'}).status_code == 404
    assert client.post(f"/api/companion/decisions/{card['id']}/review", json={'outcome': '篡改'}).status_code == 404
    assert client.delete(f"/api/companion/decisions/{card['id']}").status_code == 404
    assert get_companion_decision(user_id, card['id'])['final_choice'] == '留下并争取内部调整'

    client.post('/logout')
    _login(client, test_user)
    assert client.delete(f"/api/companion/decisions/{card['id']}").status_code == 200
    assert get_companion_decision(user_id, card['id']) is None


def test_failed_ai_review_keeps_user_outcome_and_can_retry(client, test_user, monkeypatch):
    user_id = test_user['id']
    _enable(user_id)
    _configure_ai(user_id)
    provider = Phase3Provider()
    _use_provider(monkeypatch, provider)
    _login(client, test_user)

    response = client.post('/api/companion/decisions', json={
        'situation': '要不要接受一个时间很紧的新机会',
        'options': ['接受', '先婉拒'],
    })
    card_id = response.get_json()['decision']['id']
    assert client.patch(f'/api/companion/decisions/{card_id}', json={
        'final_choice': '接受',
        'review_at': '2027-01-01',
    }).status_code == 200

    provider.fail_review = True
    failed = client.post(f'/api/companion/decisions/{card_id}/review', json={
        'outcome': '做了两周后发现节奏比想象的好，团队也愿意听我的意见。',
    })
    assert failed.status_code == 502
    body = failed.get_json()
    assert body['saved'] is True
    assert body['decision']['outcome'].startswith('做了两周后')
    assert get_companion_decision(user_id, card_id)['outcome'].startswith('做了两周后')

    provider.fail_review = False
    retried = client.post(f'/api/companion/decisions/{card_id}/review', json={
        'outcome': body['decision']['outcome'],
    })
    assert retried.status_code == 200
    assert retried.get_json()['decision']['status'] == 'reviewed'


def test_decision_validation_and_profile_api(client, test_user, monkeypatch):
    user_id = test_user['id']
    _enable(user_id)
    _configure_ai(user_id)
    provider = Phase3Provider()
    _use_provider(monkeypatch, provider)
    _login(client, test_user)

    assert client.post('/api/companion/decisions', json={
        'situation': '只有一个选项还不够', 'options': ['留下'],
    }).status_code == 400
    assert client.post('/api/companion/decisions', json={
        'situation': '选项太多也不聚焦', 'options': ['1', '2', '3', '4', '5', '6', '7'],
    }).status_code == 400
    assert client.post('/api/companion/decisions', json={
        'situation': '日期不合法', 'options': ['甲', '乙'], 'review_at': '2027-02-30',
    }).status_code == 400

    profile_response = client.post('/api/companion/profile/generate', json={})
    assert profile_response.status_code == 202
    assert profile_response.get_json()['started_backfill'] is True
    chat_response = client.post('/api/companion/general-conversation', json={
        'message': '一个需要选择的念头', 'mode': 'decision', 'compact': True,
    })
    assert chat_response.status_code == 200, chat_response.get_json()

    natural_chat = client.post('/api/companion/general-conversation', json={
        'message': '周末想出去走走，你觉得爬山还是逛公园好？', 'mode': 'chat', 'compact': True,
    })
    assert natural_chat.status_code == 200, natural_chat.get_json()
    chat_prompt = provider.calls[-1]['prompt']
    assert '直接给出具体回应' in chat_prompt
    assert '不急着给建议' not in chat_prompt
    assert '这轮在小窗里先说最有用的重点' in chat_prompt

    assert client.post('/api/companion/general-conversation', json={
        'message': '坏模式', 'mode': 'unknown',
    }).status_code == 400

def test_phase3_writes_require_csrf(csrf_client, test_user):
    _enable(test_user['id'])
    csrf_login = csrf_client.get('/login')
    token_match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', csrf_login.get_data(as_text=True))
    token = token_match.group(1)
    login_response = csrf_client.post('/login', data={
        'username': test_user['username'],
        'password': test_user['password'],
        'csrf_token': token,
    })
    assert login_response.status_code in (200, 302)
    assert csrf_client.get('/api/companion/profile').status_code == 200
    assert csrf_client.post('/api/companion/decisions', json={
        'situation': '无 CSRF', 'options': ['甲', '乙'],
    }).status_code == 400
    assert csrf_client.post('/api/companion/profile/generate', json={}).status_code == 400
    assert csrf_client.post('/api/companion/general-conversation', json={
        'message': '无 CSRF 对话',
    }).status_code == 400


def test_profile_uses_formal_assertions_and_cleans_list_markers(test_user):
    from backend.models import add_companion_user_assertion

    class StructuredListProvider(Phase3Provider):
        def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
            result = super().generate_text(prompt, system_prompt, temperature, max_tokens)
            if '请为这个人写一篇完整的自我画像' in prompt:
                ref = 'a:' + re.search(r'\[a:(\d+)', prompt).group(1)
                result['text'] = json.dumps({
                    'paragraphs': [
                        {'text': '- ' + PROFILE_TEXT.split('\n\n')[0], 'evidence_refs': [ref]},
                        {'text': '- ' + PROFILE_TEXT.split('\n\n')[1], 'evidence_refs': [ref]},
                    ],
                    'change_summary': ['依据你的直接表达整理'],
                }, ensure_ascii=False)
            return result

    user_id = test_user['id']
    post_id = _post(user_id)
    _enable(user_id)
    save_memory_candidate(user_id, 'pattern', '绝不使用的旧候选噪声', post_id, '我需要更多可以自主安排的时间')
    assertion = add_companion_user_assertion(
        user_id, content='我重视有边界感的自主安排', kind='statement', source='manual')
    provider = StructuredListProvider()

    from backend.services.companion_profile import process_companion_profile
    profile = process_companion_profile(user_id, provider=provider)
    prompt = provider.calls[-1]['prompt']
    assert '我重视有边界感的自主安排' in prompt
    assert '绝不使用的旧候选噪声' not in prompt
    assert '<ul>' not in profile['content_html']
    assert '- ' not in profile['content']
    assert len(profile['paragraphs']) == 2
    assert profile['paragraphs'][0]['notes']
    assert str(assertion['id']) in profile['paragraphs'][0]['notes'][0] or '你的直接表达' in profile['paragraphs'][0]['notes'][0]


def test_phase3_migration_is_idempotent(tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_phase3 import migrate

    db_path = tmp_path / 'phase3.db'
    conn = sqlite3.connect(db_path)
    conn.execute('CREATE TABLE users (id INTEGER PRIMARY KEY)')
    conn.execute('INSERT INTO users (id) VALUES (1)')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    migrate()
    conn = sqlite3.connect(db_path)
    conn.execute("INSERT INTO companion_profile (user_id, content) VALUES (1, '旧画像')")
    conn.execute(
        "INSERT INTO companion_decisions (user_id, title, situation) VALUES (1, '选择', '情境')")
    conn.commit()
    conn.close()

    migrate()
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute('SELECT content FROM companion_profile WHERE user_id = 1').fetchone()[0] == '旧画像'
        assert conn.execute('SELECT title FROM companion_decisions WHERE user_id = 1').fetchone()[0] == '选择'
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
    finally:
        conn.close()


def test_profile_synthesis_includes_profile_card_and_agent_memories(test_user):
    from backend.models.companion_memory import add_agent_memory
    from backend.services.companion_profile import process_companion_profile

    user_id = test_user['id']
    _enable(
        user_id,
        preferred_name='乐乐',
        about_user='我在深圳做软件，很在意边界感，不喜欢空洞安慰。',
    )
    add_agent_memory(
        user_id, 'preference', '周末一般不带电脑回家，除非特别紧急。',
        salience=7, pinned=True, source='manual', actor='user',
    )
    # 相处方式属于交流规则，不应被当成“你是谁”的画像材料
    add_agent_memory(
        user_id, 'style', '跟我说话时少用反问句，也别讲大道理。',
        salience=8, source='manual', actor='user',
    )
    provider = Phase3Provider()

    profile = process_companion_profile(user_id, provider=provider)

    assert profile['status'] == 'ready'
    prompt = provider.calls[-1]['prompt']
    assert '我在深圳做软件' in prompt
    assert '乐乐' in prompt
    assert '周末一般不带电脑回家' in prompt
    assert '跟我说话时少用反问句' not in prompt
    assert '不要按“记忆 1、记忆 2”逐条盘点' in prompt
    assert profile['profile_card_count'] == 1
    assert profile['memory_count'] == 1
    assert profile['material_summary'] == '资料卡、1 条记忆'


def test_profile_generate_uses_profile_card_without_forcing_backfill(
        app_with_aliases, client, test_user, monkeypatch):
    user_id = test_user['id']
    _enable(user_id, about_user='我在深圳做软件，最近在写 my-blog。')
    _configure_ai(user_id)
    provider = Phase3Provider()
    _use_provider(monkeypatch, provider)
    _login(client, test_user)

    response = client.post('/api/companion/profile/generate', json={})
    assert response.status_code == 202
    payload = response.get_json()
    assert payload.get('started_backfill') is not True

    run_pending_tasks(app_with_aliases)
    profile = get_companion_profile(user_id)
    assert profile['status'] == 'ready'
    assert profile['content'] == PROFILE_TEXT
    assert profile['profile_card_count'] == 1
    assert profile['memory_count'] == 0
    from backend.services.companion_profile import profile_payload
    assert profile_payload(user_id)['material_summary'] == '资料卡'
    assert '我在深圳做软件' in provider.calls[-1]['prompt']
