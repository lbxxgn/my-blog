"""从作者原文建立证据观察与反证假设，并据此组装对话和画像上下文。 - observation"""

from difflib import SequenceMatcher
import logging
from backend.models import (
    get_db_context,
    get_companion_settings,
    build_companion_scope,
    list_companion_excluded_posts,
    get_companion_observation_meta,
    get_companion_observation_meta_map,
    save_companion_observations,
    mark_companion_observation_failed,
    list_noise_companion_posts,
    create_companion_understanding_run,
    get_active_companion_understanding_run,
    get_companion_understanding_run,
    get_latest_companion_understanding_run,
    update_companion_understanding_run,
    add_companion_run_progress,
    get_companion_understanding_counts,
    get_user_ai_config,
)
from backend.services.companion.llm.understanding import analyze_observation_chunk
from backend.services.companion.llm.understanding import merge_usage
from backend.utils.timezone import local_now

from backend.services.companion.understanding.evidence import SOURCE_WEIGHTS
from backend.services.companion.understanding.evidence import UnderstandingScopeError
from backend.services.companion.understanding.evidence import _norm
from backend.services.companion.understanding.evidence import _obs_weight
from backend.services.companion.understanding.evidence import _observed_date
from backend.services.companion.understanding.evidence import _record_hash
from backend.services.companion.understanding.evidence import _split_chunks
from backend.services.companion.understanding.evidence import get_longterm_post

logger = logging.getLogger(__name__)


def process_observation_post(user_id, post_id, provider=None, schedule=True):
    """细读一篇记录；只从非引用、非代码的作者文本中提取观察。"""
    from backend.services.companion.llm import create_companion_provider

    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise UnderstandingScopeError('请先在伴侣设置中开启功能')
    record = get_longterm_post(user_id, post_id, settings)
    if not record:
        return {'success': True, 'skipped': True, 'reason': 'outside_scope', 'observations': 0}

    content_hash = _record_hash(record['title'], record['content'])
    meta = get_companion_observation_meta(user_id, post_id) or {}
    if meta.get('status') in ('done', 'noise') and meta.get('content_hash') == content_hash:
        return {'success': True, 'skipped': True, 'observations': 0, 'status': meta['status']}

    provider = provider or create_companion_provider(user_id)
    if not record['author_text']:
        save_companion_observations(
            user_id, post_id, content_hash, '', 'noise', '正文主要是引用、代码或空文本',
            0, [], record['observed_at'])
        return {'success': True, 'skipped': False, 'observations': 0, 'status': 'noise'}

    chunks = _split_chunks(record['author_text'])
    raw_observations = []
    results = []
    classes = []
    noise_reasons = []
    try:
        for index, chunk in enumerate(chunks, 1):
            data, result = analyze_observation_chunk(
                user_id, record, chunk, record['context_only_text'], index, len(chunks), provider=provider)
            results.append(result)
            if data.get('noise_reason'):
                noise_reasons.append(data['noise_reason'])
            chunk_class = data['source_class']
            classes.append(chunk_class)
            normalized_chunk = _norm(chunk)
            for item in data['observations']:
                quote = _norm(item['quote'])
                if not quote or quote not in normalized_chunk:
                    logger.warning('深度观察因原文引用不匹配丢弃: user=%s post=%s', user_id, post_id)
                    continue
                raw_observations.append({
                    **item,
                    'quote': quote,
                    'source_class': chunk_class,
                    'weight': _obs_weight(item['kind'], chunk_class),
                })

        if meta.get('force_include') and classes and all(c in ('technical', 'quote_repost', 'noise') for c in classes):
            dominant_class = 'mixed'
            noise_reason = '你手动指定这条内容需要纳入理解'
        else:
            counts = {}
            for value in classes:
                counts[value] = counts.get(value, 0) + 1
            dominant_class = max(counts, key=lambda key: (counts[key], SOURCE_WEIGHTS.get(key, 0)))
            noise_reason = '；'.join(dict.fromkeys(noise_reasons))[:300]
            if dominant_class in ('technical', 'quote_repost', 'noise') and not raw_observations and not noise_reason:
                noise_reason = '主要是技术、引用或流水内容，暂不用于理解长期模式'

        if dominant_class in ('technical', 'quote_repost', 'noise') and raw_observations:
            dominant_class = 'mixed'
        deduped = []
        for item in raw_observations:
            duplicate = False
            for existing in deduped:
                if item['quote'] == existing['quote'] or SequenceMatcher(None, item['summary'], existing['summary']).ratio() > 0.88:
                    duplicate = True
                    break
            if not duplicate:
                deduped.append(item)

        importance = (
            sum(item['weight'] for item in deduped) / len(deduped)
            if deduped else SOURCE_WEIGHTS.get(dominant_class, 0)
        )
        inserted, status = save_companion_observations(
            user_id, post_id, content_hash, _norm(record['author_text']), dominant_class,
            noise_reason, importance, deduped, record['observed_at'],
        )
        from backend.models import save_ai_tag_history
        usage = merge_usage(results)
        ai_config = get_user_ai_config(user_id) or {}
        save_ai_tag_history(
            user_id=user_id, post_id=post_id, action='companion_observe',
            provider=ai_config.get('ai_provider'), model_used=usage.get('model'),
            tokens_used=usage.get('tokens_used', 0), input_tokens=usage.get('input_tokens', 0),
            output_tokens=usage.get('output_tokens', 0), cost=usage.get('cost'),
            currency=usage.get('currency', 'CNY'),
        )
        if schedule and inserted:
            schedule_consolidation(user_id, delay_seconds=120)
        return {
            'success': True, 'skipped': False, 'observations': inserted,
            'status': status, 'source_class': dominant_class,
        }
    except Exception as exc:
        mark_companion_observation_failed(user_id, post_id, content_hash, exc)
        raise


def schedule_consolidation(user_id, delay_seconds=120, expedite=False):
    from backend.services.task_queue import enqueue
    key = f'companion-consolidate:{user_id}'
    task_id = enqueue(
        'companion_consolidate', {'user_id': user_id}, dedupe_key=key,
        delay_seconds=delay_seconds,
        priority=4,
    )
    if expedite:
        with get_db_context() as conn:
            conn.execute(
                "UPDATE background_tasks SET run_after = datetime('now') WHERE kind = 'companion_consolidate' AND dedupe_key = ? AND status = 'pending'",
                (key,),
            )
    return task_id


def backfill_candidates_page(user_id, days, cursor_id=0, limit=5):
    settings = get_companion_settings(user_id)
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    if cursor_id:
        conditions.append('p.id < ?')
        params.append(cursor_id)
    params.append(max(limit * 6, 30))
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT p.* FROM posts p WHERE {' AND '.join(conditions)} ORDER BY p.id DESC LIMIT ?",
            params,
        ).fetchall()
    meta_map = get_companion_observation_meta_map(user_id)
    cutoff = None
    if days:
        from datetime import timedelta
        cutoff = (local_now().date() - timedelta(days=days)).isoformat()

    selected = []
    examined_cursor = cursor_id
    for row in rows:
        examined_cursor = row['id']
        observed = _observed_date(row['created_at'])
        if cutoff and observed < cutoff:
            # 因按 ID 倒序，日期可能不严格单调，不能在此 break，只跳过。
            continue
        content_hash = _record_hash(row['title'], row['content'])
        meta = meta_map.get(row['id'])
        if meta and meta.get('status') in ('done', 'noise') and meta.get('content_hash') == content_hash:
            continue
        selected.append((row, content_hash))
        if len(selected) >= limit:
            break
    return selected, examined_cursor


def _backfill_rows_all(user_id, days):
    settings = get_companion_settings(user_id)
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT p.* FROM posts p WHERE {' AND '.join(conditions)} ORDER BY p.id DESC",
            params,
        ).fetchall()
    from datetime import timedelta
    cutoff = (local_now().date() - timedelta(days=days)).isoformat() if days else None
    return rows, cutoff


def _count_backfill_candidates_exact(user_id, days):
    rows, cutoff = _backfill_rows_all(user_id, days)
    meta_map = get_companion_observation_meta_map(user_id)
    total = 0
    for row in rows:
        observed = _observed_date(row['created_at'])
        if cutoff and observed < cutoff:
            continue
        meta = meta_map.get(row['id'])
        if meta and meta.get('status') in ('done', 'noise') and meta.get('content_hash') == _record_hash(row['title'], row['content']):
            continue
        total += 1
    return total


def start_backfill_run(user_id, days=90):
    days = int(days)
    if days not in (0, 30, 90, 180, 365):
        raise ValueError('回填范围只能是 30、90、180、365 天或全部')
    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise UnderstandingScopeError('请先开启伴侣功能')
    ai_config = get_user_ai_config(user_id) or {}
    if not (ai_config.get('ai_tag_generation_enabled') and ai_config.get('ai_api_key')):
        raise UnderstandingScopeError('请先在 AI 设置中配置对话模型')
    active = get_active_companion_understanding_run(user_id)
    if active:
        return active, False
    from backend.services.companion.profile import mark_profile_pipeline_pending
    mark_profile_pipeline_pending(user_id)
    total = _count_backfill_candidates_exact(user_id, days)
    run = create_companion_understanding_run(user_id, days, total)
    if not run:
        active = get_active_companion_understanding_run(user_id)
        return active, False
    if total == 0:
        update_companion_understanding_run(run['id'], {'status': 'done'})
        schedule_consolidation(user_id, delay_seconds=0, expedite=True)
        run = get_companion_understanding_run(user_id, run['id'])
        return run, True
    from backend.services.task_queue import enqueue
    enqueue('companion_backfill_batch', {'run_id': run['id']}, dedupe_key=None, priority=1)
    return run, True


def process_backfill_batch(run_id, batch_size=5):
    from backend.services.task_queue import enqueue
    from backend.services.companion.llm import create_companion_provider

    with get_db_context() as conn:
        row = conn.execute('SELECT * FROM companion_understanding_runs WHERE id = ?', (run_id,)).fetchone()
    if not row or row['status'] in ('done', 'cancelled'):
        return {'done': True}
    run = dict(row)
    if run['status'] == 'failed':
        update_companion_understanding_run(run_id, {'status': 'running', 'error': None})
    else:
        update_companion_understanding_run(run_id, {'status': 'running'})

    selected, examined_cursor = backfill_candidates_page(
        run['user_id'], run['days'], cursor_id=run.get('cursor_id') or 0, limit=batch_size)
    if not selected:
        update_companion_understanding_run(run_id, {'status': 'done', 'cursor_id': examined_cursor, 'error': None})
        schedule_consolidation(run['user_id'], delay_seconds=0, expedite=True)
        return {'done': True, 'processed': 0}

    provider = create_companion_provider(run['user_id'])
    processed = noise = failed = observations = 0
    for post_row, _hash in selected:
        try:
            result = process_observation_post(
                run['user_id'], post_row['id'], provider=provider, schedule=False)
            if result.get('skipped') and result.get('reason') == 'outside_scope':
                continue
            processed += 1
            observations += result.get('observations', 0)
            if result.get('status') == 'noise':
                noise += 1
        except Exception as exc:
            logger.warning('回填单篇失败，游标继续前进: run=%s post=%s error=%s', run_id, post_row['id'], exc)
            failed += 1
    update_companion_understanding_run(run_id, {'cursor_id': examined_cursor})
    add_companion_run_progress(
        run_id, processed=processed, noise=noise, failed=failed, observations=observations)
    enqueue('companion_backfill_batch', {'run_id': run_id}, dedupe_key=None, priority=1)
    return {'done': False, 'processed': processed, 'failed': failed}


def understanding_status_payload(user_id):
    settings = get_companion_settings(user_id)
    run = get_active_companion_understanding_run(user_id) or get_latest_companion_understanding_run(user_id)
    counts = get_companion_understanding_counts(user_id, settings)
    return {
        'run': run,
        'counts': counts,
        'noise_posts': list_noise_companion_posts(user_id, limit=30),
        'excluded_posts': list_companion_excluded_posts(user_id, limit=50),
    }
