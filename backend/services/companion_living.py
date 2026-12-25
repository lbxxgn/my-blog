"""伴侣“活着的理解地图”服务层：议程与语言、盲评隔离上下文、误读自检、里程碑与低频主动回看。"""

from datetime import datetime, timedelta
import json
import logging
import re

from backend.models import (
    get_db_context,
    get_companion_settings,
    build_companion_scope,
    get_general_conversation,
    get_or_create_general_conversation,
    add_companion_message,
    list_companion_messages,
    list_companion_user_assertions,
    list_companion_observations,
    list_companion_assertions_for_ai,
    list_companion_decisions,
    list_companion_hypotheses,
    list_companion_threads,
    create_companion_thread,
    list_companion_rules,
    add_companion_rule,
    set_companion_rule_status,
    update_companion_rule_text,
    record_companion_rule_feedback,
    list_active_rules_for_prompt,
    upsert_companion_misread,
    list_companion_misreads,
    set_companion_misread_status,
    get_companion_nudge_settings,
    get_companion_nudge_topic,
    set_companion_nudge_topic_feedback,
    record_companion_nudge_sent,
    snooze_companion_nudge_topic,
)
from backend.services.companion_understanding import (
    retrieve_evidence_candidates,
    _terms,
    _norm,
    _lexical_score,
    _similar_text,
    _record_deep_usage,
    STOP_BIGRAMS,
)
from backend.ai_services.companion_understanding import (
    compose_proactive_note,
    merge_usage,
)
from backend.utils.timezone import local_now, local_to_utc

logger = logging.getLogger(__name__)

MAX_ACTIVE_THREADS = 3


TENSION_DIMENSIONS = [
    ('autonomy',
     re.compile(r'自主|自由|安排|掌控|被迫|领导|管着|被催|听话|服从|规矩|干预|说了算'),
     ['想自己决定做事节奏', '被别人安排或催着走时的反应']),
    ('evaluation',
     re.compile(r'眼光|评价|认可|证明|丢人|丢脸|比较|落后|羡慕|优秀|期待我|怎么看我|面子|学历'),
     ['怕别人怎么看、在意评价', '想证明自己、不甘落后']),
    ('security',
     re.compile(r'稳定|收入|钱|风险|退路|保障|存款|安全感|失业|房贷|编制'),
     ['担心失去保障或没有退路', '稳定与安全感对自己意味着什么']),
    ('energy',
     re.compile(r'累|疲惫|耗竭|睡眠|失眠|休息|精力|撑不住|没力气|透支|熬夜'),
     ['精力耗尽时的反应与恢复', '身体紧绷、疲劳发出的信号']),
    ('uncertainty',
     re.compile(r'模糊|不确定|未知|怕错|万一|犹豫|没底|飘忽|说不清|悬着'),
     ['面对不确定时怕选错', '目标模糊时如何开始行动']),
    ('closeness',
     re.compile(r'关系|朋友|伴侣|父母|我妈|我爸|对象|亲密|吵架|冷战|拒绝|边界|愧疚|不好意思'),
     ['在关系里委屈自己或不敢拒绝', '别人的情绪和期待带来的压力']),
    ('meaning',
     re.compile(r'意义|热爱|糊弄|敷衍|投入|作品|价值感|没意思|空虚|真心喜欢|想做'),
     ['不想糊弄、想把事情做扎实', '真正投入和眼里有光的事情']),
    ('delivery',
     re.compile(r'完美|打磨|交付|拖延|开始不了|截止|发布|改来改去|抠细节|不敢发'),
     ['反复打磨、迟迟不想交出去', '先完成一版就行动的时刻']),
]

AGENDA_LABELS = {
    'vent': '想被接住（情绪倾诉，先听与接住感受，不立刻建议）',
    'understand': '想理清（理解处境、感受与原因，不急着给方案）',
    'challenge': '想被挑战（明确要不同意见，直接指出薄弱假设）',
    'decide': '要做选择（看清取舍与未知，给最小验证方向）',
    'change': '想改变（想试一个具体可逆的新走法）',
    'solve': '想解决（要实际答案、方法或完成具体任务，先直接给可用结果）',
    'open': '议程未明（按当句语气自然回应，优先接住再判断要不要推进）',
}

EXPLICIT_VENT_RE = re.compile(
    r'别.{0,8}(?:给)?建议|先别.{0,6}(?:分析|建议|讲道理|劝|给方案)|别安慰|不用安慰|只想.{0,8}说说|'
    r'陪我吐槽|听我说就行|不用帮我分析|先听我说')
EXPLICIT_CHALLENGE_RE = re.compile(
    r'骂醒我|直接说(?:问题|实话|重点)|别绕弯|泼点冷水|泼冷水|挑战我|别哄我|说真话')
VENT_EMOTION_RE = re.compile(
    r'烦死|崩溃|好难受|难受死了|委屈|心累|不想干了|撑不住|想哭|好绝望|提不起劲|一肚子火|窝火|烦躁得不行')
DECIDE_RE = re.compile(r'要不要|该不该|选哪个|选哪条|去不去|辞不辞|还是.{1,12}[？?]?$')
CLARIFY_RE = re.compile(r'为什么|到底|搞不懂|分不清|是不是我|怎么回事')
CHANGE_RE = re.compile(r'想改|想试试|怎么调整|怎么走出来|不想再这样|想做点改变')
SOLVE_RE = re.compile(
    r'怎么(?:用|写|装|安装|部署|配置|排查|解决|处理|做|查看|查|看)|如何|'
    r'帮我(?:写|改|排查|解决|翻译|总结|分析|整理|制定|推荐|看)|'
    r'请(?:写|改|翻译|总结|解释|推荐)|求(?:步骤|教程|方案)|报错|步骤|教程')

VIVID_WORDS = (
    '发紧', '发沉', '心口', '堵得慌', '憋屈', '憋着', '松下来', '松一口气', '糊弄', '踏实',
    '悬着', '耗着', '顶着', '扛住', '喘口气', '底气', '拧巴', '打结', '空落落', '托底',
    '兜底', '有劲', '没劲', '烦透', '不甘心', '不服气', '放不下', '舍不得', '不想敷衍',
)


def expand_cross_concept_queries(message, prior_context=''):
    """把表面话题映射到底层权衡维度，补充跨领域检索短语，避免只在同一话题词里打转。"""
    text = f'{prior_context or ""}\n{message or ""}'
    extra = []
    for _key, pattern, phrases in TENSION_DIMENSIONS:
        if pattern.search(text):
            for phrase in phrases:
                if phrase not in extra and not all(token in text for token in _terms(phrase) if len(token) >= 2):
                    extra.append(phrase)
    return extra[:5]


def detect_agenda(message):
    text = (message or '').strip()
    if not text:
        return 'open', AGENDA_LABELS['open']
    if EXPLICIT_VENT_RE.search(text):
        return 'vent', f'{AGENDA_LABELS["vent"]}（当句有明确“先别建议/先听我说”指令，最高优先）'
    if EXPLICIT_CHALLENGE_RE.search(text):
        return 'challenge', f'{AGENDA_LABELS["challenge"]}（当句明确要求直接说真话，最高优先）'
    if CHANGE_RE.search(text):
        return 'change', AGENDA_LABELS['change']
    if DECIDE_RE.search(text):
        return 'decide', AGENDA_LABELS['decide']
    if VENT_EMOTION_RE.search(text) and not text.endswith(('?', '？')):
        return 'vent', AGENDA_LABELS['vent']
    if SOLVE_RE.search(text):
        return 'solve', AGENDA_LABELS['solve']
    if CLARIFY_RE.search(text):
        return 'understand', AGENDA_LABELS['understand']
    return 'open', AGENDA_LABELS['open']


def extract_user_own_words(user_id, message, settings, limit=8):
    words = []
    for match in re.findall(r'[「“]([^」”\n]{2,14})[」”]', message or ''):
        cleaned = match.strip()
        if cleaned and cleaned not in words:
            words.append(cleaned)

    pool = []
    for item in list_companion_user_assertions(user_id, active_only=True, limit=30):
        if item.get('content'):
            pool.append(item['content'])
    for item in list_companion_observations(user_id, settings=settings, limit=120)[:60]:
        if item.get('quote'):
            pool.append(item['quote'])
    pool.append(message or '')
    joined = '\n'.join(pool)
    for marker in VIVID_WORDS:
        if marker not in joined:
            continue
        for line in pool:
            idx = line.find(marker)
            if idx < 0:
                continue
            start = max(0, idx - 4)
            end = min(len(line), idx + len(marker) + 4)
            fragment = line[start:end].strip('，。、；：\n ')
            if len(fragment) >= len(marker) and fragment not in words:
                words.append(fragment)
                break
    return words[:limit]


def build_misread_self_check_text(user_id, message, limit=4):
    misreads = list_companion_misreads(user_id, active_only=True, limit=40)
    if not misreads:
        return '（暂无已记录的误读）'

    def score(item):
        overlap = _lexical_score(_terms(message), item['mistaken_frame'] + ' ' + item.get('condition', ''))
        return overlap + min(item.get('occurrences', 1), 5) * 0.05

    ranked = sorted(misreads, key=lambda item: (score(item), item['occurrences'], item['id']), reverse=True)
    lines = []
    for item in ranked[:limit]:
        line = (
            f"- 我过去容易误读成：“{item['mistaken_frame']}”"
            f"｜你纠正的事实是：“{item['user_correction_quote'] or item['corrected_frame']}”"
            f"｜正确的理解：{item['corrected_frame']}（类似误读发生过 {item['occurrences']} 次）"
        )
        if item.get('condition'):
            line += f"｜触发场景：{item['condition']}"
        lines.append(line)
    return '\n'.join(lines)


def build_interaction_rules_text(user_id):
    rules = list_active_rules_for_prompt(user_id, limit=12)
    if not rules:
        return '（暂无用户确认的相处规则；此时当句明确指令优先于下拉交流方式）'
    lines = []
    for item in rules:
        line = f"- 规则：{item['rule']}"
        if item['condition']:
            line += f"（适用情形：{item['condition']}）"
        lines.append(line)
    return '\n'.join(lines)


def _open_threads_with_hypotheses(user_id, settings, limit=3):
    from backend.models import list_companion_hypotheses
    threads = list_companion_threads(user_id, status='active', limit=limit)
    hyps = list_companion_hypotheses(
        user_id, statuses=['candidate', 'supported', 'confirmed', 'contested'], limit=200, settings=settings)
    hyp_map = {item['id']: item for item in hyps}
    for thread in threads:
        thread['hypotheses'] = [
            hyp_map[hid] for hid in thread['hypothesis_ids'] if hid in hyp_map
        ]
    return threads


def build_open_inquiries_text(user_id, settings):
    threads = _open_threads_with_hypotheses(user_id, settings, limit=MAX_ACTIVE_THREADS)
    if not threads:
        return '（暂无正在共同推进的长期问题）'
    lines = []
    for thread in threads:
        line = f"- 长期问题：{thread['question']}"
        if thread.get('next_follow_up_at'):
            line += f"（约定续聊日期：{thread['next_follow_up_at']}）"
        competing = []
        for hyp in thread.get('hypotheses', []):
            tag = '仍在验证的猜想' if hyp['status'] == 'candidate' else f"状态 {hyp['status']}"
            competing.append(f"[{tag}] {hyp['statement']}（适用条件：{hyp.get('scope_condition') or '未限定'}）")
        if competing:
            line += '\n  与此并存的不同可能理解（允许并存，不强行合成一个结论；标注“仍在验证的猜想”的只能当开放可能，不当定论）：' + '；'.join(competing[:3])
        lines.append(line)
    return '\n'.join(lines)


def record_misread_from_correction(user_id, correction_text, mistaken_source='', source_type='correction'):
    correction_text = (correction_text or '').strip()
    mistaken_source = (mistaken_source or '').strip()
    if not correction_text or not mistaken_source:
        return None
    mistaken_frame = mistaken_source[:360]
    if len(mistaken_frame) > 140:
        sentences = [s for s in re.split(r'[。！？\n]', mistaken_source) if s.strip()]
        about_you = [s.strip() for s in sentences if '你' in s][:2]
        if about_you:
            mistaken_frame = '。'.join(about_you)[:360]
        else:
            mistaken_frame = mistaken_source[:280]
    for existing in list_companion_misreads(user_id, active_only=True, limit=80):
        if _similar_text(existing['mistaken_frame'], mistaken_frame) > 0.86:
            mistaken_frame = existing['mistaken_frame']
            break
    return upsert_companion_misread(
        user_id,
        mistaken_frame=mistaken_frame,
        corrected_frame=correction_text[:360],
        user_correction_quote=correction_text[:360],
        source_type=source_type,
    )


def record_bubble_feedback(user_id, content, suppressed_content='', also_rule=False):
    from backend.models import add_companion_user_assertion
    assertion = add_companion_user_assertion(
        user_id, content=content, kind='correction', source='feedback',
        reason_type='user_feedback', suppressed_content=suppressed_content,
    )
    misread = None
    if suppressed_content:
        misread = record_misread_from_correction(
            user_id, content, mistaken_source=suppressed_content, source_type='bubble')
    rule = None
    if also_rule:
        rule = add_companion_rule(
            user_id, rule=content, condition='之后类似交流情境中',
            source_type='explicit', evidence_text=content[:300], priority=5,
        )
    return assertion, misread, rule


def build_blind_context(user_id, message, settings):
    """盲评上下文：只含当前处境原文与权限过滤后的作者原文片段。

    刻意不读取：完整画像、user_assertions、hypotheses、interaction_rules、
    misreads、decision_history（含 AI 回看）、conversation_history（含 AI 历史框架）。
    检索只用当前消息的词做原文召回，不用假设语句去搜证据。
    """
    candidates = retrieve_evidence_candidates(user_id, [message], [], settings, limit=6) if message.strip() else []
    blocks = []
    sources_by_post = {}
    allowed_post_ids = []
    corpus_parts = [message]
    for item in candidates:
        snippet = _norm(item['snippet'])
        if not snippet:
            continue
        blocks.append(
            f"记录 ID {item['id']}｜{item['observed_at']}｜{item.get('title') or '未命名记录'}\n{snippet}"
        )
        allowed_post_ids.append(item['id'])
        sources_by_post[item['id']] = {
            'id': item['id'], 'title': item.get('title') or '未命名记录',
            'url': f"/post/{item['id']}", 'created_at': item['observed_at'],
        }
        corpus_parts.append(snippet)
    text = (
        "<current_situation>\n" + (message.strip() or '（用户希望你对当前这件事独立看一眼）') + "\n</current_situation>\n\n"
        "<raw_factual_records>\n" + ('\n\n'.join(blocks) or '（没有检索到相关的历史原文片段；请只按当前处境逻辑判断并说明信息缺口）') + "\n</raw_factual_records>"
    )
    return {
        'text': text,
        'allowed_post_ids': allowed_post_ids,
        'sources_by_post': sources_by_post,
        'source_corpus': '\n'.join(corpus_parts),
    }


def post_companion_milestone(user_id, milestone_type, title, content, extra_meta=None, marker=None):
    if milestone_type not in ('insight', 'decision', 'experiment', 'review'):
        raise ValueError('无效的里程碑类型')
    conversation = get_or_create_general_conversation(user_id)
    recent = list_companion_messages(conversation['id'], limit=40)
    if marker:
        for item in recent:
            if item.get('kind') == 'milestone' and item.get('meta', {}).get('marker') == marker:
                return None
    meta = {
        'milestone_type': milestone_type,
        'title': title[:120],
        'marker': marker or '',
        'generated_at': local_now().strftime('%Y-%m-%d %H:%M:%S'),
    }
    if extra_meta:
        meta.update(extra_meta)
    return add_companion_message(
        conversation['id'], 'assistant', content, kind='milestone', meta=meta)


def _parse_utc(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace(' ', 'T'))
    except ValueError:
        return None


def _topic_is_available(user_id, topic_key, local_dt):
    topic = get_companion_nudge_topic(user_id, topic_key)
    if not topic:
        return True
    if topic['muted']:
        return False
    today = local_dt.strftime('%Y-%m-%d')
    if topic['muted_until'] and topic['muted_until'] > today:
        return False
    last_sent = _parse_utc(topic['last_sent_at'])
    if last_sent and (local_to_utc(local_dt) - last_sent) < timedelta(days=14):
        return False
    return True


def pre_check_proactive_gate(user_id, local_dt=None):
    local_dt = local_dt or local_now()
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        return False, 'companion_disabled'
    nudge_settings = get_companion_nudge_settings(user_id)
    if not nudge_settings['proactive_enabled']:
        return False, 'proactive_disabled'
    if local_dt.hour >= 22 or local_dt.hour < 8:
        return False, 'quiet_hours'
    utc_dt = local_to_utc(local_dt)
    last_sent = _parse_utc(nudge_settings['last_proactive_at'])
    if last_sent and (utc_dt - last_sent) < timedelta(days=3):
        return False, 'global_cooldown'
    conversation = get_general_conversation(user_id)
    if conversation:
        with get_db_context() as conn:
            row = conn.execute(
                "SELECT created_at FROM companion_messages WHERE conversation_id = ? AND role = 'user' ORDER BY id DESC LIMIT 1",
                (conversation['id'],),
            ).fetchone()
        last_user_at = _parse_utc(row['created_at']) if row else None
        if last_user_at and (utc_dt - last_user_at) < timedelta(minutes=30):
            return False, 'user_recently_active'
    return True, 'ok'


def _filter_sources_in_scope(user_id, sources, settings):
    sources = [s for s in (sources or []) if s.get('id')][:6]
    if not sources:
        return []
    ids = [s['id'] for s in sources]
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    placeholders = ', '.join('?' for _ in ids)
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT p.id, p.title, p.created_at FROM posts p WHERE {' AND '.join(conditions)} AND p.id IN ({placeholders})",
            [*params, *ids],
        ).fetchall()
    by_id = {row['id']: row for row in rows}
    result = []
    for source in sources:
        row = by_id.get(source['id'])
        if row:
            result.append({
                'id': row['id'], 'title': row['title'] or source.get('title') or '未命名记录',
                'url': f"/post/{row['id']}",
                'created_at': str(row['created_at'] or '')[:10],
            })
    return result


def _evidence_sources(evs, limit=3):
    result = []
    seen = set()
    for ev in evs or []:
        pid = ev.get('post_id')
        if not pid or pid in seen:
            continue
        seen.add(pid)
        result.append({
            'id': pid, 'title': ev.get('post_title') or '未命名记录',
            'url': ev.get('url') or f"/post/{pid}", 'created_at': ev.get('observed_at'),
        })
        if len(result) >= limit:
            break
    return result


def _select_proactive_candidate(user_id, settings, local_dt):
    utc_dt = local_to_utc(local_dt)
    today = local_dt.strftime('%Y-%m-%d')

    for item in list_companion_decisions(user_id, status='decided', limit=50):
        if not item.get('review_at') or item['review_at'] > today or item.get('outcome'):
            continue
        topic_key = f"decision_review:{item['id']}"
        if not _topic_is_available(user_id, topic_key, local_dt):
            continue
        facts = {
            'title': item['title'], 'final_choice': item['final_choice'],
            'expected_outcome': item['expected_outcome'], 'risks': item['risks'],
            'falsifier_signal': item.get('falsifier_signal') or '',
            'review_at': item['review_at'], 'decision_id': item['id'],
        }
        sources = _filter_sources_in_scope(user_id, item.get('sources'), settings)
        return 'due_review', topic_key, item['title'], facts, sources

    for thread in list_companion_threads(user_id, status='active', limit=20):
        if not thread.get('next_follow_up_at') or thread['next_follow_up_at'] > today:
            continue
        topic_key = f"thread_followup:{thread['id']}"
        if not _topic_is_available(user_id, topic_key, local_dt):
            continue
        facts = {'question': thread['question'], 'next_follow_up_at': thread['next_follow_up_at']}
        return 'follow_up', topic_key, thread['question'], facts, []

    hyps = list_companion_hypotheses(
        user_id, statuses=['contested', 'supported'], limit=60, settings=settings)
    thread_hyp_ids = {
        hid for thread in list_companion_threads(user_id, status='active', limit=10)
        for hid in thread['hypothesis_ids']
    }
    for hyp in hyps:
        updated = _parse_utc(hyp.get('updated_at'))
        if not updated or (utc_dt - updated) > timedelta(days=3):
            continue
        if hyp['status'] != 'contested' and hyp['id'] not in thread_hyp_ids and not hyp.get('exception_count'):
            continue
        topic_key = f"hypothesis_shift:{hyp['id']}:{hyp['status']}"
        if not _topic_is_available(user_id, topic_key, local_dt):
            continue
        facts = {
            'statement': hyp['statement'], 'scope_condition': hyp.get('scope_condition') or '',
            'status': hyp['status'], 'support_count': hyp.get('support_count'),
            'counter_count': hyp.get('counter_count'), 'exception_count': hyp.get('exception_count', 0),
            'support_quotes': [ev['quote'] for ev in hyp.get('evidence', []) if ev['polarity'] == 'support'][:2],
            'counter_quotes': [ev['quote'] for ev in hyp.get('evidence', []) if ev['polarity'] == 'counter'][:2],
        }
        return 'evidence_shift', topic_key, hyp['statement'][:50], facts, _evidence_sources(hyp.get('evidence'))

    assertions = [
        item for item in list_companion_assertions_for_ai(user_id, settings, limit=40)
        if item.get('kind') == 'statement' and item.get('content')
        and item.get('source') in ('manual', 'chat', 'question', 'feedback')
    ]
    contested = [h for h in hyps if h['status'] == 'contested']
    for assertion in assertions[:20]:
        a_terms = {t for t in _terms(assertion['content']) if t not in STOP_BIGRAMS and len(t) >= 2}
        if not a_terms:
            continue
        for hyp in contested:
            shared = a_terms & set(_terms(hyp['statement'] + ' ' + (hyp.get('scope_condition') or '')))
            shared = {t for t in shared if t not in STOP_BIGRAMS and len(t) >= 2}
            if len(shared) < 2:
                continue
            topic_key = f"direct_conflict:{assertion['id']}:{hyp['id']}"
            if not _topic_is_available(user_id, topic_key, local_dt):
                continue
            facts = {
                'user_said': assertion['content'], 'conflicting_observation': hyp['statement'],
                'scope_condition': hyp.get('scope_condition') or '',
                'quotes': [ev['quote'] for ev in hyp.get('evidence', [])][:3],
            }
            return 'direct_conflict', topic_key, assertion['content'][:30], facts, _evidence_sources(hyp.get('evidence'))
    return None


def run_proactive_check(user_id, provider=None, local_dt=None):
    local_dt = local_dt or local_now()
    ok, reason = pre_check_proactive_gate(user_id, local_dt=local_dt)
    if not ok:
        return {'sent': False, 'reason': reason}
    settings = get_companion_settings(user_id)
    selected = _select_proactive_candidate(user_id, settings, local_dt)
    if not selected:
        return {'sent': False, 'reason': 'no_due_topic'}
    trigger_kind, topic_key, topic_label, facts, sources = selected

    from backend.ai_services.companion import create_companion_provider
    provider = provider or create_companion_provider(user_id)
    decision, usage = compose_proactive_note(user_id, trigger_kind, facts, provider=provider)
    if usage.get('tokens_used') or usage.get('model'):
        _record_deep_usage(user_id, 'companion_proactive', usage)
    if not decision['should_send']:
        snooze_companion_nudge_topic(user_id, topic_key, days=3, topic_label=topic_label)
        return {'sent': False, 'reason': 'ai_silent', 'topic_key': topic_key}

    conversation = get_or_create_general_conversation(user_id)
    message = add_companion_message(
        conversation['id'], 'assistant', decision['message'], sources=sources,
        kind='proactive',
        meta={
            'trigger_kind': trigger_kind, 'topic_key': topic_key, 'topic_label': topic_label,
            'generated_at': local_dt.strftime('%Y-%m-%d %H:%M:%S'),
        },
    )
    record_companion_nudge_sent(user_id, topic_key, topic_label)
    return {
        'sent': True, 'trigger_kind': trigger_kind, 'topic_key': topic_key,
        'conversation_id': conversation['id'], 'message': message,
    }


def maybe_enqueue_proactive_check(user_id):
    """在拉取连续对话时做一次极轻量门槛检查；通过才异步入队，绝不阻塞请求或调用模型。"""
    try:
        ok, _reason = pre_check_proactive_gate(user_id)
        if not ok:
            return None
        from backend.services.task_queue import enqueue
        return enqueue(
            'companion_proactive', {'user_id': user_id},
            dedupe_key=f'companion-proactive:{user_id}', delay_seconds=2,
        )
    except Exception as exc:
        logger.info('伴侣主动回看预检跳过: user=%s error=%s', user_id, exc)
        return None


def submit_proactive_feedback(user_id, message_id=None, topic_key=None, action='less'):
    if action not in ('less', 'mute', 'unmute'):
        raise ValueError('无效的反馈动作')
    topic_label = ''
    resolved_key = (topic_key or '').strip()
    if message_id is not None:
        with get_db_context() as conn:
            row = conn.execute(
                '''
                SELECT m.content, m.kind, m.meta_json
                FROM companion_messages m
                JOIN companion_conversations c ON c.id = m.conversation_id
                WHERE m.id = ? AND c.user_id = ?
                ''',
                (int(message_id), user_id),
            ).fetchone()
        if not row:
            raise ValueError('这条消息不存在')
        if row['kind'] not in ('proactive', 'milestone'):
            raise ValueError('只有主动接回或里程碑消息支持这个反馈')
        try:
            meta = json.loads(row['meta_json'] or '{}')
        except ValueError:
            meta = {}
        resolved_key = resolved_key or meta.get('topic_key') or f"nudge_message:{int(message_id)}"
        topic_label = meta.get('topic_label') or meta.get('title') or ''
    if not resolved_key:
        raise ValueError('缺少话题标识')
    row = set_companion_nudge_topic_feedback(user_id, resolved_key, action, topic_label)

    rule = None
    if action in ('less', 'mute') and topic_label:
        rule = add_companion_rule(
            user_id,
            rule=f'不要主动展开或追问我关于「{topic_label[:40]}」的话题，除非我自己先提起。',
            condition='我没有主动聊起这件事时的对话',
            source_type='explicit', evidence_text=f'用户对主动消息点了“少提这个”（{action}）',
            status='active', priority=10,
        )
    return row, rule


def list_open_loop_notes(user_id, settings, limit=3):
    """给全屏“我们最近在弄明白的”轻视角生成 2～3 张便签数据（无 AI 调用）。"""
    notes = []
    threads = _open_threads_with_hypotheses(user_id, settings, limit=MAX_ACTIVE_THREADS)
    for thread in threads[:limit]:
        question_short = thread['question']
        notes.append({
            'type': 'thread', 'id': thread['id'],
            'title': '还在慢慢弄明白',
            'text': question_short,
            'prompt': f'关于「{question_short[:50]}」，最近我又想了想：',
        })
    if len(notes) < limit:
        from backend.models import list_companion_hypotheses
        hyps = list_companion_hypotheses(
            user_id, statuses=['contested'], limit=5, settings=settings)
        for hyp in hyps:
            if len(notes) >= limit:
                break
            notes.append({
                'type': 'contested', 'id': hyp['id'],
                'title': '有个地方我还没拿准',
                'text': f"关于「{hyp['statement'][:45]}」，不同记录里的你还不太一样：到底是什么条件让结果不同？",
                'prompt': f"关于「{hyp['statement'][:45]}」，其实让结果不同的是：",
            })
    if len(notes) < limit:
        today = local_now().strftime('%Y-%m-%d')
        for item in list_companion_decisions(user_id, status='decided', limit=10):
            if len(notes) >= limit:
                break
            if item.get('review_at') and item['review_at'] <= today and not item.get('outcome'):
                notes.append({
                    'type': 'review', 'id': item['id'],
                    'title': '到了约定回看的时刻',
                    'text': f"「{item['title']}」当时预期：{item.get('expected_outcome') or item.get('final_choice')}。后来现实怎样了？",
                    'prompt': f'关于之前那个选择「{item["title"][:40]}」，后来实际发生的是：',
                })
    return notes[:limit]


def list_living_context(user_id):
    settings = get_companion_settings(user_id)
    threads = list_companion_threads(user_id, limit=20)
    return {
        'threads': threads,
        'max_active_threads': MAX_ACTIVE_THREADS,
        'notes': list_open_loop_notes(user_id, settings, limit=3) if settings.get('enabled') else [],
    }


__all__ = [
    'expand_cross_concept_queries',
    'detect_agenda',
    'extract_user_own_words',
    'build_misread_self_check_text',
    'build_interaction_rules_text',
    'build_open_inquiries_text',
    'record_misread_from_correction',
    'record_bubble_feedback',
    'build_blind_context',
    'post_companion_milestone',
    'pre_check_proactive_gate',
    'run_proactive_check',
    'maybe_enqueue_proactive_check',
    'submit_proactive_feedback',
    'list_open_loop_notes',
    'list_living_context',
    'AGENDA_LABELS',
    'list_companion_rules',
    'set_companion_rule_status',
    'update_companion_rule_text',
    'record_companion_rule_feedback',
    'add_companion_rule',
    'set_companion_misread_status',
    'create_companion_thread',
    'merge_usage',
]
