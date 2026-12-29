"""伴侣“活着的理解地图”测试：画像退出模型、盲评隔离、防谄媚、规则、回路例外、误读、低频主动与升级。"""

from datetime import timedelta
import json
import re
import sqlite3

import pytest
from werkzeug.security import generate_password_hash

from backend.models import (
    create_category,
    create_post,
    create_user,
    get_companion_decision,
    get_companion_settings,
    get_db_context,
    link_companion_hypothesis_evidence,
    list_companion_hypotheses,
    list_companion_messages,
    recalculate_companion_hypothesis,
    save_companion_hypothesis,
    set_companion_hypothesis_status,
    set_companion_post_excluded,
    update_companion_settings,
    add_companion_user_assertion,
    add_companion_rule,
    list_companion_rules,
    list_companion_misreads,
    create_companion_thread,
    list_companion_threads,
    add_companion_message,
    get_general_conversation,
)
from backend.services.companion.conversation import chat_general
from backend.services.companion.conversation import general_conversation_payload
from backend.services.companion.living import build_blind_context
from backend.services.companion.living import build_interaction_rules_text
from backend.services.companion.living import build_misread_self_check_text
from backend.services.companion.living import detect_agenda
from backend.services.companion.living import expand_cross_concept_queries
from backend.services.companion.living import run_proactive_check
from backend.services.companion.living import pre_check_proactive_gate
from backend.services.companion.living import submit_proactive_feedback
from backend.services.companion.living import post_companion_milestone
from backend.services.companion.understanding import build_deep_chat_sections
from backend.services.companion.understanding import consolidate_hypotheses
from backend.services.companion.understanding import retrieve_evidence_candidates
from backend.services.companion.decision import create_decision_card
from backend.services.companion.decision import update_decision_card
from backend.services.companion.decision import review_decision_card
from backend.utils.timezone import local_now, local_to_utc
from backend.services.companion.llm.understanding import CHAT_RESPONSE_MARKER

pytestmark = pytest.mark.integration

PORTRAIT_MARKER = 'PRIVATE_PORTRAIT_SHOULD_NOT_FEED_MODEL'
ASSERTION_MARKER = '用户偏好断言秘密标记XYZ'
HYPOTHESIS_MARKER = '假设观点秘密标记ABC'
MISREAD_MARKER = 'AI误读笔记秘密标记M'
RULE_MARKER = '相处规则秘密标记R'
HISTORY_MARKER = '上一轮伴侣说的话秘密标记H'
PRIVATE_SECRET = '私密排除文章里的秘密句子QWERTY'


class LivingProvider:
    def __init__(self):
        self.calls = []
        self.proposal_handler = None
        self.review_handler = None
        self.chat_handler = None
        self.proactive_decider = None
        self.last_blind_reply = '盲评独立判断：先别管以往印象，单看现金流底线，先确认六个月支出的安全垫再决定。'

    def _result(self, payload):
        text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        return {
            'text': text, 'tokens_used': 15, 'input_tokens': 10, 'output_tokens': 5,
            'model': 'living-fake', 'cost': 0, 'currency': 'CNY',
        }

    def generate_text(self, prompt, system_prompt=None, temperature=0.7, max_tokens=2000):
        self.calls.append({'prompt': prompt, 'system_prompt': system_prompt})
        if '作者原文细读与噪声分离' in prompt:
            author = prompt.split('<author_text>\n', 1)[1].split('\n</author_text>', 1)[0]
            sentences = [s.strip() for s in re.split(r'[。！？\n]', author) if s.strip()]
            obs = [{
                'kind': 'change' if '以前' in s else ('explicit_value' if '我重视' in s else 'event'),
                'summary': s[:80], 'quote': s[:160], 'situation': '作者记录的处境',
            } for s in sentences if len(s) >= 8]
            return self._result({'source_class': 'self_reflection', 'noise_reason': '', 'observations': obs[:4]})
        if '跨时间证据模式提案' in prompt:
            data = self.proposal_handler(prompt) if self.proposal_handler else {'updates': []}
            return self._result(data)
        if '支持证据与反例核验' in prompt:
            data = self.review_handler(prompt) if self.review_handler else {'reviews': []}
            return self._result(data)
        if '当前问题证据重排' in prompt:
            selected = []
            cand_text = prompt.split('<candidates>\n', 1)[1].split('\n</candidates>', 1)[0]
            for part in re.split(r'\n\n(?=记录 ID )', cand_text):
                if not part.startswith('记录 ID '):
                    continue
                pid = int(re.match(r'记录 ID (\d+)', part).group(1))
                snippet = part.split('作者原文候选片段：', 1)[1]
                selected.append({'post_id': pid, 'excerpt': ' '.join(snippet.split())[:200], 'reason': '相关'})
                if len(selected) >= 3:
                    break
            return self._result({'selected': selected})
        if '不带过去印象的独立盲评' in prompt:
            return self._result({
                'reply': self.last_blind_reply, 'used_post_ids': [], 'key_conditions': ['现金流底线'],
            })
        if CHAT_RESPONSE_MARKER in prompt:
            if self.chat_handler:
                data = self.chat_handler(prompt)
                if data is not None:
                    return self._result(data)
            ev_block = prompt.split('<related_evidence>\n', 1)[1].split('\n</related_evidence>', 1)[0]
            pids = [int(v) for v in re.findall(r'记录 ID (\d+)', ev_block)][:2]
            return self._result({
                'reply': '我听见你这次的处境了，我们按具体条件来看。',
                'used_post_ids': pids, 'used_hypothesis_ids': [], 'used_assertion_ids': [],
                'uncertainties': [],
                'blind_comparison': '熟悉视角看到你以往在自主条件下更投入，盲评提醒现金流底线；两者指向先验证退路而非直接裸辞。',
            })
        if '盲评决策视角' in prompt:
            return self._result({
                'core_question': '现金底线与退出的可逆性',
                'summary': '盲评结论：先核算六个月刚性支出与三个月退出窗口，不要被对自由的渴望或恐惧推着走。',
                'key_tradeoffs': ['稳定现金流 vs 自主节奏'], 'watch_out_for': ['把担心当事实'],
            })
        if '个人决策分析卡' in prompt:
            opt_block = prompt.split('候选选项（必须逐项分析）：\n', 1)[1].split('\n\n', 1)[0]
            options = [line[2:] for line in opt_block.splitlines() if line.startswith('- ')]
            return self._result({
                'core_question': '怎样在不丢基本保障的前提下争取自主空间',
                'underlying_question': '自主与安全的具体配比',
                'criteria': [{'name': '自主节奏', 'reason': '来自断言与原话', 'source_ids': []}],
                'options': [{
                    'name': o, 'satisfies': ['部分自主'], 'sacrifices': ['部分确定性'], 'unknowns': ['实际权限'],
                } for o in options],
                'missing_facts': ['真实审批权限'], 'smallest_test': '一周访谈两位内部调岗同事',
                'falsifier_signal': '连续两周独立安排的工作时间仍少于每天1小时',
                'reflection_question': '哪条底线一旦碰了就一定不做？',
                'blind_comparison': '盲评强调六个月现金底线，熟悉视角看到你多次在自主环境下恢复投入，先小步验证最稳。',
            })
        if '请做一次温和的“决策结果回看”' in prompt:
            return self._result({
                'reflection': '当初担心的收入中断没有出现，实际发生的是职责范围逐步扩大。',
                'understanding_update': '在收入不变且内部调岗条件下，你对现金流风险的担心权重偏高。',
            })
        if '请决定是否在此刻主动给用户发一条轻消息' in prompt:
            if self.proactive_decider:
                return self._result(self.proactive_decider(prompt))
            return self._result({
                'should_send': True,
                'message': '之前那个选择到了我们约好回看的时间，后来现实里怎样了？想说的时候跟我说说，不用急着写总结。',
            })
        if '请为这个人写一篇完整的自我画像' in prompt:
            return self._result({
                'paragraphs': [{'text': PORTRAIT_MARKER + '：你在安稳与自主之间逐步走出自己的路。', 'evidence_refs': []}],
                'change_summary': [],
            })
        return self._result('对话脉络摘要：围绕工作选择继续讨论。')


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


def _login(client, user):
    return client.post('/login', data={'username': user['username'], 'password': user['password']})


def test_profile_never_enters_chat_or_decision_model_prompts(test_user):
    user_id = test_user['id']
    _enable(user_id)
    add_companion_user_assertion(user_id, content=ASSERTION_MARKER + '：我重视自主节奏', source='manual')
    provider = LivingProvider()

    from backend.services.companion.profile import process_companion_profile
    profile = process_companion_profile(user_id, provider=provider)
    assert PORTRAIT_MARKER in profile['content']

    provider.calls.clear()
    chat_general(user_id, '我最近在想工作的节奏与自主性怎么平衡', provider=provider)
    for call in provider.calls:
        assert PORTRAIT_MARKER not in call['prompt']
        assert 'self_portrait_background' not in call['prompt']

    provider.calls.clear()
    decision = create_decision_card(user_id, {
        'title': '要不要调岗', 'situation': '现在岗位稳定但缺少自主空间，想争取内部调岗。',
        'options': ['留在原岗', '内部调岗'], 'risks': '怕适应不了', 'expected_outcome': '多一点自主安排',
    }, provider=provider)
    blind_prompts = [c['prompt'] for c in provider.calls if '盲评决策视角' in c['prompt']]
    full_prompts = [c['prompt'] for c in provider.calls if '个人决策分析卡' in c['prompt']]
    assert len(blind_prompts) == 1 and len(full_prompts) == 1
    assert PORTRAIT_MARKER not in full_prompts[0]
    assert ASSERTION_MARKER in full_prompts[0]
    assert ASSERTION_MARKER not in blind_prompts[0]
    assert blind_prompts[0].find('留在原岗') > 0
    assert decision['blind_analysis']['summary']
    assert decision['falsifier_signal'] == '连续两周独立安排的工作时间仍少于每天1小时'
    assert decision['perspective_diff']


def test_blind_context_and_chat_strictly_isolated_from_labels_and_history(test_user):
    user_id = test_user['id']
    settings = _enable(user_id, include_private=False)
    _post(user_id, '公开事实记录', '<p>上个月项目延期了三天，最后我连续两周每天加班两小时才补上。</p>')
    private_post = _post(
        user_id, '私密排除记录', f'<p>{PRIVATE_SECRET}。</p>', access_level='private')
    public_but_excluded = _post(user_id, '手动排除记录', f'<p>{PRIVATE_SECRET} 也写在这里。</p>')
    set_companion_post_excluded(user_id, public_but_excluded, True)
    assert private_post and public_but_excluded

    add_companion_user_assertion(user_id, content=ASSERTION_MARKER, kind='statement', source='manual')
    hid = save_companion_hypothesis(user_id, {
        'statement': HYPOTHESIS_MARKER, 'basis_kind': 'explicit', 'hypothesis_kind': 'pattern',
    })
    assert hid > 0
    add_companion_rule(user_id, rule=RULE_MARKER + '：别给建议', source_type='explicit')
    from backend.models import upsert_companion_misread
    upsert_companion_misread(user_id, MISTAKEN := MISREAD_MARKER + '把打磨当拖延', '其实是在享受做扎实', source_type='bubble')
    assert MISTAKEN

    conversation = __import__('backend.models', fromlist=['get_or_create_general_conversation']).get_or_create_general_conversation(user_id)
    add_companion_message(conversation['id'], 'user', '上一轮用户背景话语')
    add_companion_message(conversation['id'], 'assistant', HISTORY_MARKER)
    from backend.models import create_companion_decision, update_companion_decision
    review_marker = 'AI回看启发秘密标记Z'
    d_row = create_companion_decision(user_id, {
        'title': '加班赶工选择', 'situation': '上次也加班赶工', 'options': ['加班', '延期'], 'analysis': {},
        'final_choice': '加班', 'choice_reason': '怕耽误进度', 'outcome': '项目保住了', 'review_at': '2026-11-01',
    })
    update_companion_decision(user_id, d_row['id'], {
        'status': 'reviewed', 'final_choice': '加班', 'outcome': '项目保住了', 'outcome_insight': review_marker,
    })

    provider = LivingProvider()
    result = chat_general(user_id, '我现在面对一个项目延期和加班的选择，要不要继续加班赶工', provider=provider, blind=True)
    assert result['blind'] and result['blind']['reply'] == provider.last_blind_reply
    assert result['blind_comparison']

    blind_prompts = [c['prompt'] for c in provider.calls if '不带过去印象的独立盲评' in c['prompt']]
    full_prompts = [c['prompt'] for c in provider.calls if CHAT_RESPONSE_MARKER in c['prompt']]
    assert len(blind_prompts) == 1
    assert len(full_prompts) == 1
    blind_prompt = blind_prompts[0]
    full_prompt = full_prompts[0]
    for forbidden in (
        PORTRAIT_MARKER, ASSERTION_MARKER, HYPOTHESIS_MARKER, MISREAD_MARKER,
        RULE_MARKER, HISTORY_MARKER, PRIVATE_SECRET, '上一轮用户背景话语', review_marker, 'decision_history',
    ):
        assert forbidden not in blind_prompt, f'盲评上下文泄漏了不应有的信息: {forbidden}'
    assert review_marker in full_prompt  # 全视角可以看到历史选择与实际结果做校准

    # 全视角仍然能拿到断言、规则、误读自检与历史对话；盲评先跑，结果作为对照进入全视角。
    assert ASSERTION_MARKER in full_prompt
    assert RULE_MARKER in full_prompt
    assert MISREAD_MARKER in full_prompt
    assert HISTORY_MARKER in full_prompt
    assert provider.last_blind_reply in full_prompt
    assert '<independent_blind_review>' in full_prompt
    blind_index = next(i for i, c in enumerate(provider.calls) if '不带过去印象的独立盲评' in c['prompt'])
    full_index = next(i for i, c in enumerate(provider.calls) if CHAT_RESPONSE_MARKER in c['prompt'])
    assert blind_index < full_index

    # 消息持久化 meta，GET 会话接口原样返回双视角卡数据。
    payload = general_conversation_payload(user_id, limit=20)
    blind_msgs = [m for m in payload['messages'] if m.get('meta', {}).get('blind')]
    assert len(blind_msgs) == 1
    assert blind_msgs[0]['meta']['blind']['comparison'] == result['blind_comparison']

    # 盲评独立上下文单元测试：连 manual exclusion 的公开文章也不能进。
    blind_sections = build_blind_context(user_id, '加班赶工和PRIVATE_SECRET句子QWERTY', settings)
    assert PRIVATE_SECRET not in blind_sections['text']


def test_no_sycophancy_and_agenda_rules_present_in_prompt(test_user):
    user_id = test_user['id']
    _enable(user_id)
    provider = LivingProvider()
    chat_general(user_id, '你先别给建议，今天被领导当众说了一顿，心里特别堵，就想找个人说说。', mode='understand', provider=provider)
    prompt = provider.calls[-1]['prompt']
    assert '绝不无新证据改口迎合' in prompt
    assert '第一手权威' in prompt
    assert '不把痛苦美化成' in prompt
    assert 'user_own_words' in prompt
    assert '想被接住' in prompt
    # 当句明确指令优先级最高
    assert '第一优先：用户**当句明确指令**' in prompt
    assert '第二优先：interaction_rules' in prompt

    agenda, _ = detect_agenda('先别给建议，听我说说就行')
    assert agenda == 'vent'
    agenda, _ = detect_agenda('别绕弯，直接说我哪里想错了')
    assert agenda == 'challenge'
    agenda, _ = detect_agenda('我到底要不要离开这家公司')
    assert agenda == 'decide'


def test_interaction_rules_priority_activation_revocation_and_cross_topic(test_user, client):
    user_id = test_user['id']
    _enable(user_id)
    _login(client, test_user)
    provider = LivingProvider()

    # 跨完全不相关话题，明确 active 规则仍在 prompt 中
    resp = client.post('/api/companion/rules', json={
        'rule': RULE_MARKER + '：我说累时先接住别讲道理', 'condition': '我喊累或说烦时',
    })
    assert resp.status_code == 201
    chat_general(user_id, '今天中午食堂的面条有点咸，随便聊聊。', provider=provider)
    assert RULE_MARKER in provider.calls[-1]['prompt']
    rules_block = provider.calls[-1]['prompt'].split('<interaction_rules>\n', 1)[1].split('\n</interaction_rules>', 1)[0]
    assert RULE_MARKER in rules_block
    assert build_interaction_rules_text(user_id).find(RULE_MARKER) >= 0

    # inferred 规则只进 proposed，不进 prompt，确认后才生效
    inferred = add_companion_rule(user_id, rule='推断规则：别总催我睡觉', source_type='inferred', status='proposed')
    assert inferred['status'] == 'proposed'
    assert '推断规则：别总催我睡觉' not in build_interaction_rules_text(user_id)
    confirm = client.patch(f"/api/companion/rules/{inferred['id']}", json={'status': 'active'})
    assert confirm.status_code == 200
    assert '推断规则：别总催我睡觉' in build_interaction_rules_text(user_id)

    # 撤销后立即退出 prompt
    rule_id = resp.get_json()['rule']['id']
    revoke = client.patch(f'/api/companion/rules/{rule_id}', json={'status': 'superseded'})
    assert revoke.status_code == 200
    assert RULE_MARKER not in build_interaction_rules_text(user_id)

    # 跨用户隔离
    other = create_user('rule_thief', generate_password_hash('OtherPassword123!'))
    assert other
    client.post('/logout')
    _login(client, {'username': 'rule_thief', 'password': 'OtherPassword123!'})
    assert client.patch(f'/api/companion/rules/{inferred["id"]}', json={'status': 'superseded'}).status_code == 404


def test_exception_is_not_counter_and_chapter_uses_exceptions_as_support(test_user):
    user_id = test_user['id']
    pids = [_post(user_id, f'独特结果{i}', f'<p>这次没有被烦躁推着走，而是先停下来写清楚条件，编号{i}。</p>') for i in range(8)]
    days = [
        '2026-09-01', '2026-09-20', '2026-10-10', '2026-11-01',
        '2026-11-05', '2026-11-12', '2026-11-20', '2026-11-28',
    ]
    with get_db_context() as conn:
        for pid, day in zip(pids, days):
            conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (day + ' 12:00:00', pid))

    loop_hid = save_companion_hypothesis(user_id, {
        'statement': '压力大时容易先烦躁推开事情', 'basis_kind': 'inferred',
        'hypothesis_kind': 'loop', 'horizon': 'stage',
    })
    for pid, day in zip(pids[:3], days[:3]):
        link_companion_hypothesis_evidence(user_id, loop_hid, pid, '支持', 'support', weight=1.0, observed_at=day)
    loop_supported = recalculate_companion_hypothesis(user_id, loop_hid)
    assert loop_supported['status'] == 'supported'

    # 5 个独立日期的独特结果（另一条路）绝不算反例，不把回路打成 contested
    for pid, day in zip(pids[3:], days[3:]):
        link_companion_hypothesis_evidence(
            user_id, loop_hid, pid, f'这次没有被烦躁推着走，而是先停下来写清楚条件，编号{pid}。',
            'exception', weight=1.5, observed_at=day)
    after_exceptions = recalculate_companion_hypothesis(user_id, loop_hid)
    assert after_exceptions['status'] == 'supported'
    assert after_exceptions['counter_count'] == 0
    assert after_exceptions['exception_count'] == 5

    # 对 chapter（正在展开的章节）而言，独特结果本身就是新章节正在发生的支持证据
    chapter_hid = save_companion_hypothesis(user_id, {
        'statement': '正在从“烦躁就躲开”走向“先停下来看清条件再动”', 'basis_kind': 'inferred',
        'hypothesis_kind': 'chapter', 'horizon': 'stage',
    })
    for pid, day in zip(pids[3:6], ['2026-11-01', '2026-11-15', '2026-11-29']):
        link_companion_hypothesis_evidence(user_id, chapter_hid, pid, '另一条路的原文', 'exception', observed_at=day)
    chapter = recalculate_companion_hypothesis(user_id, chapter_hid)
    assert chapter['status'] == 'supported'
    assert chapter['independent_days'] == 3

    # 对话上下文中独特结果单独列出，并在相关原文里可追溯
    context = build_deep_chat_sections(user_id, '压力下烦躁回路怎么办', 'understand', get_companion_settings(user_id), LivingProvider())
    assert '独特结果/另一条路的证据' in context['text']


def test_incremental_delta_preserves_unmentioned_merges_safely_and_no_24_cap_bug(test_user):
    user_id = test_user['id']
    _enable(user_id)
    # 造 30 篇观察并已链接到同一个假设，证明不会被 24 条展示上限误判成未链接
    old_obs_ids = []
    for i in range(30):
        pid = _post(user_id, f'旧观察{i}', f'<p>第{i}次在被人催时我说需要自主安排节奏。</p>')
        with get_db_context() as conn:
            conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (f'2026-08-{i+1:02d} 12:00:00' if i < 28 else f'2026-09-0{i-28} 12:00:00', pid))
        provider0 = LivingProvider()
        from backend.services.companion.understanding import process_observation_post
        process_observation_post(user_id, pid, provider=provider0, schedule=False)
        from backend.models import list_companion_observations
        obs = list_companion_observations(user_id, post_ids=[pid], limit=5)
        if obs:
            old_obs_ids.append(obs[0]['id'])

    linked_hid = save_companion_hypothesis(user_id, {
        'statement': '已有老假设：被催时更需要自主节奏', 'basis_kind': 'inferred',
    })
    for i, obs_id in enumerate(old_obs_ids):
        with get_db_context() as conn:
            obs = conn.execute('SELECT * FROM companion_observations WHERE id = ?', (obs_id,)).fetchone()
        link_companion_hypothesis_evidence(
            user_id, linked_hid, obs['post_id'], obs['quote'], 'support',
            weight=obs['weight'], observed_at=obs['observed_at'], observation_id=obs_id)
    recalculate_companion_hypothesis(user_id, linked_hid)

    merge_source = save_companion_hypothesis(user_id, {
        'statement': '另一条重复老假设', 'basis_kind': 'inferred',
    })
    from backend.services.companion.conversation import list_companion_posts
    post_one = list_companion_posts(user_id, limit=1)[0]['id']
    link_companion_hypothesis_evidence(user_id, merge_source, post_one, '合并证据原文', 'support', observed_at='2026-09-02')
    recalculate_companion_hypothesis(user_id, merge_source)
    confirmed_hid = save_companion_hypothesis(user_id, {
        'statement': '用户亲自确认过的底线', 'basis_kind': 'explicit',
    })
    set_companion_hypothesis_status(user_id, confirmed_hid, 'confirmed')

    # 新增 2 篇新观察触发一次 delta
    p_new1 = _post(user_id, '新观察甲', '<p>我重视自己决定节奏，哪怕别人催我也不喜欢被推。</p>')
    p_new2 = _post(user_id, '新观察乙', '<p>我重视晚上留给自己的时间，别人临时加会我会抗拒。</p>')
    provider = LivingProvider()
    from backend.services.companion.understanding import process_observation_post
    process_observation_post(user_id, p_new1, provider=provider, schedule=False)
    process_observation_post(user_id, p_new2, provider=provider, schedule=False)

    seen_obs_prompt = {}

    def proposal_handler(prompt):
        block = prompt.split('<observations>\n', 1)[1].split('\n</observations>', 1)[0]
        seen_obs_prompt['block'] = block
        prompt_obs_ids = [int(v) for v in re.findall(r'^ID (\d+)', block, re.M)]
        return {
            'updates': [
                # 尝试退休 confirmed 假设 -> Python 应拒绝
                {'operation': 'retire', 'existing_id': confirmed_hid, 'statement': '用户亲自确认过的底线'},
                # 尝试跨用户/不存在的 merge source -> Python 应忽略
                {'operation': 'merge', 'existing_id': 999999, 'target_id': linked_hid, 'statement': '恶意合并'},
                # 合法 merge：merge_source 并入 linked_hid
                {'operation': 'merge', 'existing_id': merge_source, 'target_id': linked_hid, 'statement': '已有老假设：被催时更需要自主节奏'},
                # 全新 chapter 提案带长期问题
                {'operation': 'add', 'existing_id': None, 'hypothesis_kind': 'chapter', 'basis_kind': 'explicit',
                 'statement': '正在学习把边界说清楚', 'scope_condition': '别人临时提要求时',
                 'observation_ids': prompt_obs_ids[:2], 'inquiry_question': '我怎样才能既不委屈自己又不伤关系？'},
            ],
            'proposed_rules': [
                {'rule': '候选规则：我加班时别催我赶紧休息', 'condition': '我主动说加班时', 'evidence_text': '用户两次纠正'},
            ],
        }

    provider.proposal_handler = proposal_handler
    provider.review_handler = lambda _p: {'reviews': []}
    consolidate_hypotheses(user_id, provider=provider)

    # 已链接的 30 条观察没有一条被当成“未链接新观察”送进 prompt（修复 24 条截断 bug）
    block = seen_obs_prompt['block']
    for oid in old_obs_ids:
        assert not re.search(rf'^ID {oid}｜', block, re.M), f'已链接观察 {oid} 被重复当成新观察'

    hyps = {item['id']: item for item in list_companion_hypotheses(user_id, statuses=None, limit=100)}
    assert hyps[linked_hid]['statement'] == '已有老假设：被催时更需要自主节奏'
    assert hyps[merge_source]['status'] == 'outdated'
    assert hyps[confirmed_hid]['status'] == 'confirmed'  # AI retire 被拒绝
    # 确认后的 merge source 证据也并入了 target（直接查全量关联表，避开展示上限 24 条截断）
    with get_db_context() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM companion_hypothesis_evidence WHERE hypothesis_id = ? AND quote = '合并证据原文'",
            (linked_hid,),
        ).fetchone()[0] == 1
        assert conn.execute(
            'SELECT COUNT(*) FROM companion_hypothesis_evidence WHERE hypothesis_id = ?', (merge_source,),
        ).fetchone()[0] == 0

    rules = list_companion_rules(user_id, status=['proposed'])
    assert any(r['rule'] == '候选规则：我加班时别催我赶紧休息' for r in rules)
    assert '候选规则：我加班时别催我赶紧休息' not in build_interaction_rules_text(user_id)

    threads = list_companion_threads(user_id, status='active')
    assert any(t['question'] == '我怎样才能既不委屈自己又不伤关系？' for t in threads)


def test_misread_notes_self_check_not_user_defect_and_archive(test_user, client):
    user_id = test_user['id']
    _enable(user_id)
    _login(client, test_user)
    provider = LivingProvider()

    # 先聊一句，让上一轮 assistant 回复存在
    chat_general(user_id, '我今天又在改这篇文章的细节。', provider=provider)
    provider.calls[-1]['prompt']  # warm
    # 强制上一轮 assistant 回复为特定误读说法
    conv = get_general_conversation(user_id)
    add_companion_message(conv['id'], 'assistant', '你反复打磨细节其实就是害怕交付，有完美主义拖延倾向。')
    chat_general(user_id, '你理解错了，我不是害怕交付，我是享受把东西做扎实，而且每次都按时交了。', provider=provider)

    misreads = list_companion_misreads(user_id, active_only=True)
    assert misreads
    text = build_misread_self_check_text(user_id, '我今天又在改这篇文章的细节，发紧吗')
    assert '误读成' in text

    # 下一轮对话 prompt 中，误读只出现在 ai_misread_self_check，不进入 user_assertions
    chat_general(user_id, '我又在打磨这段话，帮我看看思路', provider=provider)
    prompt = provider.calls[-1]['prompt']
    self_check_block = prompt.split('<ai_misread_self_check>\n', 1)[1].split('\n</ai_misread_self_check>', 1)[0]
    assertions_block = prompt.split('<user_assertions>\n', 1)[1].split('\n</user_assertions>', 1)[0]
    assert '不是用户的缺点' in prompt
    # AI 的误读框架（“完美主义拖延倾向”）只出现在误读自检里，绝不被当成用户事实写进 user_assertions；
    # 用户纠正的原话则同时出现在正式断言和误读自检里。
    assert '完美主义拖延倾向' in self_check_block
    assert '完美主义拖延倾向' not in assertions_block
    assert '享受把东西做扎实' in self_check_block

    # 后台可停用；停用后不再进入自检
    mid = misreads[0]['id']
    resp = client.patch(f'/api/companion/misreads/{mid}', json={'status': 'archived'})
    assert resp.status_code == 200
    assert all(item['id'] != mid for item in list_companion_misreads(user_id, active_only=True))


def test_bubble_correction_creates_misread_and_optional_rule(client, test_user):
    user_id = test_user['id']
    _enable(user_id)
    _login(client, test_user)
    resp = client.post('/api/companion/assertions', json={
        'content': '我晚归是在写东西不是去玩了',
        'kind': 'correction', 'suppressed_content': '你最近总逃避社交',
        'also_rule': True, 'condition': '提到我晚归时',
    })
    assert resp.status_code == 201
    body = resp.get_json()
    assert body['misread'] and body['rule']
    assert body['rule']['status'] == 'active'
    assert '晚归是在写东西' in build_interaction_rules_text(user_id)


def test_living_write_routes_require_csrf(csrf_client, test_user):
    _enable(test_user['id'])
    csrf_client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})
    assert csrf_client.post('/api/companion/rules', json={'rule': 'x'}).status_code == 400
    assert csrf_client.post('/api/companion/threads', json={'question': 'x'}).status_code == 400
    assert csrf_client.post('/api/companion/proactive/feedback', json={'topic_key': 'x', 'action': 'less'}).status_code == 400


def test_inquiry_threads_limit_ownership_and_coexistence(test_user):
    user_id = test_user['id']
    _enable(user_id)
    h1 = save_companion_hypothesis(user_id, {'statement': '可能更想要稳定', 'basis_kind': 'inferred'})
    h2 = save_companion_hypothesis(user_id, {'statement': '也可能更想要自主', 'basis_kind': 'inferred'})
    other_uid = create_user('thread_other', generate_password_hash('OtherPassword123!'))
    other_h = save_companion_hypothesis(other_uid, {'statement': '别人的假设', 'basis_kind': 'inferred'})

    for i in range(3):
        t = create_companion_thread(user_id, f'长期问题 {i}？', hypothesis_ids=[h1, other_h])
        assert other_h not in t['hypothesis_ids']
    with pytest.raises(ValueError):
        create_companion_thread(user_id, '第 4 个活跃问题')

    threads = list_companion_threads(user_id, status='active')
    from backend.models import update_companion_thread
    update_companion_thread(user_id, threads[0]['id'], {'status': 'paused'})
    fourth = create_companion_thread(user_id, '第 4 个长期问题（前面放了一个）', hypothesis_ids=[h1, h2])
    assert fourth['status'] == 'active'

    # 并存不同假设不被强行合并
    update_companion_thread(user_id, fourth['id'], {'hypothesis_ids': [h1, h2]})
    context = __import__('backend.services.companion.living', fromlist=['build_open_inquiries_text']).build_open_inquiries_text(
        user_id, get_companion_settings(user_id))
    assert '允许并存' in context
    assert '我怎样才能' not in context


def test_proactive_hard_gates_silence_cooldown_and_less_feedback(test_user):
    user_id = test_user['id']
    _enable(user_id)
    provider = LivingProvider()
    base_local = local_now().replace(hour=10, minute=0, second=0, microsecond=0)

    # 无候选 -> 沉默且 0 次 AI 调用
    out = run_proactive_check(user_id, provider=provider, local_dt=base_local)
    assert not out['sent'] and out['reason'] == 'no_due_topic'
    assert provider.calls == []

    # 造一张已到期决策卡（直接写库避免决策卡 AI 调用污染计数）
    from backend.models import create_companion_decision, update_companion_decision
    d = create_companion_decision(user_id, {
        'title': '内部调岗', 'situation': '考虑内部调岗', 'options': ['留', '调'], 'analysis': {},
        'expected_outcome': '更自主', 'review_at': (base_local.date() - timedelta(days=2)).strftime('%Y-%m-%d'),
    })
    update_companion_decision(user_id, d['id'], {'status': 'decided', 'final_choice': '内部调岗'})

    # 安静时段（23 点 / 早 7 点）保持沉默
    for hour in (23, 7):
        out = run_proactive_check(user_id, provider=provider, local_dt=base_local.replace(hour=hour))
        assert not out['sent'] and out['reason'] == 'quiet_hours'
    assert provider.calls == []

    # 全局 3 天冷却门槛
    recent_utc = (local_to_utc(base_local) - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
    with get_db_context() as conn:
        conn.execute('UPDATE companion_settings SET last_proactive_at = ? WHERE user_id = ?', (recent_utc, user_id))
    out = run_proactive_check(user_id, provider=provider, local_dt=base_local)
    assert not out['sent'] and out['reason'] == 'global_cooldown'
    with get_db_context() as conn:
        conn.execute('UPDATE companion_settings SET last_proactive_at = ? WHERE user_id = ?', ('', user_id))

    # 用户最近 30 分钟刚发过言 -> 不插嘴
    conv = __import__('backend.models', fromlist=['get_or_create_general_conversation']).get_or_create_general_conversation(user_id)
    msg = add_companion_message(conv['id'], 'user', '刚说了一句')
    ten_min_ago_utc = (local_to_utc(base_local) - timedelta(minutes=10)).strftime('%Y-%m-%d %H:%M:%S')
    with get_db_context() as conn:
        conn.execute('UPDATE companion_messages SET created_at = ? WHERE id = ?', (ten_min_ago_utc, msg['id']))
    ok, reason = pre_check_proactive_gate(user_id, local_dt=base_local)
    assert not ok and reason == 'user_recently_active'
    # 把这条用户消息挪到 2 小时前，消除打扰门槛
    two_hours_ago_utc = (local_to_utc(base_local) - timedelta(hours=2)).strftime('%Y-%m-%d %H:%M:%S')
    with get_db_context() as conn:
        conn.execute('UPDATE companion_messages SET created_at = ? WHERE id = ?', (two_hours_ago_utc, msg['id']))

    # 正常到期回看触发：写入主线对话、真实时间 meta、来源与频控
    sent = run_proactive_check(user_id, provider=provider, local_dt=base_local)
    assert sent['sent'] and sent['trigger_kind'] == 'due_review'
    assert sent['message']['kind'] == 'proactive'
    assert sent['message']['meta']['generated_at'] == base_local.strftime('%Y-%m-%d %H:%M:%S')
    assert sent['message']['meta']['topic_key'] == f"decision_review:{d['id']}"

    # 立刻再触发：话题冷却/全局冷却拦截，不再调用 AI
    call_count = len(provider.calls)
    again = run_proactive_check(user_id, provider=provider, local_dt=base_local + timedelta(hours=1))
    assert not again['sent'] and again['reason'] == 'global_cooldown'
    assert len(provider.calls) == call_count

    # “少提这个”：写入冷却与相处规则，跨用户不能操作别人的消息
    feedback, rule = submit_proactive_feedback(user_id, message_id=sent['message']['id'], action='less')
    assert feedback['muted_until'] > base_local.strftime('%Y-%m-%d')
    assert rule and rule['status'] == 'active'
    assert '不要主动展开或追问' in build_interaction_rules_text(user_id)

    # 把全局冷却清掉测试“同话题冷却”独立生效（另有未屏蔽话题也会被 14 天话题冷却挡住）
    with get_db_context() as conn:
        conn.execute('UPDATE companion_settings SET last_proactive_at = ? WHERE user_id = ?', ('', user_id))
    other_d = create_companion_decision(user_id, {
        'title': '另一个决定', 'situation': '另一个处境', 'options': ['A', 'B'], 'analysis': {},
        'review_at': (base_local.date() - timedelta(days=1)).strftime('%Y-%m-%d'),
    })
    update_companion_decision(user_id, other_d['id'], {'status': 'decided', 'final_choice': 'A'})
    # 原话题 muted_until 是 60 天后，所以只会挑新决策；若只有旧决策则完全沉默
    with get_db_context() as conn:
        conn.execute('DELETE FROM companion_decisions WHERE id = ?', (other_d['id'],))
    out = run_proactive_check(user_id, provider=provider, local_dt=base_local + timedelta(days=4))
    assert not out['sent']

    # 跨用户越权操作 message_id 被拒绝
    other_uid = create_user('nudge_thief', generate_password_hash('OtherPassword123!'))
    with pytest.raises(ValueError):
        submit_proactive_feedback(other_uid, message_id=sent['message']['id'], action='less')


def test_proactive_ai_silence_and_follow_up_and_settings_switch(test_user):
    user_id = test_user['id']
    settings = _enable(user_id, proactive_enabled=False)
    assert settings['proactive_enabled'] is False
    provider = LivingProvider()
    base_local = local_now().replace(hour=10, minute=0, second=0, microsecond=0)
    out = run_proactive_check(user_id, provider=provider, local_dt=base_local)
    assert not out['sent'] and out['reason'] == 'proactive_disabled'
    _enable(user_id, proactive_enabled=True)

    thread = create_companion_thread(
        user_id, '我到底要不要换一种更自主的工作方式？',
        next_follow_up_at=(base_local.date() - timedelta(days=1)).strftime('%Y-%m-%d'))
    provider.proactive_decider = lambda _p: {'should_send': False, 'message': ''}
    first = run_proactive_check(user_id, provider=provider, local_dt=base_local)
    assert not first['sent'] and first['reason'] == 'ai_silent'
    calls_after_first = len(provider.calls)
    # AI 选择沉默后该话题 snooze 3 天，不会每次打开首页都反复问 AI
    second = run_proactive_check(user_id, provider=provider, local_dt=base_local + timedelta(hours=2))
    assert not second['sent']
    assert len(provider.calls) == calls_after_first

    # 把 snooze 清掉并允许模型开口 -> follow_up 发送后清空 next_follow_up_at
    with get_db_context() as conn:
        conn.execute('UPDATE companion_nudge_topics SET muted_until = ? WHERE user_id = ?', ('', user_id))
    provider.proactive_decider = lambda _p: {
        'should_send': True, 'message': '上次你说想接着聊“换工作方式”这件事，今天想从哪里接着说起？'}
    sent = run_proactive_check(user_id, provider=provider, local_dt=base_local + timedelta(days=4))
    assert sent['sent'] and sent['trigger_kind'] == 'follow_up'
    threads = {t['id']: t for t in list_companion_threads(user_id, status='active')}
    assert threads[thread['id']]['next_follow_up_at'] == ''


def test_decision_milestones_in_main_conversation_and_review_calibration(test_user):
    user_id = test_user['id']
    _enable(user_id)
    provider = LivingProvider()
    decision = create_decision_card(user_id, {
        'title': '要不要内部转岗', 'situation': '现在工作稳定，但成长感变少，想内部转岗做更偏产品的事。',
        'options': ['留下', '内部转岗'], 'risks': '怕新团队不适应', 'expected_outcome': '更有投入感',
        'prediction_confidence': 65, 'falsifier_signal': '转岗三个月内每周自主设计时间少于5小时',
    }, provider=provider)
    # 回看 prompt 不出现画像，出现事前预测与证伪信号
    add_companion_user_assertion(user_id, content='一条普通断言', source='manual')
    updated = update_decision_card(user_id, decision['id'], {
        'final_choice': '内部转岗', 'choice_reason': '趁现在成本可控试试',
        'expected_outcome': '三个月内每周自主设计时间超过10小时',
        'prediction_confidence': 65, 'review_at': '2020-01-01',
    })
    assert updated['status'] == 'decided'

    # 相同内容重复 PATCH 不会重复写里程碑
    update_decision_card(user_id, decision['id'], {
        'final_choice': '内部转岗', 'choice_reason': '趁现在成本可控试试', 'review_at': '2020-01-01',
    })
    conv = get_general_conversation(user_id)
    msgs = list_companion_messages(conv['id'], limit=50)
    decision_milestones = [m for m in msgs if m['kind'] == 'milestone' and m['meta'].get('milestone_type') == 'decision']
    assert len(decision_milestones) == 1

    provider.calls.clear()
    reviewed = review_decision_card(user_id, decision['id'], '转到新团队两个月后，每周确实有两天可以自己定方案。', provider=provider)
    assert reviewed['status'] == 'reviewed'
    review_prompts = [c['prompt'] for c in provider.calls if '决策结果回看' in c['prompt']]
    assert len(review_prompts) == 1
    assert '证伪信号' in review_prompts[0] and '内部调岗且收入不变' not in review_prompts[0]
    assert '<self_portrait>' not in review_prompts[0]

    msgs = list_companion_messages(conv['id'], limit=50)
    review_milestones = [m for m in msgs if m['kind'] == 'milestone' and m['meta'].get('milestone_type') == 'review']
    assert len(review_milestones) == 1

    # 里程碑写进对话但不污染后续 user 纠正上下文，普通聊天照常
    post_companion_milestone(user_id, 'experiment', '一个小实验', '这周试一次把初稿直接发出去。', marker='exp:test')
    assert len(list_companion_messages(conv['id'], limit=50)) == 3
    assert get_companion_decision(user_id, decision['id'])['outcome_insight']


def test_cross_concept_retrieval_finds_structurally_similar_records(test_user):
    user_id = test_user['id']
    settings = _enable(user_id)
    # 一篇完全不提“调岗/领导”的老文章，讲的是“别人替我决定节奏”和“怕别人怎么看”
    p_autonomy = _post(user_id, '周末的安排', '<p>上次亲戚非要替我决定周末怎么过，我心里特别抵触，哪怕他说的方案确实省事，我也只想按自己的节奏来。</p>')
    p_eval = _post(user_id, '一次比较', '<p>看到同龄人升职我第一反应是失落，怕亲戚聚会时被问起收入，怕别人觉得我不上进。</p>')
    with get_db_context() as conn:
        conn.execute("UPDATE posts SET created_at = '2025-05-10 12:00:00' WHERE id = ?", (p_autonomy,))
        conn.execute("UPDATE posts SET created_at = '2025-08-10 12:00:00' WHERE id = ?", (p_eval,))

    message = '领导想让我调去一个新部门，我在犹豫要不要听安排'
    extra = expand_cross_concept_queries(message)
    assert extra  # 提取到了自主、评价或安全维度的跨领域检索短语
    candidates = retrieve_evidence_candidates(user_id, [message] + extra, [], settings, limit=8)
    ids = {c['id'] for c in candidates}
    assert p_autonomy in ids or p_eval in ids

    # 关闭该分类后跨概念检索同样遵守来源范围
    cat_id = create_category('完全私人排除区')
    set_companion_post_excluded(user_id, p_autonomy, True)
    excluded_cands = retrieve_evidence_candidates(user_id, [message] + extra, [], settings, limit=8)
    assert p_autonomy not in {c['id'] for c in excluded_cands}
    assert cat_id


def test_milestones_proactive_and_threads_routes_permissions(client, test_user):
    user_id = test_user['id']
    _enable(user_id)
    _login(client, test_user)

    assert client.get('/api/companion/living-context').status_code == 200
    r = client.post('/api/companion/threads', json={'question': '我真正怕的是没钱还是怕被人看不起？'})
    assert r.status_code == 201
    tid = r.get_json()['thread']['id']
    assert client.patch(f'/api/companion/threads/{tid}', json={'status': 'paused'}).status_code == 200

    # 页面元素检查：全屏有盲评与两个轻视角；后台有规则与误读区；首页保持纯聊天无盲评按钮
    studio_html = client.get('/companion').get_data(as_text=True)
    assert 'data-chat-blind' in studio_html
    assert 'companion-living-rail' in studio_html
    assert '我们最近在弄明白的' in studio_html
    assert '此刻我眼中的你' in studio_html

    admin_html = client.get('/admin/companion').get_data(as_text=True)
    assert 'id="companion-rules-section"' in admin_html
    assert 'id="companion-misreads-section"' in admin_html
    assert 'name="proactive_enabled"' in admin_html

    home_html = client.get('/').get_data(as_text=True)
    assert 'companion-home-widget' in home_html
    assert 'data-chat-blind' not in home_html
    assert 'companion-living-rail' not in home_html

    other = create_user('living_thief', generate_password_hash('OtherPassword123!'))
    assert other
    client.post('/logout')
    _login(client, {'username': 'living_thief', 'password': 'OtherPassword123!'})
    assert client.patch(f'/api/companion/threads/{tid}', json={'status': 'active'}).status_code == 404


def test_022_migration_additive_idempotent_and_preserves_021_data(tmp_path, monkeypatch):
    import backend.config as config
    from backend.migrations.migrate_companion_living_map import migrate

    db_path = tmp_path / 'from021.db'
    conn = sqlite3.connect(db_path)
    conn.executescript('''
        PRAGMA foreign_keys = ON;
        CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT);
        CREATE TABLE posts (id INTEGER PRIMARY KEY, title TEXT, author_id INTEGER);
        CREATE TABLE companion_settings (user_id INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0);
        CREATE TABLE companion_conversations (id INTEGER PRIMARY KEY, user_id INTEGER, title TEXT);
        CREATE TABLE companion_messages (
            id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES companion_conversations(id) ON DELETE CASCADE
        );
        CREATE TABLE companion_hypotheses (
            id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, statement TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'candidate'
        );
        CREATE TABLE companion_decisions (id INTEGER PRIMARY KEY, user_id INTEGER, title TEXT, situation TEXT);
        INSERT INTO users VALUES (1, 'u021');
        INSERT INTO companion_settings (user_id, enabled) VALUES (1, 1);
        INSERT INTO companion_conversations (id, user_id, title) VALUES (5, 1, '旧对话');
        INSERT INTO companion_messages (id, conversation_id, role, content) VALUES (99, 5, 'assistant', '旧消息内容');
        INSERT INTO companion_hypotheses (id, user_id, statement, status) VALUES (7, 1, '旧假设保留', 'supported');
        INSERT INTO companion_decisions (id, user_id, title, situation) VALUES (3, 1, '旧决策', '旧情境');
    ''')
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')

    migrate()
    migrate()

    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute('SELECT statement FROM companion_hypotheses WHERE id = 7').fetchone()[0] == '旧假设保留'
        assert conn.execute('SELECT title FROM companion_decisions WHERE id = 3').fetchone()[0] == '旧决策'
        assert conn.execute('SELECT content FROM companion_messages WHERE id = 99').fetchone()[0] == '旧消息内容'
        assert conn.execute('SELECT enabled FROM companion_settings WHERE user_id = 1').fetchone()[0] == 1
        assert conn.execute('SELECT proactive_enabled FROM companion_settings WHERE user_id = 1').fetchone()[0] == 1
        assert conn.execute('SELECT kind FROM companion_messages WHERE id = 99').fetchone()[0] == 'message'
        assert conn.execute('SELECT exception_count FROM companion_hypotheses WHERE id = 7').fetchone()[0] == 0
        for table in ('companion_interaction_rules', 'companion_misreads', 'companion_inquiry_threads', 'companion_nudge_topics'):
            conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()
        assert conn.execute('PRAGMA foreign_key_check').fetchall() == []
    finally:
        conn.close()


def test_companion_proactive_cli_runs(app_with_aliases, test_user, monkeypatch):
    from backend.models import update_user_ai_config
    _enable(test_user['id'], proactive_enabled=True)
    update_user_ai_config(test_user['id'], {'ai_api_key': 'sk-test', 'ai_tag_generation_enabled': True})

    def no_real_provider(_uid):
        raise AssertionError('无候选主题时 CLI 不应调用模型')

    monkeypatch.setattr('backend.services.companion.llm.create_companion_provider', no_real_provider)
    runner = app_with_aliases.test_cli_runner()
    result = runner.invoke(args=['companion-proactive'])
    assert result.exit_code == 0
    assert '保持沉默' in result.output


def test_route_rate_limits_registered():
    from backend.bootstrap.security import ROUTE_LIMITS
    for name in (
        'companion.api_companion_rule_create', 'companion.api_companion_rule_update',
        'companion.api_companion_thread_create', 'companion.api_companion_thread_update',
        'companion.api_companion_proactive_feedback', 'companion.api_companion_misread_update',
    ):
        assert name in ROUTE_LIMITS
