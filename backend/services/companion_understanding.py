"""从作者原文建立证据观察与反证假设，并据此组装对话和画像上下文。"""

from difflib import SequenceMatcher
import hashlib
from html.parser import HTMLParser
import logging
import re

from backend.models import (
    get_db_context,
    get_companion_settings,
    build_companion_scope,
    list_companion_excluded_posts,
    add_companion_user_assertion,
    list_companion_user_assertions,
    list_companion_assertions_for_ai,
    ensure_confirmed_memory_assertions,
    list_active_suppression_texts,
    get_companion_observation_meta,
    get_companion_observation_meta_map,
    save_companion_observations,
    mark_companion_observation_failed,
    list_companion_observations,
    list_noise_companion_posts,
    save_companion_hypothesis,
    link_companion_hypothesis_evidence,
    recalculate_companion_hypothesis,
    set_companion_hypothesis_status,
    list_companion_hypotheses,
    get_companion_hypothesis,
    create_companion_understanding_run,
    get_active_companion_understanding_run,
    get_companion_understanding_run,
    get_latest_companion_understanding_run,
    update_companion_understanding_run,
    add_companion_run_progress,
    get_companion_understanding_counts,
    update_companion_conversation_summary,
    count_companion_messages,
    list_companion_messages,
    list_companion_decisions_for_context,
    get_user_ai_config,
)
from backend.ai_services.companion_understanding import (
    analyze_observation_chunk,
    propose_hypothesis_updates,
    classify_hypothesis_evidence,
    select_question_evidence,
    generate_deep_chat_response,
    summarize_conversation_context,
    merge_usage,
)
from backend.utils.text import strip_html_tags
from backend.utils.timezone import local_now, utc_to_local

logger = logging.getLogger(__name__)

SOURCE_WEIGHTS = {
    'self_reflection': 1.0,
    'life_event': 0.85,
    'mixed': 0.7,
    'opinion': 0.5,
    'technical': 0.15,
    'quote_repost': 0.05,
    'noise': 0.05,
}
STOP_BIGRAMS = {
    '我们', '什么', '一个', '觉得', '可以', '因为', '就是', '自己', '没有', '这个',
    '他们', '时候', '现在', '还是', '知道', '如果', '所以', '但是', '真的', '比较',
    '一些', '事情', '有点', '记录', '内容', '今天', '最近',
}
CORRECTION_RE = re.compile(
    r'你(?:理解)?错了|你说得不对|不是这样|并不是|我没这个意思|不是这个意思|'
    r'其实我是|其实我不是|其实我的|我现在已经|我现在不再|更准确地说'
)


class UnderstandingScopeError(Exception):
    pass


class _AuthorHTMLParser(HTMLParser):
    """把作者叙述与 blockquote / code 内容分开，避免把别人观点当本人证据。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.buffers = {'author': [], 'context': []}
        self.quote_depth = 0
        self.code_depth = 0
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ('script', 'style'):
            self.skip_depth += 1
            return
        if self.skip_depth:
            return
        if tag == 'blockquote':
            self.buffers['author'].append('\n')
            self.buffers['context'].append('\n')
            self.quote_depth += 1
        elif tag in ('pre', 'code'):
            self.buffers['context'].append('\n')
            self.code_depth += 1
        elif tag in ('p', 'div', 'section', 'article', 'li', 'h1', 'h2', 'h3', 'h4', 'br'):
            self.buffers['author'].append('\n')
            self.buffers['context'].append('\n')

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ('script', 'style') and self.skip_depth:
            self.skip_depth -= 1
            return
        if self.skip_depth:
            return
        if tag == 'blockquote' and self.quote_depth:
            self.quote_depth -= 1
            self.buffers['context'].append('\n')
            self.buffers['author'].append('\n')
        elif tag in ('pre', 'code') and self.code_depth:
            self.code_depth -= 1
            self.buffers['context'].append('\n')

    def handle_data(self, data):
        if self.skip_depth:
            return
        target = 'context' if (self.quote_depth or self.code_depth) else 'author'
        self.buffers[target].append(data)

    def texts(self):
        author = _clean_paragraphs(''.join(self.buffers['author']))
        context = _clean_paragraphs(''.join(self.buffers['context']))
        return author, context


def _clean_paragraphs(text):
    lines = []
    for line in (text or '').replace('\r', '').split('\n'):
        cleaned = re.sub(r'[ \t\f\v]+', ' ', line).strip()
        if cleaned:
            lines.append(cleaned)
    return '\n'.join(lines)


def _norm(text):
    return ' '.join(str(text or '').split()).strip()


def _terms(text):
    text = text or ''
    terms = set(word.lower() for word in re.findall(r'[A-Za-z][A-Za-z0-9_-]{2,}', text))
    for sequence in re.findall(r'[一-龥]{2,}', text):
        if len(sequence) <= 4 and sequence not in STOP_BIGRAMS:
            terms.add(sequence)
        for index in range(len(sequence) - 1):
            bigram = sequence[index:index + 2]
            if bigram not in STOP_BIGRAMS:
                terms.add(bigram)
    return terms


def _lexical_score(query_terms, doc_text):
    if not query_terms or not doc_text:
        return 0.0
    doc_terms = _terms(doc_text)
    if not doc_terms:
        return 0.0
    overlap = len(query_terms & doc_terms)
    return overlap / max(1, min(len(query_terms), 18))


def _record_hash(title, raw_content):
    return hashlib.sha256(f'{title or ""}\n{raw_content or ""}'.encode('utf-8')).hexdigest()


def _observed_date(created_at):
    return utc_to_local(created_at, fmt='%Y-%m-%d') or str(created_at or '')[:10]


def _row_to_record(row, force_include=False):
    parser = _AuthorHTMLParser()
    parser.feed(row['content'] or '')
    author_text, context_only = parser.texts()
    return {
        'id': row['id'],
        'title': row['title'],
        'content': row['content'],
        'text': author_text,
        'author_text': author_text,
        'context_only_text': context_only,
        'url': f"/post/{row['id']}",
        'created_at': row['created_at'],
        'observed_at': _observed_date(row['created_at']),
        'force_include': bool(force_include),
    }


def _query_raw_post(user_id, post_id, settings, longterm):
    conditions, params = build_companion_scope(user_id, settings, longterm=longterm, prefix='p.')
    conditions.extend(['p.id = ?', 'p.author_id = ?'])
    params.extend([post_id, user_id])
    with get_db_context() as conn:
        return conn.execute(
            f"SELECT p.* FROM posts p WHERE {' AND '.join(conditions)}", params,
        ).fetchone()


def get_longterm_post(user_id, post_id, settings=None):
    settings = settings or get_companion_settings(user_id)
    row = _query_raw_post(user_id, post_id, settings, longterm=True)
    return _row_to_record(row) if row else None


def _split_chunks(text, size=6000):
    paragraphs = (text or '').split('\n')
    chunks = []
    current = ''
    for paragraph in paragraphs:
        if not paragraph:
            continue
        while len(paragraph) > size:
            if current:
                chunks.append(current)
                current = ''
            chunks.append(paragraph[:size])
            paragraph = paragraph[size:]
        candidate = f'{current}\n{paragraph}'.strip() if current else paragraph
        if len(candidate) > size and current:
            chunks.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks or ([] if not text else [text[:size]])


def _obs_weight(kind, source_class):
    base = SOURCE_WEIGHTS.get(source_class, 0.7)
    if kind == 'explicit_value':
        return max(base, 0.65) if source_class != 'technical' else 0.45
    return max(0.1, base)


def process_observation_post(user_id, post_id, provider=None, schedule=True):
    """细读一篇记录；只从非引用、非代码的作者文本中提取观察。"""
    from backend.ai_services.companion import create_companion_provider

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
    )
    if expedite:
        with get_db_context() as conn:
            conn.execute(
                "UPDATE background_tasks SET run_after = datetime('now') WHERE kind = 'companion_consolidate' AND dedupe_key = ? AND status = 'pending'",
                (key,),
            )
    return task_id


def _similar_text(a, b):
    a, b = _norm(a), _norm(b)
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


def _is_suppressed(statement, suppressions):
    for old in suppressions:
        ratio = _similar_text(statement, old)
        threshold = 0.85 if len(statement) < 18 else 0.76
        if ratio >= threshold:
            return True
    return False


def _snippet_around(author_text, queries, max_chars=850):
    if len(author_text) <= max_chars:
        return author_text
    positions = []
    for query in queries:
        for term in sorted(_terms(query), key=len, reverse=True)[:12]:
            if len(term) < 2:
                continue
            pos = author_text.find(term)
            if pos >= 0:
                positions.append(pos)
    center = min(positions) if positions else len(author_text) // 2
    start = max(0, center - max_chars // 3)
    end = min(len(author_text), start + max_chars)
    if end - start < max_chars:
        start = max(0, end - max_chars)
    snippet = author_text[start:end].strip()
    return snippet


def _eligible_post_rows(user_id, settings, limit=2000):
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    params.append(limit)
    with get_db_context() as conn:
        return conn.execute(
            f"SELECT p.id, p.title, p.content, p.created_at FROM posts p WHERE {' AND '.join(conditions)} ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
            params,
        ).fetchall()


def retrieve_evidence_candidates(user_id, positive_queries, counter_queries, settings,
                                limit=12):
    """语义与关键词召回后按时间分桶、按日期去重抽样；不自动拿最近文章凑数。"""
    queries = [q for q in list(positive_queries or [])[:3] + list(counter_queries or [])[:3] if q]
    rows = _eligible_post_rows(user_id, settings, limit=2000)
    if not rows or not queries:
        return []
    row_by_id = {row['id']: row for row in rows}

    semantic_scores = {}
    try:
        from backend.ai_services.embeddings import embed_text, get_embedding_config
        from backend.models.embeddings import search_similar
        config = get_embedding_config(user_id)
        if config and config.get('enabled') and config.get('api_key'):
            vector = embed_text('；'.join(queries[:4])[:2000], config)
            for _type, pid, score in search_similar(vector, top_k=60, source_types=['post']):
                if pid in row_by_id and score > 0:
                    semantic_scores[pid] = float(score)
    except Exception as exc:
        logger.info('深度证据语义召回不可用，使用关键词召回: %s', exc)

    rough = []
    for row in rows:
        plain = strip_html_tags(row['content'])
        scoring_text = f"{row['title'] or ''}\n{plain}"
        p_score = max((_lexical_score(_terms(q), scoring_text) for q in positive_queries if q), default=0)
        c_score = max((_lexical_score(_terms(q), scoring_text) for q in counter_queries if q), default=0)
        score = max(p_score, c_score) + semantic_scores.get(row['id'], 0) * 1.8
        if score > 0:
            rough.append((score, row))
    rough.sort(key=lambda item: (item[0], item[1]['id']), reverse=True)

    candidates = {}
    for _score, row in rough[:100]:
        record = _row_to_record(row)
        snippet = _snippet_around(record['author_text'], queries, 850)
        if not snippet:
            continue
        scoring_text = f"{record['title'] or ''}\n{record['author_text']}"
        p_score = max((_lexical_score(_terms(q), scoring_text) for q in positive_queries if q), default=0)
        c_score = max((_lexical_score(_terms(q), scoring_text) for q in counter_queries if q), default=0)
        candidates[row['id']] = {
            'id': row['id'],
            'title': row['title'],
            'observed_at': record['observed_at'],
            'author_text': record['author_text'],
            'snippet': snippet,
            'p_score': p_score + semantic_scores.get(row['id'], 0),
            'c_score': c_score + semantic_scores.get(row['id'], 0) * 0.6,
            'score': p_score + c_score + semantic_scores.get(row['id'], 0),
        }

    def select_half(score_key, count):
        ordered = sorted(candidates.values(), key=lambda item: (item[score_key], item['id']), reverse=True)
        ordered = [item for item in ordered if item[score_key] > 0]
        if not ordered:
            return []
        today = local_now().date()
        buckets = {0: [], 1: [], 2: []}
        for item in ordered:
            try:
                from datetime import date
                age = (today - date.fromisoformat(item['observed_at'])).days
            except ValueError:
                age = 0
            buckets[0 if age <= 90 else 1 if age <= 365 else 2].append(item)
        selected, used_dates = [], {}
        day_counts = {}
        # 先轮询不同时间段，避免所有证据都来自最近一周。
        for round_index in range(len(ordered)):
            progressed = False
            for bucket_id in (0, 1, 2):
                bucket = buckets[bucket_id]
                while bucket and (day_counts.get(bucket[0]['observed_at'], 0) >= 2 or bucket[0]['id'] in used_dates):
                    bucket.pop(0)
                if bucket:
                    item = bucket.pop(0)
                    used_dates[item['id']] = True
                    day_counts[item['observed_at']] = day_counts.get(item['observed_at'], 0) + 1
                    selected.append(item)
                    progressed = True
                    if len(selected) >= count:
                        return selected
            if not progressed:
                break
        return selected

    half = max(2, limit // 2)
    chosen = select_half('p_score', limit if not counter_queries else half)
    chosen_ids = {item['id'] for item in chosen}
    if counter_queries:
        for item in sorted(candidates.values(), key=lambda item: (item['c_score'], item['id']), reverse=True):
            if len(chosen) >= limit:
                break
            if item['c_score'] > 0 and item['id'] not in chosen_ids:
                chosen.append(item)
                chosen_ids.add(item['id'])
    for item in chosen:
        item.pop('p_score', None)
        item.pop('c_score', None)
        item.pop('author_text', None)
    return chosen[:limit]


def consolidate_hypotheses(user_id, provider=None, max_reviews=6):
    """把新观察收敛成假设，再主动找反证并按确定性规则计算状态。"""
    from backend.ai_services.companion import create_companion_provider

    settings = get_companion_settings(user_id)
    if not settings.get('enabled'):
        raise UnderstandingScopeError('伴侣功能未开启')
    provider = provider or create_companion_provider(user_id)
    usage_results = []
    ensure_confirmed_memory_assertions(user_id)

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
    linked_obs_ids = {
        ev['observation_id'] for hyp in all_hyps
        if hyp['status'] not in ('outdated', 'rejected')
        for ev in hyp.get('evidence', []) if ev.get('observation_id') is not None
    }
    observations = [
        obs for obs in list_companion_observations(user_id, settings=settings, limit=1500)
        if obs['id'] not in linked_obs_ids
    ][:150]
    observations.sort(key=lambda item: (item['observed_at'], item['id']))
    active_hyps = [h for h in all_hyps if h['status'] in ('candidate', 'supported', 'confirmed', 'contested')][:60]
    assertions = list_companion_assertions_for_ai(user_id, settings, limit=60)

    queries_map = {}
    changed_ids = []
    if observations:
        updates, result = propose_hypothesis_updates(
            user_id, observations, active_hyps, assertions, provider=provider)
        usage_results.append(result)
        obs_map = {obs['id']: obs for obs in observations}
        suppressions = list_active_suppression_texts(user_id)
        for update in updates[:8]:
            if _is_suppressed(update['statement'], suppressions):
                continue
            hid = update['existing_id']
            if hid is not None:
                current = next((item for item in active_hyps if item['id'] == hid), None)
                if current and current['status'] != 'confirmed':
                    save_companion_hypothesis(user_id, {
                        'id': hid, **{key: update[key] for key in ('basis_kind', 'dimension', 'statement', 'scope_condition', 'horizon')},
                    })
            else:
                similar = next((item for item in active_hyps if _similar_text(item['statement'], update['statement']) > 0.84), None)
                if similar:
                    hid = similar['id']
                else:
                    hid = save_companion_hypothesis(user_id, update)
            queries_map[hid] = (update['support_queries'], update['counter_queries'])
            if hid not in changed_ids:
                changed_ids.append(hid)
            for obs_id in update['observation_ids']:
                obs = obs_map.get(obs_id)
                if not obs:
                    continue
                link_companion_hypothesis_evidence(
                    user_id, hid, obs['post_id'], obs['quote'], 'support',
                    situation=obs['situation'], weight=obs['weight'],
                    observed_at=obs['observed_at'], observation_id=obs['id'],
                )
            recalculate_companion_hypothesis(user_id, hid)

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
    }


def _record_deep_usage(user_id, action, usage, post_id=None):
    from backend.models import save_ai_tag_history
    ai_config = get_user_ai_config(user_id) or {}
    save_ai_tag_history(
        user_id=user_id, post_id=post_id, action=action,
        provider=ai_config.get('ai_provider'), model_used=usage.get('model'),
        tokens_used=usage.get('tokens_used', 0), input_tokens=usage.get('input_tokens', 0),
        output_tokens=usage.get('output_tokens', 0), cost=usage.get('cost'),
        currency=usage.get('currency', 'CNY'),
    )


def extract_chat_correction(message):
    message = (message or '').strip()
    if not message:
        return None
    match = CORRECTION_RE.search(message)
    if not match:
        return None
    start = max(0, match.start() - 20)
    end = min(len(message), match.start() + 420)
    piece = message[start:end].strip()
    return piece or None


def record_chat_correction(user_id, message, source='chat'):
    content = extract_chat_correction(message)
    if not content:
        return None
    for item in list_companion_user_assertions(user_id, active_only=True, limit=200):
        if item['content'] == content and item['source'] == source:
            return None
    return add_companion_user_assertion(
        user_id, content=content, kind='correction', source=source,
        reason_type='explicit_chat_correction',
    )


def _source_from_evidence(ev):
    return {
        'id': ev['post_id'],
        'title': ev.get('post_title') or '未命名记录',
        'url': ev.get('url') or f"/post/{ev['post_id']}",
        'created_at': ev.get('observed_at') or ev.get('post_created_at'),
    }


def build_assertion_and_hypothesis_context(user_id, query, settings, max_assertions=12, max_hyps=5):
    ensure_confirmed_memory_assertions(user_id)
    assertions = list_companion_assertions_for_ai(user_id, settings, limit=120)
    query_terms = _terms(query)
    generic_self = bool(re.search(r'我|自己|性格|模式|为什么|最近|价值观|选择', query or ''))

    def assertion_rank(item):
        text = item['content'] + ' ' + item.get('prompt_suppressed', '')
        return _lexical_score(query_terms, text) + (1.5 if item['kind'] == 'correction' and item['source'] in ('chat', 'post_chat') else 0)

    ranked_assertions = sorted(assertions, key=lambda item: (assertion_rank(item), item['id']), reverse=True)
    chosen_assertions = []
    for item in ranked_assertions:
        if len(chosen_assertions) >= max_assertions:
            break
        if assertion_rank(item) > 0.15 or (generic_self and len(chosen_assertions) < 3):
            chosen_assertions.append(item)
    chosen_assertions.sort(key=lambda item: item['id'])

    assertion_lines = []
    allowed_assertions = []
    for item in chosen_assertions:
        source_label = {
            'confirmed_memory': '你曾确认过的理解（非你的逐字原话）',
            'chat': '你在对话里明确说的原话',
            'post_chat': '你在某条记录对话中明确说的原话',
            'manual': '你主动写下的事实',
            'question': '你回答澄清问题时的原话',
            'feedback': '你针对一条理解给出的反馈',
        }.get(item['source'], '你明确给出的信息')
        line = f"断言 ID {item['id']}｜{source_label}：{item['content']}" if item['content'] else f"断言 ID {item['id']}｜{source_label}"
        if item.get('prompt_suppressed'):
            line += f"；你明确否定的旧说法是：“{item['prompt_suppressed']}”（不得原样重述）"
        assertion_lines.append('- ' + line)
        allowed_assertions.append(item['id'])

    hyps = list_companion_hypotheses(
        user_id, statuses=['supported', 'confirmed', 'contested'], limit=150, settings=settings)
    # current 状态的旧证据超过 45 天就不再自动带入。
    from datetime import timedelta
    cutoff = (local_now().date() - timedelta(days=45)).isoformat()

    def hyp_score(item):
        if item['horizon'] == 'current' and (item.get('last_observed_at') or '') < cutoff:
            return -1
        score = _lexical_score(query_terms, item['statement'] + ' ' + item['scope_condition'])
        if item['status'] == 'contested' and score > 0:
            score += 0.2
        return score

    scored_hyps = sorted(hyps, key=lambda item: (hyp_score(item), item['updated_at']), reverse=True)
    chosen_hyps = [item for item in scored_hyps if hyp_score(item) > 0.12][:max_hyps]
    if generic_self and len(chosen_hyps) < min(3, max_hyps):
        for item in scored_hyps:
            if hyp_score(item) < 0 or item in chosen_hyps:
                continue
            if item['status'] in ('confirmed', 'supported') or item['confidence_level'] == 'high':
                chosen_hyps.append(item)
            if len(chosen_hyps) >= min(3, max_hyps):
                break

    hyp_lines = []
    allowed_hyps = []
    hyp_sources = {}
    corpus_quotes = []
    extra_post_sources = {}
    for item in chosen_hyps:
        label = (
            '你已确认' if item['status'] == 'confirmed'
            else '多证据支持' if item['status'] == 'supported'
            else '存在争议（必须带条件和反例）'
        )
        basis = '作者明确自述类' if item['basis_kind'] == 'explicit' else '行为推断类'
        hyp_lines.append(
            f"假设 ID {item['id']}｜{label}｜{basis}｜置信 {item['confidence_level']}｜"
            f"独立天数 {item['independent_days']}｜适用条件：{item['scope_condition'] or '未限定'}\n"
            f"  表述：{item['statement']}"
        )
        support_evs = [ev for ev in item['evidence'] if ev['polarity'] == 'support'][:2]
        counter_evs = [ev for ev in item['evidence'] if ev['polarity'] == 'counter'][:2]
        for ev in support_evs:
            hyp_lines.append(f"  支持原文（记录 ID {ev['post_id']}，{ev['observed_at']}）：“{ev['quote']}”")
            extra_post_sources[ev['post_id']] = _source_from_evidence(ev)
        for ev in counter_evs:
            hyp_lines.append(f"  反例原文（记录 ID {ev['post_id']}，{ev['observed_at']}）：“{ev['quote']}”")
            extra_post_sources[ev['post_id']] = _source_from_evidence(ev)
        corpus_quotes.extend(ev['quote'] for ev in support_evs + counter_evs)
        allowed_hyps.append(item['id'])
        hyp_sources[item['id']] = [_source_from_evidence(ev) for ev in support_evs + counter_evs][:3]

    return {
        'assertions_text': '\n'.join(assertion_lines) or '（暂无用户明确断言）',
        'hypotheses_text': '\n'.join(hyp_lines) or '（暂无经过阈值验证的模式假设）',
        'allowed_assertion_ids': allowed_assertions,
        'allowed_hypothesis_ids': allowed_hyps,
        'extra_post_sources': extra_post_sources,
        'hyp_sources': hyp_sources,
        'corpus_quotes': corpus_quotes,
    }


def _decision_context_text(user_id):
    lines = []
    for item in list_companion_decisions_for_context(user_id, limit=6):
        line = f"- 情境：{item['situation'][:220]}｜选择：{item['final_choice']}｜理由：{item['choice_reason'][:180]}｜预期：{item['expected_outcome'][:160]}"
        if item.get('outcome'):
            line += f"｜实际：{item['outcome'][:260]}｜启发：{item.get('outcome_insight') or ''}"
        lines.append(line)
    return '\n'.join(lines) or '（暂无历史决策结果）'


def _prepare_conversation_summary(user_id, conversation_id, provider, usage_results):
    from backend.models import get_companion_conversation
    conversation = get_companion_conversation(user_id, conversation_id) or {}
    total, _max_id = count_companion_messages(conversation_id)
    until_id = conversation.get('summary_until_id') or 0
    if total < 36:
        return conversation.get('summary_text') or ''
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT * FROM companion_messages WHERE conversation_id = ? AND id > ? ORDER BY id LIMIT 40',
            (conversation_id, until_id),
        ).fetchall()
    if len(rows) < 16:
        return conversation.get('summary_text') or ''
    to_summarize = [dict(row) for row in rows[:-10]]
    summary, result = summarize_conversation_context(
        user_id, to_summarize, conversation.get('summary_text') or '', provider=provider)
    usage_results.append(result)
    update_companion_conversation_summary(conversation_id, user_id, summary, to_summarize[-1]['id'])
    return summary


def build_deep_chat_sections(user_id, message, mode, settings, provider, post=None, prior_user_context=''):
    usage_results = []
    base = build_assertion_and_hypothesis_context(user_id, message, settings)
    from backend.services.companion_profile import get_profile_ai_context
    profile_text = get_profile_ai_context(user_id) or '（完整画像尚未生成或正在更新，优先看下面的证据）'

    evidence_items = []
    if post is not None:
        # 当前记录可以全文讨论，即使它被排除在长期画像之外。
        author_text = post.get('author_text') or post.get('text') or ''
        evidence_items.append({
            'post_id': post['id'], 'title': post['title'],
            'created_at': post.get('observed_at') or post.get('created_at', '')[:10],
            'excerpt': author_text[:30000], 'url': post['url'], 'is_current_post': True,
        })
    else:
        simple_chat = mode == 'chat' and len(message.strip()) < 14 and not re.search(r'以前|过去|为什么|总是|模式|觉得我|了解我', message)
        if not simple_chat:
            search_text = f'{prior_user_context}\n{message}' if prior_user_context else message
            queries = [search_text]
            positive_terms = ' '.join(term for term in sorted(_terms(search_text), key=len, reverse=True)[:10])
            if positive_terms and positive_terms not in search_text:
                queries.append(positive_terms)
            candidates = retrieve_evidence_candidates(user_id, queries, [], settings, limit=14)
            rerank_question = (
                f'对话里刚在谈的背景（用来理解指代）：{prior_user_context}\n当前问题：{message}'
                if prior_user_context else message
            )
            selected, result = select_question_evidence(
                user_id, rerank_question, candidates, mode=mode, provider=provider)
            usage_results.append(result)
            candidate_map = {item['id']: item for item in candidates}
            for item in selected:
                candidate = candidate_map.get(item['post_id'])
                if not candidate:
                    continue
                excerpt = _norm(item['excerpt'])
                if not excerpt or excerpt not in _norm(candidate['snippet']):
                    continue
                evidence_items.append({
                    'post_id': candidate['id'], 'title': candidate['title'],
                    'created_at': candidate['observed_at'], 'excerpt': excerpt,
                    'url': f"/post/{candidate['id']}", 'is_current_post': False,
                })

    evidence_lines = '\n\n'.join(
        f"记录 ID {item['post_id']}｜{item['title'] or '未命名记录'}｜{item['created_at']}\n{item['excerpt']}"
        for item in evidence_items
    ) or '（本次没有选出足够相关的历史原文；不要补造过去）'
    sources_by_post = {item['post_id']: {
        'id': item['post_id'], 'title': item['title'], 'url': item['url'], 'created_at': item['created_at'],
    } for item in evidence_items}
    sources_by_post.update(base['extra_post_sources'])

    section_text = f"""<user_assertions>
{base['assertions_text']}
</user_assertions>

<hypotheses>
{base['hypotheses_text']}
</hypotheses>

<self_portrait_background>
{profile_text}
</self_portrait_background>

<related_evidence>
{evidence_lines}
</related_evidence>

<decision_history>
{_decision_context_text(user_id)}
</decision_history>
"""
    allowed_post_ids = [item['post_id'] for item in evidence_items]
    if not post:
        allowed_post_ids = list(dict.fromkeys(allowed_post_ids + list(base['extra_post_sources'].keys())))
    corpus_parts = [item['excerpt'] for item in evidence_items]
    corpus_parts.extend(base['corpus_quotes'])
    corpus_parts.append(base['assertions_text'])
    source_corpus = '\n'.join(corpus_parts)
    return {
        'text': section_text,
        'source_corpus': source_corpus,
        'allowed_post_ids': allowed_post_ids,
        'allowed_hypothesis_ids': base['allowed_hypothesis_ids'],
        'allowed_assertion_ids': base['allowed_assertion_ids'],
        'sources_by_post': sources_by_post,
        'hyp_sources': base['hyp_sources'],
        'usage_results': usage_results,
    }


def run_deep_chat(user_id, message, mode='understand', provider=None, post=None,
                  compact=False, conversation_id=None):
    from backend.models import get_or_create_conversation, get_or_create_general_conversation

    if not get_companion_settings(user_id)['enabled']:
        raise UnderstandingScopeError('请先在伴侣设置中开启功能')
    message = (message or '').strip()
    if len(message) > 4000:
        raise ValueError('这条消息不能超过 4000 字')
    if not post and not message:
        raise ValueError('请先写下想聊的内容')

    if post is not None:
        conversation = get_or_create_conversation(user_id, post['id'], f"关于《{post['title'] or '未命名记录'}》的对话")
    else:
        conversation = get_or_create_general_conversation(user_id)
    conversation_id = conversation_id or conversation['id']

    if not message:
        history = list_companion_messages(conversation_id, limit=20)
        if history or post is None:
            return {
                'conversation_id': conversation_id,
                'answer': next((m['content'] for m in reversed(history) if m['role'] == 'assistant'), ''),
                'messages': history, 'sources': [], 'existing': bool(history),
                'assertion_saved': None,
            }

    saved_assertion = record_chat_correction(
        user_id, message, source='post_chat' if post is not None else 'chat') if message else None
    if saved_assertion and not get_active_companion_understanding_run(user_id):
        try:
            from backend.services.companion_profile import mark_profile_pipeline_pending
            from backend.services.task_queue import enqueue
            mark_profile_pipeline_pending(user_id)
            enqueue(
                'companion_profile', {'user_id': user_id},
                dedupe_key=f'companion-profile:{user_id}', delay_seconds=20,
            )
        except Exception:
            logger.info('聊天纠正已立即生效，画像稍后手动或随新观察更新')
    usage_results = []
    summary = _prepare_conversation_summary(user_id, conversation_id, provider, usage_results)
    history = list_companion_messages(conversation_id, limit=20)
    prior_user_messages = [item['content'] for item in history if item['role'] == 'user'][-2:]
    sections = build_deep_chat_sections(
        user_id, message, mode, get_companion_settings(user_id), provider, post=post,
        prior_user_context='\n'.join(prior_user_messages),
    )
    usage_results.extend(sections.pop('usage_results'))
    history_text = '\n'.join(
        f"{'我' if item['role'] == 'user' else '伴侣'}：{item['content']}" for item in history[-20:]
    ) or '（这次刚开始聊）'
    if summary:
        history_text = f"<earlier_conversation_summary>\n{summary}\n</earlier_conversation_summary>\n" + history_text
    sections['text'] += f"\n<conversation_history>\n{history_text}\n</conversation_history>\n"

    payload, answer_usage = generate_deep_chat_response(
        user_id, sections, mode=mode, compact=compact, provider=provider)
    usage_results.append(answer_usage)
    total_usage = merge_usage(usage_results)

    sources_by_post = sections['sources_by_post']
    used_post_ids = [pid for pid in payload['used_post_ids'] if not (post and pid == post['id'])]
    sources = []
    for pid in used_post_ids:
        if pid in sources_by_post and all(s['id'] != pid for s in sources):
            sources.append(sources_by_post[pid])
    for hid in payload.get('used_hypothesis_ids', []):
        for source in sections['hyp_sources'].get(hid, []):
            if all(s['id'] != source['id'] for s in sources):
                sources.append(source)

    from backend.models import add_companion_message
    if message:
        add_companion_message(conversation_id, 'user', message)
    add_companion_message(conversation_id, 'assistant', payload['reply'], sources=sources)
    _record_deep_usage(user_id, 'companion_deep_chat', total_usage, post_id=post['id'] if post else None)

    messages = list_companion_messages(conversation_id, limit=20 if compact else 100)
    return {
        'conversation_id': conversation_id,
        'answer': payload['reply'],
        'sources': sources,
        'messages': messages,
        'existing': False,
        'assertion_saved': ({'id': saved_assertion['id'], 'content': saved_assertion['content']} if saved_assertion else None),
        'used_assertion_ids': payload.get('used_assertion_ids', []),
        'used_hypothesis_ids': payload.get('used_hypothesis_ids', []),
        'uncertainties': payload.get('uncertainties', []),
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
    from backend.services.companion_profile import request_profile_update
    try:
        request_profile_update(user_id)
    except Exception:
        logger.info('假设反馈后画像已标记待更新，稍后自动归纳')
    return assertion


def submit_hypothesis_correction_to_queue(user_id):
    schedule_consolidation(user_id, delay_seconds=30, expedite=False)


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
    from backend.services.companion_profile import mark_profile_pipeline_pending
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
    enqueue('companion_backfill_batch', {'run_id': run['id']}, dedupe_key=None)
    return run, True


def process_backfill_batch(run_id, batch_size=5):
    from backend.services.task_queue import enqueue
    from backend.ai_services.companion import create_companion_provider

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
    enqueue('companion_backfill_batch', {'run_id': run_id}, dedupe_key=None)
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
