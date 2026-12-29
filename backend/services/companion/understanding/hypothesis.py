"""从作者原文建立证据观察与反证假设，并据此组装对话和画像上下文。 - hypothesis"""

import logging
from backend.models import (
    get_db_context,
    get_companion_settings,
    add_companion_user_assertion,
    list_companion_assertions_for_ai,
    list_active_suppression_texts,
    list_companion_observations,
    save_companion_hypothesis,
    link_companion_hypothesis_evidence,
    recalculate_companion_hypothesis,
    set_companion_hypothesis_status,
    list_companion_hypotheses,
    get_companion_hypothesis,
    merge_companion_hypotheses,
)
from backend.services.companion.llm.understanding import propose_hypothesis_updates
from backend.services.companion.llm.understanding import classify_hypothesis_evidence
from backend.services.companion.llm.understanding import merge_usage

from backend.services.companion.understanding.deep_chat import _record_deep_usage
from backend.services.companion.understanding.evidence import UnderstandingScopeError
from backend.services.companion.understanding.evidence import _is_suppressed
from backend.services.companion.understanding.evidence import _norm
from backend.services.companion.understanding.evidence import _similar_text
from backend.services.companion.understanding.evidence import retrieve_evidence_candidates
from backend.services.companion.understanding.observation import schedule_consolidation

logger = logging.getLogger(__name__)


def consolidate_hypotheses(user_id, provider=None, max_reviews=6):
    """把新观察收敛成假设，再主动找反证并按确定性规则计算状态。"""
    from backend.services.companion.llm import create_companion_provider

    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise UnderstandingScopeError('伴侣功能未开启')
    provider = provider or create_companion_provider(user_id)
    usage_results = []

    from backend.models import retire_deleted_source_hypotheses
    retire_deleted_source_hypotheses(user_id)
    all_hyps = list_companion_hypotheses(user_id, statuses=None, limit=300)
    for hyp in all_hyps:
        # 原始文章删除会级联删证据；链接数与上次核验不一致的旧假设直接退休，不再复述旧总结。
        actual_links = hyp.get('evidence_total_count', len(hyp.get('evidence', [])))
        stored_count = hyp.get('link_count_at_last_recalc')
        if stored_count is not None and actual_links != stored_count:
            set_companion_hypothesis_status(user_id, hyp['id'], 'outdated')
            hyp['status'] = 'outdated'
    # 必须查全量 observation_id 关联，不能只用展示上限 24 条的 evidence 列表，否则旧观察会被误判为未链接而重复提案。
    active_status_hyps = [h for h in all_hyps if h['status'] not in ('outdated', 'rejected')]
    active_status_hyps.sort(key=lambda item: item['id'])
    active_obs_linked = set()
    if active_status_hyps:
        with get_db_context() as conn:
            ids = [h['id'] for h in active_status_hyps]
            for offset in range(0, len(ids), 400):
                chunk = ids[offset:offset + 400]
                marks = ', '.join('?' for _ in chunk)
                rows = conn.execute(
                    f'SELECT DISTINCT observation_id FROM companion_hypothesis_evidence WHERE observation_id IS NOT NULL AND hypothesis_id IN ({marks})',
                    chunk,
                ).fetchall()
                active_obs_linked.update(row[0] for row in rows if row[0] is not None)
    linked_obs_ids = active_obs_linked
    observations = [
        obs for obs in list_companion_observations(user_id, settings=settings, limit=1500)
        if obs['id'] not in linked_obs_ids
    ][:150]
    observations.sort(key=lambda item: (item['observed_at'], item['id']))
    active_hyps = [h for h in all_hyps if h['status'] in ('candidate', 'supported', 'confirmed', 'contested')][:60]
    assertions = list_companion_assertions_for_ai(user_id, settings, limit=60)

    queries_map = {}
    changed_ids = []
    proposed_rules_created = 0
    threads_created = 0
    if observations:
        proposal_data, result = propose_hypothesis_updates(
            user_id, observations, active_hyps, assertions, provider=provider)
        usage_results.append(result)
        if isinstance(proposal_data, dict):
            updates = proposal_data.get('updates') or []
            proposed_rules = proposal_data.get('proposed_rules') or []
        else:
            updates = proposal_data or []
            proposed_rules = []
        obs_map = {obs['id']: obs for obs in observations}
        suppressions = list_active_suppression_texts(user_id)
        active_map = {h['id']: h for h in active_hyps}

        from backend.models import (
            list_companion_threads, create_companion_thread, update_companion_thread,
            add_companion_rule, list_companion_rules,
        )
        for update in updates[:8]:
            operation = update.get('operation') or ('revise' if update.get('existing_id') else 'add')
            existing_id = update.get('existing_id')
            if operation in ('revise', 'merge', 'retire') and existing_id not in active_map:
                operation = 'add' if update.get('statement') and not _is_suppressed(update['statement'], suppressions) else 'skip'
            if operation == 'skip':
                continue

            hid = existing_id
            if operation == 'retire':
                # 用户亲自确认过的理解不允许后台 AI 静默退休。
                if active_map[existing_id]['status'] != 'confirmed':
                    set_companion_hypothesis_status(user_id, existing_id, 'outdated')
                    active_map[existing_id]['status'] = 'outdated'
                continue

            if operation == 'merge':
                target_id = update.get('target_id')
                if target_id not in active_map or target_id == existing_id:
                    continue
                if update['statement'] and not _is_suppressed(update['statement'], suppressions):
                    save_companion_hypothesis(user_id, {
                        'id': target_id, 'statement': update['statement'],
                        **({'scope_condition': update['scope_condition']} if update.get('scope_condition') else {}),
                    })
                merge_companion_hypotheses(user_id, existing_id, target_id)
                active_map[existing_id]['status'] = 'outdated'
                hid = target_id
            elif operation == 'revise':
                data = {'id': hid}
                if update['statement'] and not _is_suppressed(update['statement'], suppressions):
                    data['statement'] = update['statement']
                for key in ('basis_kind', 'dimension', 'scope_condition', 'horizon', 'hypothesis_kind'):
                    if update.get(key):
                        data[key] = update[key]
                if update.get('loop'):
                    data['loop'] = update['loop']
                save_companion_hypothesis(user_id, data)
            else:
                if not update.get('statement') or _is_suppressed(update['statement'], suppressions):
                    continue
                similar = next(
                    (item for item in active_map.values()
                     if item['status'] != 'outdated' and _similar_text(item['statement'], update['statement']) > 0.84),
                    None,
                )
                if similar:
                    # 相似条目已存在：补充证据链接，不改写它的表述，避免来回抖动。
                    hid = similar['id']
                else:
                    payload = {
                        'basis_kind': update['basis_kind'], 'dimension': update['dimension'],
                        'statement': update['statement'], 'scope_condition': update['scope_condition'],
                        'horizon': update['horizon'], 'hypothesis_kind': update.get('hypothesis_kind', 'pattern'),
                    }
                    if update.get('loop'):
                        payload['loop'] = update['loop']
                    hid = save_companion_hypothesis(user_id, payload)
                    active_map[hid] = {'id': hid, 'statement': update['statement'], 'status': 'candidate'}

            queries_map[hid] = (update.get('support_queries') or [], update.get('counter_queries') or [])
            if hid not in changed_ids:
                changed_ids.append(hid)
            for obs_id in update.get('observation_ids') or []:
                obs = obs_map.get(obs_id)
                if not obs:
                    continue
                link_companion_hypothesis_evidence(
                    user_id, hid, obs['post_id'], obs['quote'], 'support',
                    situation=obs['situation'], weight=obs['weight'],
                    observed_at=obs['observed_at'], observation_id=obs['id'],
                )
            recalculate_companion_hypothesis(user_id, hid)

            question = (update.get('inquiry_question') or '').strip()
            if question and len(question) >= 8:
                threads = list_companion_threads(user_id, status='active', limit=10)
                existing_thread = next(
                    (t for t in threads if _similar_text(t['question'], question) > 0.72), None)
                if existing_thread:
                    merged_ids = list(dict.fromkeys([*existing_thread['hypothesis_ids'], hid]))
                    if merged_ids != existing_thread['hypothesis_ids']:
                        update_companion_thread(user_id, existing_thread['id'], {'hypothesis_ids': merged_ids})
                elif threads_created < 1:
                    try:
                        create_companion_thread(user_id, question, hypothesis_ids=[hid])
                        threads_created += 1
                    except ValueError:
                        pass

        if proposed_rules:
            existing_rules = list_companion_rules(user_id, status=['active', 'proposed'], limit=80)
            for item in proposed_rules[:3]:
                rule_text = item['rule']
                if _is_suppressed(rule_text, suppressions):
                    continue
                if any(_similar_text(r['rule'], rule_text) > 0.8 for r in existing_rules):
                    continue
                created = add_companion_rule(
                    user_id, rule=rule_text, condition=item.get('condition', ''),
                    source_type='inferred', evidence_text=item.get('evidence_text', ''),
                    status='proposed', priority=0,
                )
                existing_rules.append(created)
                proposed_rules_created += 1

    active_after = list_companion_hypotheses(
        user_id, statuses=['contested', 'candidate', 'supported', 'confirmed'], limit=100)
    review_ids = list(changed_ids)
    # 优先审核从未或较少有反例的假设；剩余名额按最久未更新轮询。
    for hyp in sorted(active_after, key=lambda item: item['updated_at']):
        if len(review_ids) >= max_reviews:
            break
        if hyp['id'] not in review_ids and hyp['status'] != 'confirmed':
            review_ids.append(hyp['id'])
    by_id = {item['id']: item for item in active_after}
    review_hyps = [by_id[hid] for hid in review_ids if hid in by_id][:max_reviews]

    evidence_added = 0
    for offset in range(0, len(review_hyps), 3):
        chunk_hyps = review_hyps[offset:offset + 3]
        batch = []
        for hyp in chunk_hyps:
            support_q, counter_q = queries_map.get(hyp['id'], ([hyp['statement']], [hyp['scope_condition']] if hyp['scope_condition'] else []))
            if not counter_q:
                counter_q = [hyp['statement']]
            candidates = retrieve_evidence_candidates(
                user_id, support_q, counter_q, settings, limit=12)
            batch.append({'hypothesis': hyp, 'queries': counter_q, 'candidates': candidates})
        reviews, result = classify_hypothesis_evidence(user_id, batch, provider=provider)
        usage_results.append(result)
        batch_by_id = {group['hypothesis']['id']: group for group in batch}
        for hid, items in reviews.items():
            group = batch_by_id.get(hid)
            if not group:
                continue
            candidate_map = {candidate['id']: candidate for candidate in group['candidates']}
            for item in items:
                candidate = candidate_map.get(item['post_id'])
                if not candidate or item['relation'] == 'irrelevant':
                    continue
                quote = _norm(item['quote'])
                if not quote or quote not in _norm(candidate['snippet']):
                    continue
                if link_companion_hypothesis_evidence(
                    user_id, hid, item['post_id'], quote, item['relation'],
                    situation=item['situation'], weight=0.85,
                    observed_at=candidate['observed_at'],
                ):
                    evidence_added += 1
            recalculate_companion_hypothesis(user_id, hid)

    usage = merge_usage(usage_results)
    if usage['tokens_used'] or usage['model']:
        _record_deep_usage(user_id, 'companion_consolidate', usage)
    return {
        'new_observations_considered': len(observations),
        'changed_hypotheses': len(changed_ids),
        'reviewed_hypotheses': len(review_hyps),
        'evidence_added': evidence_added,
        'proposed_rules': proposed_rules_created,
        'threads_created': threads_created,
    }


def apply_hypothesis_feedback(user_id, hypothesis_id, feedback, correction=''):
    correction = (correction or '').strip()
    if len(correction) > 2000:
        raise ValueError('补充说明不能超过 2000 字')
    hyp = get_companion_hypothesis(user_id, hypothesis_id)
    if not hyp:
        raise UnderstandingScopeError('这条理解不存在')
    mapping = {
        'accurate': ('confirmed', '说得准', ''),
        'inaccurate': ('rejected', 'wrong', correction),
        'not_me': ('rejected', 'not_me', correction),
        'overgeneralized': ('candidate', 'overgeneralized', correction),
        'changed': ('outdated', 'changed', correction),
    }
    if feedback not in mapping:
        raise ValueError('无效的反馈类型')
    new_status, reason_type, _ = mapping[feedback]
    set_companion_hypothesis_status(user_id, hypothesis_id, new_status)

    if feedback == 'accurate':
        content = correction or f"我确认这个理解：{hyp['statement']}"
        suppressed = ''
    elif feedback == 'overgeneralized':
        content = correction or '这条理解太泛或范围太大，需要加上适用条件，不要当成稳定结论。'
        suppressed = hyp['statement']
    elif feedback == 'changed':
        content = correction or '这个理解以前可能符合我，但现在已经变了。'
        suppressed = hyp['statement']
    else:
        content = correction or '这条理解不符合我，请不要再用它描述我。'
        suppressed = hyp['statement']

    assertion = add_companion_user_assertion(
        user_id, content=content, kind='correction' if feedback != 'accurate' else 'statement',
        source='feedback', target_hypothesis_id=hypothesis_id, reason_type=reason_type,
        suppressed_content=suppressed,
    )
    if feedback in ('overgeneralized', 'inaccurate', 'not_me', 'changed'):
        schedule_consolidation(user_id, delay_seconds=45, expedite=False)
        try:
            from backend.services.companion.living import record_misread_from_correction
            mistaken = (
                f"{hyp['statement']}（在缺少适用条件时推广）" if feedback == 'overgeneralized'
                else f"{hyp['statement']}（以前可能如此，但现在已变）" if feedback == 'changed'
                else hyp['statement']
            )
            record_misread_from_correction(
                user_id, correction or content, mistaken_source=mistaken, source_type='correction')
        except Exception as exc:
            logger.info('假设纠正写入误读笔记跳过: %s', exc)
    elif feedback == 'accurate':
        try:
            from backend.services.companion.living import post_companion_milestone
            post_companion_milestone(
                user_id, 'insight', '你确认了一个关于自己的理解',
                f"你刚确认了这条理解：“{hyp['statement']}”。"
                + (f"它主要适用于：{hyp['scope_condition']}。" if hyp.get('scope_condition') else ''),
                marker=f"hypothesis_confirmed:{hypothesis_id}",
            )
        except Exception as exc:
            logger.info('确认理解里程碑写入跳过: %s', exc)
    from backend.services.companion.profile import request_profile_update
    try:
        request_profile_update(user_id)
    except Exception:
        logger.info('假设反馈后画像已标记待更新，稍后自动归纳')
    return assertion


def submit_hypothesis_correction_to_queue(user_id):
    schedule_consolidation(user_id, delay_seconds=30, expedite=False)
