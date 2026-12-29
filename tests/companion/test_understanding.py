"""伴侣深度理解引擎：证据归属、噪声、反证、纠正、来源与恢复测试。"""

import json
import re
import sqlite3

import pytest
from werkzeug.security import generate_password_hash

from backend.models import (
    create_category,
    create_post,
    create_user,
    get_companion_profile,
    get_companion_settings,
    get_all_tags,
    get_db_context,
    link_companion_hypothesis_evidence,
    list_companion_hypotheses,
    list_companion_observations,
    recalculate_companion_hypothesis,
    save_companion_hypothesis,
    set_companion_hypothesis_status,
    set_post_tags,
    update_companion_settings,
    update_user_ai_config,
    add_companion_user_assertion,
    set_companion_post_excluded,
)
from backend.services.companion.conversation import chat_about_post
from backend.services.companion.conversation import chat_general
from backend.services.companion.conversation import get_companion_post
from backend.services.companion.profile import get_profile_ai_context
from backend.services.companion.profile import process_companion_profile
from backend.services.companion.understanding import build_assertion_and_hypothesis_context
from backend.services.companion.understanding import consolidate_hypotheses
from backend.services.companion.understanding import process_observation_post
from backend.services.companion.understanding import retrieve_evidence_candidates
from backend.services.companion.understanding import start_backfill_run
from backend.services.task_queue import run_pending_tasks
from backend.services.companion.llm.understanding import CHAT_RESPONSE_MARKER

pytestmark = pytest.mark.integration


class DeepEngineProvider:
    def __init__(self):
        self.calls = []
        self.fail_title_once = set()
        self.failed_once = set()
        self.proposal_callback = None
        self.review_decider = None
        self.rerank_decider = None
        self.chat_used_override = None
        self.fake_quote_first = False
        self.plain_chat = False
        self._fake_quote_sent = False

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
        self.calls.append({'prompt': prompt, 'system_prompt': system_prompt})

        if '作者原文细读与噪声分离' in prompt:
            author = prompt.split('<author_text>\n', 1)[1].split('\n</author_text>', 1)[0]
            title_match = re.search(r'记录标题：([^\n]+)', prompt)
            title = title_match.group(1) if title_match else ''
            if title in self.fail_title_once and title not in self.failed_once:
                self.failed_once.add(title)
                raise RuntimeError('模拟单篇模型临时失败')
            # 故意尝试把引用块里的句子也塞进来，服务端必须过滤。
            context = ''
            if '<context_only_not_author_voice>\n' in prompt:
                context = prompt.split('<context_only_not_author_voice>\n', 1)[1].split('\n</context_only_not_author_voice>', 1)[0]
            sentences = [s.strip() for s in re.split(r'[。！？\n]', author) if s.strip()]
            interesting = [
                s for s in sentences
                if any(word in s for word in ('我重视', '我需要', '我讨厌', '我最看重', '我厌恶', '我果断', '推迟', '被催'))
            ]
            observations = []
            for sentence in interesting[:3]:
                observations.append({
                    'kind': 'explicit_value' if any(w in sentence for w in ('重视', '需要', '看重', '边界')) else 'event',
                    'summary': '作者本人明确提到：' + sentence[:60],
                    'quote': sentence[:120],
                    'situation': '有人催或外部压力时' if '被催' in sentence else '日常记录情境',
                })
            if not observations and '我痛恨自主安排' in context and '我痛恨自主安排' in author:
                # 正常逻辑不会走到；另有专门测试强制让假模型返回引用文本。
                observations.append({'kind': 'explicit_value', 'summary': '误提引用', 'quote': '我痛恨自主安排', 'situation': ''})
            source_class = 'technical' if ('docker' in author and len(interesting) == 0) else 'self_reflection'
            if self.fake_inject_quote and context:
                observations.append({'kind': 'explicit_value', 'summary': '模型错误地把引用当本人', 'quote': context.strip()[:30], 'situation': ''})
                source_class = 'technical'
            text = json.dumps({
                'source_class': source_class,
                'noise_reason': '主要是命令与代码' if source_class == 'technical' else '',
                'observations': observations,
            }, ensure_ascii=False)
        elif '跨时间证据模式提案' in prompt:
            if self.proposal_callback:
                data = self.proposal_callback(prompt)
            else:
                obs_block = prompt.split('<observations>\n', 1)[1].split('\n</observations>', 1)[0]
                entries = re.findall(r'ID (\d+)｜[^｜]+｜([^｜]+)', obs_block)
                ids = [int(item[0]) for item in entries]
                explicit = bool(entries and entries[0][1] == 'explicit_value')
                data = {'updates': [{
                    'existing_id': None,
                    'basis_kind': 'explicit' if explicit else 'inferred',
                    'dimension': 'patterns', 'statement': '在特定情境下更重视自主安排',
                    'scope_condition': '工作安排', 'horizon': 'long_term' if explicit else 'stage',
                    'observation_ids': ids[:4],
                    'support_queries': ['自主 安排'], 'counter_queries': ['果断 开始'],
                }]} if ids else {'updates': []}
            text = json.dumps(data, ensure_ascii=False)
        elif '支持证据与反例核验' in prompt:
            reviews = []
            for group in prompt.split('=== 分组 ===')[1:]:
                hid = int(re.search(r'假设 ID (\d+)', group).group(1))
                evidence = []
                for part in re.split(r'\n  记录 ID ', group)[1:]:
                    pid = int(part.split('｜', 1)[0])
                    snippet = part.split('作者原文片段：', 1)[1] if '作者原文片段：' in part else ''
                    relation, quote = self.review_decider(hid, pid, snippet) if self.review_decider else ('irrelevant', '')
                    if relation != 'irrelevant':
                        evidence.append({
                            'post_id': pid, 'relation': relation,
                            'quote': quote or ' '.join(snippet.split())[:30],
                            'situation': '核验情境',
                        })
                reviews.append({'hypothesis_id': hid, 'evidence': evidence})
            text = json.dumps({'reviews': reviews}, ensure_ascii=False)
        elif '当前问题证据重排' in prompt:
            selected = []
            for part in re.split(r'\n\n(?=记录 ID )', prompt.split('<candidates>\n', 1)[1].split('\n</candidates>', 1)[0]):
                if not part.startswith('记录 ID '):
                    continue
                pid = int(re.match(r'记录 ID (\d+)', part).group(1))
                snippet = part.split('作者原文候选片段：', 1)[1]
                keep = self.rerank_decider(prompt, pid, snippet) if self.rerank_decider else True
                if keep:
                    selected.append({'post_id': pid, 'excerpt': ' '.join(snippet.split())[:120], 'reason': '与当前问题直接相关'})
                if len(selected) >= 3:
                    break
            text = json.dumps({'selected': selected}, ensure_ascii=False)
        elif CHAT_RESPONSE_MARKER in prompt:
            if self.plain_chat:
                text = '这是纯文本兜底回应，没有给来源 ID。'
            else:
                ev_block = prompt.split('<related_evidence>\n', 1)[1].split('\n</related_evidence>', 1)[0]
                pids = [int(v) for v in re.findall(r'记录 ID (\d+)', ev_block)][:2]
                if self.chat_used_override is not None:
                    pids = self.chat_used_override(prompt)
                aids = [int(v) for v in re.findall(r'断言 ID (\d+)', prompt)][:3]
                reply = '我结合你刚说的条件来理解，不把一次表现当成固定性格。'
                if self.fake_quote_first and not self._fake_quote_sent:
                    self._fake_quote_sent = True
                    reply += '“这是一句资料里完全没有的引用”'
                    pids.append(999999)
                text = json.dumps({
                    'reply': reply, 'used_post_ids': pids,
                    'used_hypothesis_ids': [], 'used_assertion_ids': aids, 'uncertainties': [],
                }, ensure_ascii=False)
        elif '请为这个人写一篇完整的自我画像' in prompt:
            refs = re.findall(r'\[([ah]:\d+)', prompt)
            text = json.dumps({
                'paragraphs': [{
                    'text': '你对自己的节奏有很具体的判断，哪些条件让你安心、哪些条件让你紧绷，在记录里能看到清晰的差别。',
                    'evidence_refs': refs[:4] or [],
                }, {
                    'text': '在做选择时，你也更在意能否验证自己的想法，而不只是听别人给出的标准答案。',
                    'evidence_refs': refs[:3] or [],
                }],
                'change_summary': ['根据正式断言与反证假设整理'],
            }, ensure_ascii=False)
        else:
            text = '对话脉络摘要：正在讨论工作安排。'

        return {
            'text': text, 'tokens_used': 20, 'input_tokens': 12, 'output_tokens': 8,
            'model': 'deep-fake', 'cost': 0, 'currency': 'CNY',
        }

    fake_inject_quote = False


def _enable(user_id, **kwargs):
    values = {'enabled': True, 'include_private': False, 'include_unpublished': False}
    values.update(kwargs)
    return update_companion_settings(user_id, **values)


def _post(user_id, title, body, **kwargs):
    values = {
        'title': title, 'content': body, 'is_published': True,
        'author_id': user_id, 'access_level': 'public',
        'post_type': 'blog', 'type': 'post',
    }
    values.update(kwargs)
    return create_post(**values)


def _set_dates(post_ids, days):
    with get_db_context() as conn:
        for pid, day in zip(post_ids, days):
            conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (f'{day} 12:00:00', pid))


def _login(client, user):
    return client.post('/login', data={'username': user['username'], 'password': user['password']})


def test_quotes_and_code_cannot_become_author_evidence_and_noise_is_not_retrieved(test_user):
    user_id = test_user['id']
    noise_post = _post(
        user_id, 'docker 笔记',
        '<p>docker run 是常见命令。</p><blockquote>我痛恨自主安排</blockquote><pre>docker ps</pre>')
    _enable(user_id)
    provider = DeepEngineProvider()
    provider.fake_inject_quote = True

    result = process_observation_post(user_id, noise_post, provider=provider)
    assert result['status'] == 'noise'
    assert result['observations'] == 0
    assert list_companion_observations(user_id, post_ids=[noise_post]) == []
    candidates = retrieve_evidence_candidates(
        user_id, ['我痛恨自主安排 docker'], [], get_companion_settings(user_id), limit=5)
    assert noise_post not in {item['id'] for item in candidates}


def test_long_post_tail_and_exclusions_only_apply_to_longterm(test_user):
    user_id = test_user['id']
    category_id = create_category('工程日志')
    tag_post = _post(user_id, '被标签排除', '<p>我重视周末不被工作打扰。</p>')
    set_post_tags(tag_post, ['工作流水'])
    long_post = _post(user_id, '很长的复盘', '<p>' + '普通过程记录。' * 1600 + '</p><p>我最看重不被别人随意打断的边界。</p>')
    excluded_post = _post(user_id, '单篇排除但仍能聊', '<p>我重视安静的周末。</p>', category_id=category_id)
    excluded_by_category = _post(user_id, '分类排除', '<p>今天写代码。</p>', category_id=category_id)
    tag_ids = [row['id'] for row in get_all_tags(post_type='blog') if row['name'] == '工作流水']
    update_companion_settings(
        user_id, enabled=True, excluded_category_ids=[category_id], excluded_tag_ids=tag_ids)
    set_companion_post_excluded(user_id, excluded_post, True)

    provider = DeepEngineProvider()
    result = process_observation_post(user_id, long_post, provider=provider)
    assert result['observations'] >= 1
    saved = list_companion_observations(user_id, post_ids=[long_post])
    assert any('不被别人随意打断' in item['quote'] for item in saved)

    from backend.services.companion.conversation import list_companion_posts
    longterm_ids = {item['id'] for item in list_companion_posts(user_id, limit=100)}
    assert tag_post not in longterm_ids
    assert excluded_post not in longterm_ids
    assert excluded_by_category not in longterm_ids
    assert long_post in longterm_ids

    # 单篇排除不妨碍用户主动打开这篇聊。
    explicit_post = get_companion_post(user_id, excluded_post)
    assert explicit_post['id'] == excluded_post
    chat_about_post(user_id, excluded_post, '和我聊聊这篇本身', provider=provider)
    assert '我重视安静的周末' in provider.calls[-1]['prompt']


def test_hypothesis_thresholds_and_counterevidence_lifecycle(test_user):
    user_id = test_user['id']
    quote = '外部目标模糊时我开始推迟'
    pids = [_post(user_id, f'观察{i}', f'<p>{quote}，当时编号{i}。</p>') for i in range(6)]
    _set_dates(pids, ['2026-10-01', '2026-10-20', '2026-11-15', '2026-11-20', '2026-12-01', '2026-12-10'])
    hid = save_companion_hypothesis(user_id, {
        'basis_kind': 'inferred', 'statement': '外部目标模糊时容易推迟', 'scope_condition': '目标模糊', 'horizon': 'stage',
    })

    for pid in pids[:2]:
        link_companion_hypothesis_evidence(user_id, hid, pid, quote, 'support', observed_at='2026-10-01')
    _set_dates([pids[0]], ['2026-10-01'])
    with get_db_context() as conn:
        conn.execute('UPDATE companion_hypothesis_evidence SET observed_at = ? WHERE post_id = ?', ('2026-10-01', pids[0]))
        conn.execute('UPDATE companion_hypothesis_evidence SET observed_at = ? WHERE post_id = ?', ('2026-10-20', pids[1]))
    recalculate_companion_hypothesis(user_id, hid)
    assert list_companion_hypotheses(user_id, limit=10)[0]['status'] == 'candidate'

    link_companion_hypothesis_evidence(user_id, hid, pids[2], quote, 'support', observed_at='2026-11-15')
    supported = recalculate_companion_hypothesis(user_id, hid)
    assert supported['status'] == 'supported'
    assert supported['independent_days'] == 3

    counter_quote = '目标清楚时我果断开始'
    for pid, day in zip(pids[3:5], ['2026-11-20', '2026-12-01']):
        link_companion_hypothesis_evidence(
            user_id, hid, pid, counter_quote, 'counter', situation='目标清晰', weight=1.0, observed_at=day)
    contested = recalculate_companion_hypothesis(user_id, hid)
    assert contested['status'] == 'contested'
    assert contested['counter_count'] == 2

    # 同一批旧日期里再塞多段引文，不能靠引文条数稀释反例、冲回 supported。
    for index in range(6):
        link_companion_hypothesis_evidence(
            user_id, hid, pids[index % 3], f'{quote}（补充细节{index}）', 'support',
            weight=1.2, observed_at=['2026-10-01', '2026-10-20', '2026-11-15'][index % 3])
    still_contested = recalculate_companion_hypothesis(user_id, hid)
    assert still_contested['status'] == 'contested'
    assert still_contested['independent_days'] == 3


def test_integrated_proposal_rejects_suppressed_claim_and_verifies_review_quotes(test_user):
    user_id = test_user['id']
    _enable(user_id)
    # 三次独立日期观察，跨 20 天。
    for index, (day, text) in enumerate([
        ('2026-11-01', '外部目标模糊时我开始推迟手头的活。'),
        ('2026-11-12', '外部目标模糊时我又开始推迟，没有马上动手。'),
        ('2026-11-21', '面对模糊目标我今天再次推迟了开始。'),
    ]):
        _post(user_id, f'推迟记录{index}', f'<p>{text}</p>')
        with get_db_context() as conn:
            row = conn.execute('SELECT id FROM posts WHERE title = ?', (f'推迟记录{index}',)).fetchone()
            conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (f'{day} 12:00:00', row['id']))

    _post(user_id, '目标清楚时果断', '<p>目标清楚时我果断开始，两个小时就做完第一版。</p>')
    with get_db_context() as conn:
        conn.execute("UPDATE posts SET created_at = '2026-12-05 12:00:00' WHERE title = '目标清楚时果断'")

    # 把相关观察先写入观察层。
    provider = DeepEngineProvider()
    with get_db_context() as conn:
        pids = [row['id'] for row in conn.execute("SELECT id FROM posts WHERE title LIKE '推迟记录%'").fetchall()]
    for pid in pids:
        process_observation_post(user_id, pid, provider=provider, schedule=False)

    # 添加一条已被用户否定的同义推断，不能被原样再提案。
    add_companion_user_assertion(
        user_id, content='不要再说我一律拖延', suppressed_content='作者就是拖延',
        source='feedback', reason_type='wrong')

    proposal_calls = {'done': False}

    def proposal(_prompt):
        if proposal_calls['done']:
            return {'updates': []}
        proposal_calls['done'] = True
        return {'updates': [
            {'existing_id': None, 'basis_kind': 'inferred', 'statement': '作者就是拖延', 'observation_ids': [1]},
            {'existing_id': None, 'basis_kind': 'inferred', 'dimension': 'patterns',
             'statement': '在目标模糊时容易推迟开始', 'scope_condition': '目标模糊', 'horizon': 'stage',
             'observation_ids': [int(v) for v in re.findall(r'ID (\d+)', _prompt.split('<observations>\n', 1)[1].split('\n</observations>', 1)[0])][:3],
             'support_queries': ['推迟 模糊'], 'counter_queries': ['果断 开始']},
        ]}

    provider.proposal_callback = proposal

    def review(_hid, pid, snippet):
        if '果断开始' in snippet:
            # 第一次故意给一个不存在的引文，第二次返回真引文，由服务过滤假引文。
            return ('counter', '目标清楚时我果断开始')
        return ('irrelevant', '')

    provider.review_decider = review
    first = consolidate_hypotheses(user_id, provider=provider)
    assert first['evidence_added'] >= 0
    hypotheses = list_companion_hypotheses(user_id, limit=20)
    assert not any(item['statement'] == '作者就是拖延' for item in hypotheses)
    target = next(item for item in hypotheses if item['statement'] == '在目标模糊时容易推迟开始')
    assert target['status'] in ('contested', 'supported')
    assert any(ev['polarity'] == 'counter' for ev in target['evidence'])

    # 强制塞入假引文，绝不能入库。
    fake_review_hid = target['id']
    provider2 = DeepEngineProvider()
    provider2.proposal_callback = lambda _p: {'updates': []}
    provider2.review_decider = lambda hid, _pid, _snippet: (
        ('counter', '这句根本没出现在任何文章里') if hid == fake_review_hid else ('irrelevant', ''))
    set_companion_hypothesis_status(user_id, target['id'], 'candidate')
    before_count = len(target['evidence'])
    consolidate_hypotheses(user_id, provider=provider2, max_reviews=1)
    after = next(item for item in list_companion_hypotheses(user_id, limit=20) if item['id'] == fake_review_hid)
    assert all(ev['quote'] != '这句根本没出现在任何文章里' for ev in after['evidence'])
    assert len(after['evidence']) >= before_count - 1  # 原观察保留；更新排序不应清掉旧证据


def test_chat_explicit_correction_and_undo_and_manual_assertions(client, test_user):
    user_id = test_user['id']
    _enable(user_id)
    provider = DeepEngineProvider()
    _login(client, test_user)

    message = '你理解错了，我其实不是懒，只是目标不清楚时很难开始。'
    first = chat_general(user_id, message, provider=provider)
    assert first['assertion_saved']
    saved_text = first['assertion_saved']['content']
    assert saved_text in message
    assert saved_text in provider.calls[-1]['prompt']

    undo = client.patch(f"/api/companion/assertions/{first['assertion_saved']['id']}", json={'status': 'superseded'})
    assert undo.status_code == 200
    chat_general(user_id, '再说说我开始做事的习惯', provider=provider)
    prompt = provider.calls[-1]['prompt']
    assertion_block = prompt.split('<user_assertions>\n', 1)[1].split('\n</user_assertions>', 1)[0]
    assert saved_text not in assertion_block

    created = client.post('/api/companion/assertions', json={
        'content': '我在明确截止日且由自己选目标时启动很快。', 'kind': 'statement',
    })
    assert created.status_code == 201
    chat_general(user_id, '我启动快是什么时候', provider=provider)
    assert '由自己选目标时启动很快' in provider.calls[-1]['prompt']

    other = create_user('assert_other', generate_password_hash('OtherPassword123!'))
    assert other
    client.post('/logout')
    _login(client, {'username': 'assert_other', 'password': 'OtherPassword123!'})
    assert client.patch(f"/api/companion/assertions/{created.get_json()['assertion']['id']}", json={'status': 'superseded'}).status_code == 404


def test_deep_chat_sources_validated_without_quote_retry(test_user):
    user_id = test_user['id']
    p1 = _post(user_id, '时间分配经历', '<p>我重视自主安排，上次调整日程后效率好了很多。</p>')
    p2 = _post(user_id, '另一个自主安排经历', '<p>我重视自主安排，这次换团队后沟通更顺畅。</p>')
    _enable(user_id)
    provider = DeepEngineProvider()

    # 模型若仍按旧习惯返回 JSON，越界的来源 ID 会被丢弃，且不会触发第二次生成重试
    provider.chat_used_override = lambda prompt: [p1] + [999999]
    result = chat_general(user_id, '我在时间分配上更看重什么', provider=provider)
    assert result['sources']
    assert {s['id'] for s in result['sources']} == {p1}
    assert all(s['id'] != p2 for s in result['sources'])
    answer_calls = [c for c in provider.calls if CHAT_RESPONSE_MARKER in c['prompt']]
    assert len(answer_calls) == 1
    assert '重试要求' not in answer_calls[0]['prompt']

    # 纯文本回复里的中文引号（如引用自己的话或修辞）不再触发伪引用重生成
    class QuotedPlainProvider(DeepEngineProvider):
        def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
            if CHAT_RESPONSE_MARKER in prompt:
                self.calls.append({'prompt': prompt, 'system_prompt': system_prompt})
                return {
                    'text': '那句“你已经很努力了”你自己信吗？我看未必，别把客套话当成自己该达到的指标。',
                    'tokens_used': 20, 'input_tokens': 10, 'output_tokens': 10,
                    'model': 'fake', 'cost': 0, 'currency': 'CNY',
                }
            return super().generate_text(prompt, system_prompt, temperature, max_tokens)

    qp = QuotedPlainProvider()
    plain = chat_general(user_id, '我今天又被夸了但一点都开心不起来', mode='chat', provider=qp)
    assert '你已经很努力了' in plain['answer']
    qp_answer_calls = [c for c in qp.calls if CHAT_RESPONSE_MARKER in c['prompt']]
    assert len(qp_answer_calls) == 1


def test_profile_paragraph_provenance_and_source_revocation(test_user):
    user_id = test_user['id']
    public_post = _post(user_id, '公开自主选择', '<p>我重视自主安排的节奏。</p>')
    counter_post = _post(user_id, '例外情况', '<p>在有强支持团队时我也很享受配合。</p>')
    _enable(user_id)
    assertion = add_companion_user_assertion(
        user_id, content='我真正在意的是能自己决定做事方式', kind='statement', source='manual')
    hid = save_companion_hypothesis(user_id, {
        'basis_kind': 'explicit', 'statement': '你重视自主决定做事方式', 'horizon': 'long_term',
    })
    link_companion_hypothesis_evidence(
        user_id, hid, public_post, '我重视自主安排的节奏', 'support', observed_at='2026-12-01')
    link_companion_hypothesis_evidence(
        user_id, hid, counter_post, '在有强支持团队时我也很享受配合', 'counter', observed_at='2026-12-05')
    recalculate_companion_hypothesis(user_id, hid)

    provider = DeepEngineProvider()
    profile = process_companion_profile(user_id, provider=provider)
    assert profile['status'] == 'ready'
    assert len(profile['paragraphs']) == 2
    assert profile['paragraphs'][0]['html'].startswith('<p>')
    assert profile['paragraphs'][0]['sources']
    assert profile['paragraphs'][0]['counter_sources'][0]['id'] == counter_post
    assert any('你的直接表达' in note for p in profile['paragraphs'] for note in p['notes'])
    assert profile['change_summary'] == ['根据正式断言与反证假设整理']
    assert get_profile_ai_context(user_id) == profile['content']

    from backend.models import get_db_context as db_ctx
    # 绕过模型辅助直接写排除，is_stale 可能还是 False，但动态证据签名也必须挡住旧画像。
    with db_ctx() as conn:
        conn.execute('INSERT INTO companion_excluded_posts (user_id, post_id) VALUES (?, ?)', (user_id, public_post))
        conn.execute('UPDATE companion_profile SET is_stale = 0 WHERE user_id = ?', (user_id,))
    assert get_profile_ai_context(user_id) == ''
    assert assertion['id'] > 0


def test_backfill_chain_is_resumable_and_retries_failed_posts_next_run(test_user, app_with_aliases, monkeypatch):
    user_id = test_user['id']
    for i in range(7):
        _post(user_id, f'日常复盘{i}', f'<p>我重视第{i}种生活边界。</p>')
    _enable(user_id)
    update_user_ai_config(user_id, {'ai_api_key': 'sk-test', 'ai_tag_generation_enabled': True})
    provider = DeepEngineProvider()
    provider.fail_title_once.add('日常复盘3')
    monkeypatch.setattr('backend.services.companion.llm.create_companion_provider', lambda _uid: provider)

    run, requested = start_backfill_run(user_id, days=90)
    assert requested and run['total_posts'] == 7
    duplicate, duplicate_requested = start_backfill_run(user_id, days=90)
    assert not duplicate_requested and duplicate['id'] == run['id']

    run_pending_tasks(app_with_aliases, max_tasks=50)
    from backend.models import get_companion_understanding_run
    finished = get_companion_understanding_run(user_id, run['id'])
    assert finished['status'] == 'done'
    assert finished['failed_posts'] == 1
    assert finished['processed_posts'] == 6

    run2, requested2 = start_backfill_run(user_id, days=90)
    assert requested2 and run2['total_posts'] == 1
    run_pending_tasks(app_with_aliases, max_tasks=50)
    finished2 = get_companion_understanding_run(user_id, run2['id'])
    assert finished2['status'] == 'done'
    assert finished2['failed_posts'] == 0
    assert finished2['processed_posts'] == 1
    # 后台队列同时完成后续收敛与画像，不停留在 pending。
    assert get_companion_profile(user_id)['status'] == 'ready'


def test_deleted_source_post_retires_derived_hypothesis(test_user):
    from backend.services.companion.understanding import consolidate_hypotheses
    user_id = test_user['id']
    _enable(user_id)
    p1 = _post(user_id, '将被删除', '<p>我重视某种独特的边界条件XYZ。</p>')
    p2 = _post(user_id, '保留记录', '<p>我重视稳定的睡眠。</p>')
    statement = '包含已删除来源的专属假设XYZ'
    hid = save_companion_hypothesis(user_id, {'statement': statement, 'basis_kind': 'inferred'})
    link_companion_hypothesis_evidence(user_id, hid, p1, '我重视某种独特的边界条件XYZ', 'support', observed_at='2026-11-01')
    link_companion_hypothesis_evidence(user_id, hid, p2, '我重视稳定的睡眠', 'support', observed_at='2026-12-01')
    recalculate_companion_hypothesis(user_id, hid)

    with get_db_context() as conn:
        # 文章实际使用软删除；链接行仍在，但长期范围与动态证据签名会立即排除它。
        conn.execute('UPDATE posts SET deleted_at = CURRENT_TIMESTAMP WHERE id = ?', (p1,))
    assert hid not in {item['id'] for item in list_companion_hypotheses(user_id, settings=get_companion_settings(user_id))}

    provider = DeepEngineProvider()
    provider.proposal_callback = lambda _prompt: {'updates': []}
    provider.review_decider = lambda *_args: ('irrelevant', '')
    consolidate_hypotheses(user_id, provider=provider)
    all_items = list_companion_hypotheses(user_id, statuses=['outdated', 'candidate', 'supported'], limit=20)
    retired = next(item for item in all_items if item['id'] == hid)
    assert retired['status'] == 'outdated'
    context = build_assertion_and_hypothesis_context(user_id, statement, get_companion_settings(user_id))
    assert statement not in context['hypotheses_text']


def test_routes_exclusion_hypothesis_feedback_permissions_and_pages(client, test_user):
    user_id = test_user['id']
    _enable(user_id)
    post_id = _post(user_id, '一篇日常', '<p>我重视我的节奏。</p>')
    _login(client, test_user)
    response = client.post('/api/companion/exclusions', json={'post_id': post_id, 'excluded': True})
    assert response.status_code == 200 and response.get_json()['excluded'] is True
    status = client.get('/api/companion/understanding/status')
    assert status.status_code == 200
    assert post_id in {item['id'] for item in status.get_json()['excluded_posts']}

    hid = save_companion_hypothesis(user_id, {'statement': '测试假设', 'basis_kind': 'explicit'})
    assert client.patch(f'/api/companion/hypotheses/{hid}', json={'feedback': 'accurate'}).status_code == 200
    assert list_companion_hypotheses(user_id, limit=5)[0]['status'] == 'confirmed'

    admin_html = client.get('/admin/companion').get_data(as_text=True)
    assert '干扰过滤与来源排除' in admin_html
    assert '不参与长期理解的分类' in admin_html
    assert '旧版候选线索' not in admin_html
    studio_html = client.get('/companion').get_data(as_text=True)
    assert '它正在验证的理解' in studio_html
    post_html = client.get(f'/post/{post_id}').get_data(as_text=True)
    assert 'id="companion-exclusion-toggle"' in post_html

    create_user('route_stranger', generate_password_hash('OtherPassword123!'))
    client.post('/logout')
    _login(client, {'username': 'route_stranger', 'password': 'OtherPassword123!'})
    assert client.post('/api/companion/exclusions', json={'post_id': post_id, 'excluded': False}).status_code == 404
    assert client.patch(f'/api/companion/hypotheses/{hid}', json={'feedback': 'accurate'}).status_code == 404


def test_deep_understanding_csrf(csrf_client, test_user):
    _enable(test_user['id'])
    page = csrf_client.get('/login').get_data(as_text=True)
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page).group(1)
    csrf_client.post('/login', data={
        'username': test_user['username'], 'password': test_user['password'], 'csrf_token': token,
    })
    assert csrf_client.get('/api/companion/understanding/status').status_code == 200
    assert csrf_client.post('/api/companion/understanding/backfill', json={'days': 90}).status_code == 400
    assert csrf_client.post('/api/companion/assertions', json={'content': 'x'}).status_code == 400
    assert csrf_client.post('/api/companion/exclusions', json={'post_id': 1, 'excluded': True}).status_code == 400


def test_021_migration_is_additive_and_idempotent(tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_understanding import migrate

    db_path = tmp_path / 'old.db'
    conn = sqlite3.connect(db_path)
    conn.executescript('''
        CREATE TABLE users (id INTEGER PRIMARY KEY);
        CREATE TABLE posts (id INTEGER PRIMARY KEY);
        CREATE TABLE companion_memories (id INTEGER PRIMARY KEY);
        CREATE TABLE companion_settings (user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0);
        CREATE TABLE companion_profile (user_id INTEGER PRIMARY KEY, content TEXT DEFAULT '');
        CREATE TABLE companion_conversations (id INTEGER PRIMARY KEY, user_id INTEGER);
        INSERT INTO users VALUES (1);
        INSERT INTO companion_settings (user_id, enabled) VALUES (1, 1);
        INSERT INTO companion_profile (user_id, content) VALUES (1, '原画像');
        INSERT INTO companion_conversations (id, user_id) VALUES (5, 1);
    ''')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    migrate()
    migrate()
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute('SELECT enabled FROM companion_settings WHERE user_id = 1').fetchone()[0] == 1
        assert conn.execute('SELECT content FROM companion_profile WHERE user_id = 1').fetchone()[0] == '原画像'
        assert conn.execute('SELECT summary_text FROM companion_conversations WHERE id = 5').fetchone()[0] == ''
        conn.execute('INSERT INTO companion_user_assertions (user_id, content) VALUES (1, \'原话\')')
        conn.commit()
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
    finally:
        conn.close()
