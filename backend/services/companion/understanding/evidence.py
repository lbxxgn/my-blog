"""从作者原文建立证据观察与反证假设，并据此组装对话和画像上下文。 - evidence"""

from difflib import SequenceMatcher
import hashlib
from html.parser import HTMLParser
import logging
import re
from backend.models import (
    get_db_context,
    get_companion_settings,
    build_companion_scope,
)
from backend.utils.text import strip_html_tags
from backend.utils.timezone import utc_to_local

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


def _eligible_post_rows(user_id, settings, limit=2000, queries=None):
    """默认扫描最近窗口；若历史库超过窗口，再用核心词 LIKE 补召窗口之外的旧文章。"""
    recent_limit = min(max(int(limit), 100), 1600)
    conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
    params.append(recent_limit)
    with get_db_context() as conn:
        rows = list(conn.execute(
            f"SELECT p.id, p.title, p.content, p.created_at FROM posts p WHERE {' AND '.join(conditions)} ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
            params,
        ).fetchall())
        if len(rows) < recent_limit or not queries:
            return rows
        cutoff_created = rows[-1]['created_at']
        terms = sorted(
            {t for q in queries for t in _terms(q) if len(t) >= 2 and t not in STOP_BIGRAMS},
            key=len, reverse=True,
        )[:6]
        if not terms or not cutoff_created:
            return rows
        like_conditions = []
        like_params = []
        for term in terms:
            like_conditions.append('(p.title LIKE ? OR p.content LIKE ?)')
            like_params.extend((f'%{term}%', f'%{term}%'))
        extra_conditions = conditions + [
            'p.created_at < ?',
            f"({' OR '.join(like_conditions)})",
        ]
        extra_params = list(params[:-1]) + [cutoff_created] + like_params + [800]
        older = conn.execute(
            f"SELECT p.id, p.title, p.content, p.created_at FROM posts p WHERE {' AND '.join(extra_conditions)} ORDER BY p.created_at DESC, p.id DESC LIMIT ?",
            extra_params,
        ).fetchall()
    seen = {row['id'] for row in rows}
    merged = list(rows)
    for row in older:
        if row['id'] not in seen:
            seen.add(row['id'])
            merged.append(row)
    return merged


def retrieve_evidence_candidates(user_id, positive_queries, counter_queries, settings,
                                limit=12):
    """语义与关键词召回后按时间分桶、按日期去重抽样；不自动拿最近文章凑数。"""
    queries = [q for q in list(positive_queries or [])[:5] + list(counter_queries or [])[:4] if q]
    rows = _eligible_post_rows(user_id, settings, limit=2000, queries=queries)
    if not rows or not queries:
        return []
    row_by_id = {row['id']: row for row in rows}

    semantic_scores = {}
    try:
        from backend.ai_services.embeddings import embed_query_text, get_embedding_config
        from backend.models.embeddings import search_similar
        config = get_embedding_config(user_id)
        if config and config.get('enabled') and config.get('api_key'):
            vector = embed_query_text('；'.join(queries[:4])[:2000], config)
            for _type, pid, score in search_similar(
                    vector, top_k=60, source_types=['post'], model=config.get('model')):
                if score > 0:
                    semantic_scores[pid] = float(score)
    except Exception as exc:
        logger.info('深度证据语义召回不可用，使用关键词召回: %s', exc)

    missing_ids = [pid for pid in semantic_scores if pid not in row_by_id]
    if missing_ids:
        extra_cond, extra_params = build_companion_scope(
            user_id, settings, longterm=True, prefix='p.')
        placeholders = ', '.join('?' for _ in missing_ids)
        try:
            with get_db_context() as conn:
                extra_rows = conn.execute(
                    f"SELECT p.id, p.title, p.content, p.created_at FROM posts p "
                    f"WHERE {' AND '.join(extra_cond)} AND p.id IN ({placeholders})",
                    [*extra_params, *missing_ids],
                ).fetchall()
            for row in extra_rows:
                if row['id'] not in row_by_id:
                    rows.append(row)
                    row_by_id[row['id']] = row
        except Exception as exc:
            logger.info('向量窗口外命中补读跳过: %s', exc)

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
        # 优先相关度，保留“同一天最多 2 条”的多样性，不再跨时间桶轮询硬捞旧记录。
        selected, day_counts = [], {}
        for item in ordered:
            day = item['observed_at']
            if day_counts.get(day, 0) >= 2:
                continue
            selected.append(item)
            day_counts[day] = day_counts.get(day, 0) + 1
            if len(selected) >= count:
                break
        # 候选高度集中在同一天导致没凑够时，用剩余高分候选补足名额
        if len(selected) < count:
            chosen_ids = {item['id'] for item in selected}
            for item in ordered:
                if item['id'] in chosen_ids:
                    continue
                selected.append(item)
                chosen_ids.add(item['id'])
                if len(selected) >= count:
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
