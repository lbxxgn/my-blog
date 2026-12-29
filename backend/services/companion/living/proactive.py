"""伴侣“活着的理解地图”服务层：议程与语言、盲评隔离上下文、误读自检、里程碑与低频主动回看。 - proactive"""

from datetime import datetime, timedelta
import json
import logging
from backend.models import (
    get_db_context,
    get_companion_settings,
    build_companion_scope,
    get_general_conversation,
    get_or_create_general_conversation,
    add_companion_message,
    list_companion_assertions_for_ai,
    list_companion_decisions,
    list_companion_hypotheses,
    list_companion_threads,
    add_companion_rule,
    get_companion_nudge_settings,
    get_companion_nudge_topic,
    set_companion_nudge_topic_feedback,
    record_companion_nudge_sent,
    snooze_companion_nudge_topic,
)
from backend.services.companion.understanding import _terms
from backend.services.companion.understanding import _record_deep_usage
from backend.services.companion.understanding import STOP_BIGRAMS
from backend.services.companion.llm.understanding import compose_proactive_note
from backend.utils.timezone import local_now, local_to_utc

logger = logging.getLogger(__name__)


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

    from backend.services.companion.llm import create_companion_provider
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
            dedupe_key=f'companion-proactive:{user_id}', delay_seconds=2, priority=2,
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
