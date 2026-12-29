"""决策陪伴：盲评对照与结构化证据分析、本人选择、事前预测与结果回看校准。"""
import hashlib
import logging
import re
from datetime import datetime, timedelta

from backend.models import (
    create_companion_decision,
    get_companion_decision,
    get_companion_settings,
    list_companion_decisions,
    list_companion_decisions_for_context,
    update_companion_decision,
    delete_companion_decision,
)
from backend.services.companion.llm import generate_blind_decision_analysis
from backend.services.companion.llm import generate_decision_analysis
from backend.services.companion.llm import generate_decision_review_content
from backend.services.companion.conversation import CompanionContentError
from backend.services.companion.conversation import find_related_records
from backend.services.companion.conversation import _source_payload
from backend.services.companion.conversation import _record_usage
from backend.utils.markdown_renderer import render_content
from backend.utils.timezone import local_now, utc_now

logger = logging.getLogger(__name__)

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


def _confidence(value, default=50):
    if value is None or value == '':
        return int(default)
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError('把握度应是 0～100 的整数') from None
    if not 0 <= number <= 100:
        raise ValueError('把握度应在 0～100 之间')
    return number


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


def _evidence_context_for_decision(user_id, text, settings):
    from backend.models import list_companion_assertions_for_ai
    from backend.services.companion.understanding import build_assertion_and_hypothesis_context

    base = build_assertion_and_hypothesis_context(
        user_id, text, settings, max_assertions=0, max_hyps=8)
    # 决策场景里，用户明确说过的边界、底线与偏好不能被话题关键词分数漏掉：显式断言优先全量给（上限 16 条）。
    explicit_items = [
        item for item in list_companion_assertions_for_ai(user_id, settings, limit=120)
        if item.get('content')
    ]
    priority_kinds = {'boundary': 0, 'correction': 1, 'statement': 2, 'state': 3}
    explicit_items.sort(key=lambda item: (priority_kinds.get(item['kind'], 4), -item['id']))
    lines = []
    for item in explicit_items[:16]:
        label = {'boundary': '你明确划过的边界', 'correction': '你纠正过我的原话',
                 'statement': '你明确说过的偏好/事实', 'state': '你当前的状态'}.get(item['kind'], '你明确表达')
        lines.append(f"- [{label}] {item['content']}")
    assertions_text = '\n'.join(lines) or base['assertions_text']
    return assertions_text + '\n\n' + base['hypotheses_text']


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
    prediction_confidence = _confidence(payload.get('prediction_confidence'), 50)

    form_for_ai = {
        'title': title, 'situation': situation, 'options': options,
        'risks': risks, 'expected_outcome': expected_outcome,
    }
    # 盲评先独立运行：只拿当前表单客观字段，不接触画像、断言、假设或历史决策。
    blind_analysis, blind_result = generate_blind_decision_analysis(
        user_id, form_for_ai, provider=provider)

    related = find_related_records(
        user_id, f"{title}\n{situation}\n{' '.join(options)}", limit=6)
    evidence_context = _evidence_context_for_decision(user_id, f'{title}\n{situation}', settings)
    past = list_companion_decisions_for_context(user_id, limit=8)
    analysis, result = generate_decision_analysis(
        user_id, form_for_ai, '', [], related, past, provider=provider,
        evidence_context=evidence_context, blind_review=blind_analysis,
    )
    falsifier_signal = (
        _optional_text(payload.get('falsifier_signal'), '证伪信号', 400)
        or analysis.get('falsifier_signal', '')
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
        'falsifier_signal': falsifier_signal,
        'prediction_confidence': prediction_confidence,
        'blind_analysis': blind_analysis,
        'perspective_diff': analysis.get('blind_comparison', ''),
    })
    _record_usage(user_id, None, 'companion_decision_blind', blind_result)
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
        ('falsifier_signal', '证伪信号', 400),
    ):
        if key in payload:
            value = _optional_text(payload.get(key), label, max_length)
            if key == 'title' and not value:
                raise ValueError('标题不能为空')
            updates[key] = value
    if 'prediction_confidence' in payload:
        updates['prediction_confidence'] = _confidence(payload.get('prediction_confidence'))
    if 'review_at' in payload:
        updates['review_at'] = validate_review_date(payload.get('review_at'))
    if not updates:
        raise ValueError('没有需要保存的内容')

    choice_changed = (
        'final_choice' in updates and bool(updates['final_choice'])
        and (not current['final_choice'] or updates['final_choice'] != current['final_choice'])
    )
    if 'final_choice' in updates and current['status'] != 'reviewed':
        updates['status'] = 'decided' if updates['final_choice'] else 'exploring'
    update_companion_decision(user_id, decision_id, updates)
    updated = _decorate(get_companion_decision(user_id, decision_id))

    if choice_changed:
        try:
            from backend.services.companion.living import post_companion_milestone
            lines = [
                f"你把「{updated['title']}」的选择记下来了：{updated['final_choice']}。",
            ]
            if updated.get('choice_reason'):
                lines.append(f"真正说服你的理由是：{updated['choice_reason'][:220]}。")
            if updated.get('expected_outcome'):
                lines.append(f"你期待看到的是：{updated['expected_outcome'][:200]}。")
            if updated.get('falsifier_signal'):
                lines.append(f"你也留下了证伪信号（出现它就要重新审视判断）：{updated['falsifier_signal'][:160]}。")
            if updated.get('review_at'):
                lines.append(f"我们在 {updated['review_at']} 前后再一起看看现实给出的答案。")
            marker_hash = hashlib.sha256(
                f"{updated['final_choice']}|{updated['choice_reason']}|{updated['review_at']}".encode('utf-8')
            ).hexdigest()[:12]
            post_companion_milestone(
                user_id, 'decision', f"选择记录：{updated['title']}", '\n'.join(lines),
                extra_meta={'decision_id': updated['id'], 'url': '/companion#decisions'},
                marker=f"decision_choice:{updated['id']}:{marker_hash}",
            )
        except Exception as exc:
            logger.info('选择里程碑写入跳过: %s', exc)
    return updated


def review_decision_card(user_id, decision_id, outcome, provider=None):
    decision = get_companion_decision(user_id, decision_id)
    if not decision:
        raise CompanionContentError('决策卡片不存在')
    if not decision['final_choice']:
        raise ValueError('请先记录你的最终选择，再做结果回看')
    if not get_companion_settings(user_id).get('enabled'):
        raise CompanionContentError('请先在伴侣设置中开启功能')
    outcome = _required_text(outcome, '实际结果', 8000)

    update_companion_decision(user_id, decision_id, {
        'outcome': outcome,
        'review_error': '',
        'reviewed_at': utc_now().strftime('%Y-%m-%d %H:%M:%S'),
    })
    decision = get_companion_decision(user_id, decision_id)
    try:
        reflection, insight, result = generate_decision_review_content(
            user_id, decision, profile='', provider=provider)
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
    updated = _decorate(get_companion_decision(user_id, decision_id))

    try:
        from backend.services.companion.living import post_companion_milestone
        marker_hash = hashlib.sha256(f'{outcome}|{insight}'.encode('utf-8')).hexdigest()[:12]
        post_companion_milestone(
            user_id, 'review', f"一起回看：{updated['title']}",
            f"当初的预期是「{updated['expected_outcome'] or updated['final_choice']}」，后来实际发生的是：{outcome[:240]}\n\n"
            f"这次回看留下的校准经验：{insight}",
            extra_meta={'decision_id': updated['id'], 'url': '/companion#decisions'},
            marker=f"decision_reviewed:{updated['id']}:{marker_hash}",
        )
    except Exception as exc:
        logger.info('回看里程碑写入跳过: %s', exc)
    return updated


def remove_decision_card(user_id, decision_id):
    if not delete_companion_decision(user_id, decision_id):
        raise CompanionContentError('决策卡片不存在')
    return True
