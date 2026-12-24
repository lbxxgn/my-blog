"""第三期决策陪伴：卡片分析、本人选择、到期回看与理解修正。"""
import re
from datetime import datetime, timedelta

from backend.models import (
    create_companion_decision,
    get_companion_decision,
    get_companion_settings,
    get_memory_context,
    list_companion_decisions,
    list_companion_decisions_for_context,
    update_companion_decision,
    delete_companion_decision,
)
from backend.ai_services.companion import (
    generate_decision_analysis,
    generate_decision_review_content,
)
from backend.services.companion import (
    CompanionContentError,
    find_related_records,
    _source_payload,
    _record_usage,
)
from backend.services.companion_profile import get_profile_ai_context
from backend.utils.markdown_renderer import render_content
from backend.utils.timezone import local_now, utc_now


DATE_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}$')


class CompanionReviewError(Exception):
    pass


def _required_text(value, label, max_length):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'请填写{label}')
    value = value.strip()
    if len(value) > max_length:
        raise ValueError(f'{label}不能超过 {max_length} 字')
    return value


def _optional_text(value, label, max_length):
    if value is None:
        return ''
    if not isinstance(value, str):
        raise ValueError(f'{label}格式不正确')
    value = value.strip()
    if len(value) > max_length:
        raise ValueError(f'{label}不能超过 {max_length} 字')
    return value


def validate_review_date(value):
    value = (value or '').strip()
    if not value:
        return ''
    if not DATE_PATTERN.match(value):
        raise ValueError('回看日期格式应为 YYYY-MM-DD')
    try:
        datetime.strptime(value, '%Y-%m-%d')
    except ValueError:
        raise ValueError('回看日期不是有效日期') from None
    return value


def _decorate(decision):
    item = dict(decision)
    today = local_now().strftime('%Y-%m-%d')
    item['due'] = bool(
        item['status'] == 'decided' and item['review_at'] and item['review_at'] <= today
    )
    item['outcome_html'] = (
        render_content(item['outcome_reflection'], 'markdown')
        if item.get('outcome_reflection') else ''
    )
    return item


def list_decision_cards(user_id, status=None):
    if status and status not in ('exploring', 'decided', 'reviewed'):
        raise ValueError('无效的决策状态')
    cards = [_decorate(item) for item in list_companion_decisions(user_id, status=status, limit=100)]
    return cards, sum(1 for item in cards if item['due'])


def create_decision_card(user_id, payload, provider=None):
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')

    situation = _required_text(payload.get('situation'), '决策情境', 8000)
    raw_options = payload.get('options')
    if isinstance(raw_options, str):
        raw_options = raw_options.splitlines()
    if not isinstance(raw_options, list):
        raise ValueError('请填写至少两个候选选项')
    options = []
    for raw in raw_options:
        option = _optional_text(raw, '候选选项', 120)
        if option and option not in options:
            options.append(option)
    if len(options) < 2 or len(options) > 6:
        raise ValueError('请填写 2～6 个不同的候选选项')

    title = _optional_text(payload.get('title'), '标题', 120)
    if not title:
        title = ' '.join(situation.split())[:28]
    review_at = validate_review_date(payload.get('review_at')) or (
        local_now() + timedelta(days=14)
    ).strftime('%Y-%m-%d')
    expected_outcome = _optional_text(payload.get('expected_outcome'), '预期结果', 4000)
    risks = _optional_text(payload.get('risks'), '担心的风险', 4000)

    related = find_related_records(
        user_id, f"{title}\n{situation}\n{' '.join(options)}", limit=6)
    profile = get_profile_ai_context(user_id)
    memories = get_memory_context(user_id, limit=30, settings=settings)
    past = list_companion_decisions_for_context(user_id, limit=8)
    analysis, result = generate_decision_analysis(
        user_id,
        {
            'title': title,
            'situation': situation,
            'options': options,
            'risks': risks,
            'expected_outcome': expected_outcome,
        },
        profile,
        memories,
        related,
        past,
        provider=provider,
    )
    cited_ids = {
        source_id
        for criterion in analysis['criteria']
        for source_id in criterion['source_ids']
    }
    sources = [_source_payload(item) for item in related if item['id'] in cited_ids]
    decision = create_companion_decision(user_id, {
        'title': title,
        'situation': situation,
        'options': options,
        'analysis': analysis,
        'sources': sources,
        'expected_outcome': expected_outcome,
        'risks': risks,
        'review_at': review_at,
        'model': result.get('model'),
        'tokens_used': result.get('tokens_used', 0),
    })
    _record_usage(user_id, None, 'companion_decision_analysis', result)
    return _decorate(decision)


def update_decision_card(user_id, decision_id, payload):
    current = get_companion_decision(user_id, decision_id)
    if not current:
        raise CompanionContentError('决策卡片不存在')

    updates = {}
    for key, label, max_length in (
        ('title', '标题', 120),
        ('final_choice', '最终选择', 1000),
        ('choice_reason', '选择理由', 4000),
        ('expected_outcome', '预期结果', 4000),
        ('risks', '担心的风险', 4000),
    ):
        if key in payload:
            value = _optional_text(payload.get(key), label, max_length)
            if key == 'title' and not value:
                raise ValueError('标题不能为空')
            updates[key] = value
    if 'review_at' in payload:
        updates['review_at'] = validate_review_date(payload.get('review_at'))
    if not updates:
        raise ValueError('没有需要保存的内容')

    if 'final_choice' in updates and current['status'] != 'reviewed':
        updates['status'] = 'decided' if updates['final_choice'] else 'exploring'
    update_companion_decision(user_id, decision_id, updates)
    return _decorate(get_companion_decision(user_id, decision_id))


def review_decision_card(user_id, decision_id, outcome, provider=None):
    decision = get_companion_decision(user_id, decision_id)
    if not decision:
        raise CompanionContentError('决策卡片不存在')
    if not decision['final_choice']:
        raise ValueError('请先记录你的最终选择，再做结果回看')
    if not get_companion_settings(user_id).get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')
    outcome = _required_text(outcome, '实际结果', 8000)
    profile_context = get_profile_ai_context(user_id)

    update_companion_decision(user_id, decision_id, {
        'outcome': outcome,
        'review_error': '',
        'reviewed_at': utc_now().strftime('%Y-%m-%d %H:%M:%S'),
    })
    decision = get_companion_decision(user_id, decision_id)
    try:
        reflection, insight, result = generate_decision_review_content(
            user_id, decision, profile_context, provider=provider)
    except Exception as exc:
        update_companion_decision(user_id, decision_id, {'review_error': str(exc)[:500]})
        raise CompanionReviewError(str(exc)) from exc

    update_companion_decision(user_id, decision_id, {
        'status': 'reviewed',
        'outcome': outcome,
        'outcome_reflection': reflection,
        'outcome_insight': insight,
        'review_error': None,
        'reviewed_at': utc_now().strftime('%Y-%m-%d %H:%M:%S'),
    })
    _record_usage(user_id, None, 'companion_decision_review', result)
    return _decorate(get_companion_decision(user_id, decision_id))


def remove_decision_card(user_id, decision_id):
    if not delete_companion_decision(user_id, decision_id):
        raise CompanionContentError('决策卡片不存在')
    return True
