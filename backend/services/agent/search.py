"""统一检索与只读查询网关：FTS5 trigram + 词法覆盖 + 向量 RRF，回表时按各业务权限过滤。"""

import html as _html
import logging
import re
from datetime import datetime, timedelta
from functools import lru_cache

from backend.models import (
    build_companion_scope,
    get_companion_settings,
    get_user_by_id,
    post_listing_visibility,
)
from backend.services.agent.notes import list_unified_notes
from backend.models.db import get_db_context
from backend.utils.timezone import DEFAULT_FMT, local_to_utc, utc_to_local
from backend.utils.text import strip_html_tags

logger = logging.getLogger(__name__)

LEGACY_ROWID_MIN = 100_000_000

ALL_SCOPES = ('blog', 'note', 'knowledge')

_STOP_BIGRAMS = {
    '我们', '什么', '一个', '觉得', '可以', '因为', '就是', '自己', '没有', '这个',
    '他们', '时候', '现在', '还是', '知道', '如果', '所以', '但是', '真的', '比较',
    '一些', '事情', '有点', '记录', '内容', '今天', '最近', '怎么', '为什么',
}


def _valid_date(value):
    if not value:
        return None
    text = str(value).strip()[:10]
    datetime.strptime(text, '%Y-%m-%d')
    return text


def _date_bounds_utc(start_date=None, end_date=None):
    start_utc = end_utc = None
    if start_date:
        start_utc = local_to_utc(datetime.strptime(start_date, '%Y-%m-%d')).strftime(DEFAULT_FMT)
    if end_date:
        end_utc = local_to_utc(datetime.strptime(end_date, '%Y-%m-%d') + timedelta(days=1)).strftime(DEFAULT_FMT)
    return start_utc, end_utc


def _viewer_role(user_id):
    user = get_user_by_id(user_id) if user_id else None
    return user.get('role') if user else None


_FTS_MODE_CACHE = {'mode': None, 'ts': 0.0}


def _get_agent_fts_mode():
    """读取 agent_search_fts 实际使用的分词模式：trigram / unicode61 / none（30s 缓存）。"""
    import time
    now = time.monotonic()
    if _FTS_MODE_CACHE['mode'] is not None and now - _FTS_MODE_CACHE['ts'] < 30:
        return _FTS_MODE_CACHE['mode']
    try:
        with get_db_context() as conn:
            row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='agent_search_fts'"
            ).fetchone()
        if not row:
            mode = 'none'
        elif 'trigram' in (row['sql'] or ''):
            mode = 'trigram'
        else:
            mode = 'unicode61'
    except Exception:
        mode = 'none'
    _FTS_MODE_CACHE['mode'] = mode
    _FTS_MODE_CACHE['ts'] = now
    return mode


def _spread_select(items, n):
    """从有序列表里均匀抽样 n 个（长查询时兼顾首尾，而不是只取开头几个词）。"""
    if len(items) <= n:
        return list(items)
    out = []
    for i in range(n):
        item = items[int(i * len(items) / n)]
        if item not in out:
            out.append(item)
    for item in items:
        if len(out) >= n:
            break
        if item not in out:
            out.append(item)
    return out


def _query_terms(query):
    text = str(query or '')
    latin = []
    for w in re.findall(r'[A-Za-z][A-Za-z0-9_.+-]{1,}', text):
        wl = w.lower()
        if wl not in latin:
            latin.append(wl)
    cjk_full = []
    cjk_bigrams = []
    for seq in re.findall(r'[一-龥]{2,}', text):
        if len(seq) <= 4 and seq not in cjk_full and seq not in _STOP_BIGRAMS:
            cjk_full.append(seq)
        # 所有中文串都做滑窗 bigram，供降级模式的 LIKE 子串召回使用
        limit_len = len(seq) if len(seq) <= 40 else 40
        for i in range(limit_len - 1):
            bg = seq[i:i + 2]
            if bg not in _STOP_BIGRAMS and bg not in cjk_bigrams:
                cjk_bigrams.append(bg)

    # FTS trigram 词项需 >=3 字符；长中文串切 3 字窗口做 OR 召回
    fts_terms = []
    for seq in re.findall(r'[一-龥]{2,}', text):
        if len(seq) < 3:
            continue
        if len(seq) <= 5:
            cand = [seq]
        else:
            cand = []
            step = 3
            i = 0
            while i + 3 <= min(len(seq), 24):
                cand.append(seq[i:i + 3])
                i += step
            if not cand:
                cand = [seq[:3]]
        for t in cand:
            if t not in fts_terms:
                fts_terms.append(t)
    for w in latin:
        if len(w) >= 3 and w not in fts_terms:
            fts_terms.append(w)

    # LIKE 模式优先用 2 字 bigram（子串匹配最不容易漏），短词和拉丁词补充
    like_terms = []
    for t in _spread_select(cjk_bigrams, 8) + cjk_full[:4] + latin[:6]:
        if t and t not in like_terms and t not in _STOP_BIGRAMS:
            like_terms.append(t)
    return fts_terms[:16], like_terms[:14]


def _rowid_to_ref(rowid):
    rid = int(rowid)
    if rid >= LEGACY_ROWID_MIN:
        return None
    return ('post', rid)


def _fts_candidate_refs(query, fts_terms, limit=80):
    mode = _get_agent_fts_mode()
    if mode == 'none':
        return []
    text = str(query or '')
    if mode == 'trigram':
        raw_terms = fts_terms
        min_len = 3
    else:
        # unicode61 只对完整拉丁单词做 MATCH 才有意义；中文召回交给 bigram LIKE 通道
        raw_terms = re.findall(r'[A-Za-z][A-Za-z0-9_.+-]{1,}', text) + re.findall(r'[一-龥]{2,10}', text)[:8]
        min_len = 2
    safe_terms = []
    for t in raw_terms:
        cleaned = str(t).replace('"', '').strip()
        if len(cleaned) >= min_len and cleaned not in safe_terms:
            safe_terms.append(cleaned)
    safe_terms = safe_terms[:16]
    if not safe_terms:
        return []
    match_query = ' OR '.join(f'"{t}"' for t in safe_terms)
    try:
        with get_db_context() as conn:
            rows = conn.execute(
                'SELECT rowid, bm25(agent_search_fts) AS bm FROM agent_search_fts '
                'WHERE agent_search_fts MATCH ? ORDER BY bm ASC LIMIT ?',
                (match_query, limit),
            ).fetchall()
        return [ref for ref in (_rowid_to_ref(r['rowid']) for r in rows) if ref is not None]
    except Exception as exc:
        logger.info('agent_search_fts(%s) 检索跳过: %s', mode, exc)
        _FTS_MODE_CACHE['ts'] = 0.0
        return []


def _like_candidate_refs(user_id, like_terms, scopes=ALL_SCOPES, per_source=50, strict_query=None):
    from backend.utils.text import escape_like
    terms = [t for t in like_terms if len(t) >= (1 if strict_query else 2)][:10]
    if strict_query and not terms:
        q_text = str(strict_query).strip()
        terms = [s for s in _strict_query_segments(q_text) if len(s) >= 1][:10] or ([q_text[:20]] if q_text else [])
    if not terms:
        return []
    refs = []
    priority = []
    patterns = [f'%{escape_like(t)}%' for t in terms]
    try:
        with get_db_context() as conn:
            allowed_types = []
            if 'blog' in scopes or 'note' in scopes:
                allowed_types.append('blog')
            if 'knowledge' in scopes:
                allowed_types.append('knowledge')
            if allowed_types and strict_query:
                q_clean = str(strict_query).strip()
                ph_types = ','.join('?' for _ in allowed_types)
                owner_clause = 'author_id = ? AND ' if user_id else ''
                owner_params = [user_id] if user_id else []
                pat_full = f'%{escape_like(q_clean)}%'
                prows = conn.execute(
                    f'SELECT id FROM posts WHERE {owner_clause}deleted_at IS NULL AND post_type IN ({ph_types}) '
                    "AND (title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\') "
                    'ORDER BY created_at DESC LIMIT ?',
                    [*owner_params, *allowed_types, pat_full, pat_full, per_source],
                ).fetchall()
                priority.extend(('post', r['id']) for r in prows)
                segs = [s for s in _strict_query_segments(q_clean) if s != q_clean.lower()][:4]
                if len(segs) >= 2:
                    seg_conds = ' AND '.join(
                        "(title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')" for _ in segs
                    )
                    seg_params = []
                    for s in segs:
                        sp = f'%{escape_like(s)}%'
                        seg_params.extend([sp, sp])
                    srows = conn.execute(
                        f'SELECT id FROM posts WHERE {owner_clause}deleted_at IS NULL AND post_type IN ({ph_types}) '
                        f'AND ({seg_conds}) ORDER BY created_at DESC LIMIT ?',
                        [*owner_params, *allowed_types, *seg_params, per_source],
                    ).fetchall()
                    priority.extend(('post', r['id']) for r in srows)

            if allowed_types:
                conds = ' OR '.join("(title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')" for _ in terms)
                params = []
                for p in patterns:
                    params.extend([p, p])
                ph_types = ','.join('?' for _ in allowed_types)
                owner_clause = 'author_id = ? AND ' if user_id else ''
                owner_params = [user_id] if user_id else []
                rows = conn.execute(
                    f'SELECT id FROM posts WHERE {owner_clause}deleted_at IS NULL AND post_type IN ({ph_types}) '
                    f'AND ({conds}) ORDER BY created_at DESC LIMIT ?',
                    [*owner_params, *allowed_types, *params, per_source * 2],
                ).fetchall()
                refs.extend(('post', r['id']) for r in rows)

            if not user_id:
                return list(dict.fromkeys(priority + refs))
    except Exception as exc:
        logger.info('LIKE 兜底召回跳过: %s', exc)
    seen = set()
    result = []
    for ref in (priority + refs):
        if ref not in seen:
            seen.add(ref)
            result.append(ref)
    return result


# 正文清洗正则：属性值里可能包含 '>'（如 title="a > b"），统一用引号感知的标签模式。
_TAG_ATTR = r'(?:[^>"\']+|"[^"]*"|\'[^\']*\')*'
_AUTHOR_BLOCK_TAGS = re.compile(
    r'</?(?:address|article|aside|blockquote|br|caption|center|dd|details|div|dl|dt|'
    r'figcaption|figure|footer|form|h[1-6]|header|hgroup|hr|li|main|nav|ol|p|pre|'
    r'section|summary|table|tbody|td|tfoot|th|thead|tr|ul)\b' + _TAG_ATTR + r'>',
    re.IGNORECASE,
)
_AUTHOR_STRIP_BLOCKS = re.compile(
    r'<(script|style|blockquote|pre|code)\b' + _TAG_ATTR + r'>.*?</\1\s*>',
    re.IGNORECASE | re.DOTALL,
)
_AUTHOR_ANY_TAG = re.compile(r'<' + _TAG_ATTR + r'>')
_AUTHOR_UNSAFE_MARKUP = re.compile(r'<(?:!--|!\[CDATA|!DOCTYPE)', re.IGNORECASE)
_AUTHOR_BLOCK_TOKEN = re.compile(r'<(/?)(script|style|blockquote|pre|code)\b', re.IGNORECASE)
_AUTHOR_SPACES = re.compile(r'[ \t\f\v]+')


def _author_blocks_balanced(text):
    opens = {}
    for closing, tag in _AUTHOR_BLOCK_TOKEN.findall(text):
        tag = tag.lower()
        opens[tag] = opens.get(tag, 0) + (-1 if closing else 1)
    return all(count == 0 for count in opens.values())


@lru_cache(maxsize=1024)
def _fast_author_text(content):
    """正则快速提取「作者正文」（排除 blockquote / pre / code / script / style）。

    结构与 HTMLParser 版本保持一致（块级标签补换行、压缩每行空白、丢弃空行）；
    遇到注释、未配对块级标签等不规整标记时返回 None，交由 HTMLParser 精确兜底。
    """
    if not content:
        return ''
    if _AUTHOR_UNSAFE_MARKUP.search(content) or not _author_blocks_balanced(content):
        return None
    text = content
    for _ in range(3):
        stripped = _AUTHOR_STRIP_BLOCKS.sub(
            lambda m: '\n' if m.group(1).lower() == 'blockquote' else '', text
        )
        if stripped == text:
            break
        text = stripped
    text = _AUTHOR_BLOCK_TAGS.sub('\n', text)
    text = _AUTHOR_ANY_TAG.sub('', text)
    text = _html.unescape(text).replace('\r', '')
    lines = []
    for line in text.split('\n'):
        cleaned = _AUTHOR_SPACES.sub(' ', line).strip()
        if cleaned:
            lines.append(cleaned)
    return '\n'.join(lines)


def _author_plain(row):
    content = row.get('content') or ''
    fast = _fast_author_text(content)
    if fast is not None:
        return fast or strip_html_tags(content)
    from backend.services.companion.understanding.evidence import _AuthorHTMLParser
    parser = _AuthorHTMLParser()
    parser.feed(content)
    author_text, _ = parser.texts()
    return author_text or strip_html_tags(content)


def _post_url(post_type, pid):
    return f'/knowledge/doc/{pid}' if post_type == 'knowledge' else f'/post/{pid}'


def _doc_allowed(row, viewer_id, viewer_role):
    if row.get('post_type') == 'knowledge':
        if viewer_role in ('admin', 'editor'):
            return True
        if not row.get('is_published'):
            return viewer_id is not None and row.get('author_id') == viewer_id
        return True
    return True


def _post_to_item(row, user_id, viewer_role, query_terms):
    post = dict(row)
    visibility = post_listing_visibility(post, user_id=user_id, role=viewer_role)
    if visibility == 'hidden':
        return None
    post_type = post.get('post_type') or 'blog'
    scope_key = 'knowledge' if post_type == 'knowledge' else ('note' if (post.get('type') == 'note') else 'blog')
    item = {
        'id': post['id'],
        'source_type': scope_key,
        'type': post.get('type') or 'post',
        'post_type': post_type,
        'category_name': post.get('category_name') or '',
        'created_at': post.get('created_at') or '',
        'title': post.get('title') or '未命名记录',
        'date': utc_to_local(post.get('created_at'), fmt='%Y-%m-%d') or str(post.get('created_at') or '')[:10],
        'url': _post_url(post_type, post['id']),
        'snippet': '',
        'access_limited': visibility != 'full',
    }
    if visibility == 'full':
        clean = _author_plain(post)
        item['snippet'] = clean[:450] if clean else ''
        item['_clean'] = clean
    else:
        item['_clean'] = post.get('title') or ''
    return item








def _hydrate_refs(refs, user_id, scopes, start_date, end_date, viewer_role, companion_scope=True, include_private_notes=False, tag=None,
                  published_only=False, exclude_notes=False, own_only=False):
    """按 scopes 与权限批量回表加载候选；只返回允许访问的结果。"""
    if not refs:
        return {}
    post_ids = sorted({rid for kind, rid in refs if kind == 'post'})
    want_note = 'note' in scopes
    want_blog = 'blog' in scopes
    want_knowledge = 'knowledge' in scopes
    tag_text = str(tag or '').strip()[:40]

    start_utc, end_utc = _date_bounds_utc(start_date, end_date)
    items = {}
    with get_db_context() as conn:
        if post_ids:
            ph_ids = ','.join('?' for _ in post_ids)
            conditions = []
            params = []

            def _add(cond, *vals):
                conditions.append(cond)
                params.extend(vals)

            _add('p.deleted_at IS NULL')
            if published_only:
                _add('p.is_published = 1')
            if exclude_notes:
                _add("COALESCE(p.type, 'post') != 'note'")
            if own_only:
                _add('p.author_id = ?', user_id)
            if want_knowledge and (want_blog or want_note):
                _add('p.post_type IN (?, ?)', 'blog', 'knowledge')
            elif want_knowledge:
                _add("p.post_type = 'knowledge'")
            else:
                _add("p.post_type = 'blog'")

            if companion_scope and 'knowledge' not in scopes:
                settings = get_companion_settings(user_id)
                if include_private_notes:
                    _add('p.author_id = ?', user_id)
                    _add('NOT EXISTS (SELECT 1 FROM companion_excluded_posts cep WHERE cep.post_id = p.id AND cep.user_id = ?)', user_id)
                else:
                    # 严格尊重 include_private_notes=False：默认公开范围绝不返回私密文章或私密随记。
                    # 作者本人工具调用方（tools.py）显式传 include_private_notes=True 才能检索到私密随记。
                    scope_cond, scope_params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
                    conditions.extend(scope_cond)
                    params.extend(scope_params)

            if tag_text:
                _add(
                    "EXISTS (SELECT 1 FROM post_tags pt JOIN tags t ON t.id = pt.tag_id "
                    "WHERE pt.post_id = p.id AND t.name LIKE ?)",
                    f'%{tag_text}%',
                )
            if start_utc:
                _add('p.created_at >= ?', start_utc)
            if end_utc:
                _add('p.created_at < ?', end_utc)
            _add(f'p.id IN ({ph_ids})', *post_ids)
            rows = conn.execute(
                f"SELECT p.*, c.name AS category_name FROM posts p "
                f"LEFT JOIN categories c ON c.id = p.category_id WHERE {' AND '.join(conditions)}", params,
            ).fetchall()
            for row in rows:
                d = dict(row)
                item = _post_to_item(d, user_id, viewer_role, [])
                if not item or not _doc_allowed(d, user_id, viewer_role):
                    continue
                sk = item['source_type']
                ok_scope = (
                    (sk == 'note' and want_note)
                    or (sk == 'blog' and want_blog)
                    or (sk == 'knowledge' and want_knowledge)
                )
                if ok_scope:
                    items[('post', d['id'])] = item
    return items


def _tag_candidate_refs(user_id, tag, scopes, per_source=80):
    tag_text = str(tag or '').strip()[:40]
    if not tag_text or not user_id:
        return []
    post_types = []
    if 'blog' in scopes or 'note' in scopes:
        post_types.append('blog')
    if 'knowledge' in scopes:
        post_types.append('knowledge')
    if not post_types:
        return []
    ph = ','.join('?' for _ in post_types)
    from backend.utils.text import escape_like
    try:
        with get_db_context() as conn:
            rows = conn.execute(
                f'''SELECT DISTINCT p.id FROM posts p
                    JOIN post_tags pt ON pt.post_id = p.id
                    JOIN tags t ON t.id = pt.tag_id
                    WHERE p.author_id = ? AND p.deleted_at IS NULL AND p.post_type IN ({ph})
                      AND t.name LIKE ? ESCAPE '\\'
                    ORDER BY p.created_at DESC LIMIT ?''',
                (user_id, *post_types, f'%{escape_like(tag_text)}%', per_source),
            ).fetchall()
        return [('post', int(r['id'])) for r in rows]
    except Exception as exc:
        logger.info('标签候选查询跳过: %s', exc)
        return []


def _strict_query_segments(query):
    segs = [
        s.lower()
        for s in re.split(r'[\s，。！？、,.!?；;：:（）()【】\[\]《》〈〉「」“”‘’"\'…—~\-_/\\|]+', str(query or '').strip().lower())
        if s.strip()
    ]
    return [s for s in segs if len(s) >= 2 or s.isascii()]


def _matches_strict_keyword(query, item):
    """严格关键词命中判定（供博客搜索页/命令面板使用）：

    - 查询整串在标题或正文里出现（不区分大小写）直接命中；
    - 否则按空白/常见标点切成多个关键词段时，要求**每一段**都出现在标题或正文里，
      不允许只命中一个泛化 bigram 或仅靠向量相似度就把不含关键词的条目混进来。
    """
    q = str(query or '').strip().lower()
    if not q:
        return True
    title = str(item.get('title') or '').lower()
    body = str(item.get('_clean') if item.get('_clean') is not None else (item.get('snippet') or '')).lower()
    hay = title + '\n' + body
    if q in hay:
        return True
    segs = _strict_query_segments(q)
    if not segs:
        return q in hay
    return all(s in hay for s in segs)


def _lexical_coverage(like_terms, item):
    text = (item.get('title') or '') + '\n' + (item.get('_clean') or item.get('snippet') or '')
    low = text.lower()
    terms = [t for t in like_terms[:10] if t]
    if not terms:
        return 0.0
    hit = sum(1 for t in terms if t.lower() in low)
    return hit / max(1, min(len(terms), 5))


def _snippet_around_terms(text, like_terms, max_chars=450):
    if len(text) <= max_chars:
        return text
    positions = []
    low = text.lower()
    for t in like_terms:
        pos = low.find(t.lower()) if t else -1
        if pos >= 0:
            positions.append(pos)
    center = min(positions) if positions else 0
    start = max(0, center - max_chars // 4)
    end = min(len(text), start + max_chars)
    if end - start < max_chars:
        start = max(0, end - max_chars)
    snippet = text[start:end].strip()
    return ('…' if start > 0 else '') + snippet + ('…' if end < len(text) else '')


def _vector_search_refs(user_id, query, scopes, limit=60):
    try:
        from backend.ai_services.embeddings import embed_text, get_embedding_config
        from backend.models.embeddings import search_similar
        config = get_embedding_config(user_id)
        if not config or not config.get('enabled') or not config.get('api_key'):
            return []
        vector = embed_text(str(query or '')[:2000], config)
        type_map = {'blog': 'post', 'note': 'post', 'knowledge': 'doc'}
        emb_types = []
        for sc in scopes:
            t = type_map.get(sc)
            if t and t not in emb_types:
                emb_types.append(t)
        if not emb_types:
            return []
        matches = search_similar(
            vector, top_k=max(limit, 60), source_types=emb_types, model=config.get('model'))
        refs = []
        for emb_type, sid, score in matches:
            if score <= 0:
                continue
            if emb_type in ('post', 'doc'):
                ref = ('post', int(sid))
                if ref not in refs:
                    refs.append(ref)
        return refs
    except Exception as exc:
        logger.info('统一检索向量通道跳过: %s', exc)
        return []


def _search_ranked(user_id, query, scopes=None, start_date=None, end_date=None,
                   viewer_role=None, companion_scope=True, include_private_notes=False,
                   tag=None, max_results=200, published_only=False, exclude_notes=False, own_only=False,
                   strict_keyword=False):
    query = str(query or '').strip()
    tag_text = str(tag or '').strip()[:40]
    if not query and not tag_text:
        return [], []
    try:
        start_date = _valid_date(start_date)
        end_date = _valid_date(end_date)
    except ValueError:
        start_date = end_date = None
    clean_scopes = []
    for s in (scopes or ALL_SCOPES):
        if s == 'all':
            for item in ALL_SCOPES:
                if item not in clean_scopes:
                    clean_scopes.append(item)
        elif s in ALL_SCOPES and s not in clean_scopes:
            clean_scopes.append(s)
    if not clean_scopes:
        return [], []
    if viewer_role is None:
        viewer_role = _viewer_role(user_id)

    fts_terms, like_terms = _query_terms(query)
    fts_refs = _fts_candidate_refs(query, fts_terms, limit=200 if strict_keyword else 80) if query else []
    like_refs = _like_candidate_refs(
        user_id, like_terms, scopes=clean_scopes, per_source=120 if strict_keyword else 50,
        strict_query=query if strict_keyword else None,
    ) if (like_terms or (strict_keyword and query)) else []
    tag_refs = _tag_candidate_refs(user_id, tag_text, clean_scopes, per_source=80) if tag_text else []
    cand_refs = list(dict.fromkeys(fts_refs + like_refs + tag_refs))
    items = _hydrate_refs(cand_refs, user_id, clean_scopes, start_date, end_date, viewer_role,
                          companion_scope=companion_scope, include_private_notes=include_private_notes,
                          tag=tag_text or None, published_only=published_only,
                          exclude_notes=exclude_notes, own_only=own_only)
    if strict_keyword and query:
        items = {ref: it for ref, it in items.items() if _matches_strict_keyword(query, it)}

    kw_ranked = []
    fts_set = set(fts_refs)
    tag_set = set(tag_refs)
    q_low = query.lower() if query else ''
    for idx, ref in enumerate(cand_refs):
        item = items.get(ref)
        if not item:
            continue
        cov = _lexical_coverage(like_terms, item) if query else 0.0
        fts_bonus = 0.2 / (1 + idx) if ref in fts_set else 0.0
        tag_bonus = 0.35 if (ref in tag_set and tag_text) else 0.0
        exact_bonus = 0.0
        if strict_keyword and q_low:
            t_low = (item.get('title') or '').lower()
            body_low = (item.get('_clean') or item.get('snippet') or '').lower()
            if q_low in t_low:
                exact_bonus = 0.6
            elif q_low in body_low:
                exact_bonus = 0.25
        score = cov + fts_bonus + tag_bonus + exact_bonus
        if score > 0 or (tag_text and not query):
            kw_ranked.append((score, ref))
    kw_ranked.sort(key=lambda pair: pair[0], reverse=True)
    kw_refs = [ref for _s, ref in kw_ranked[:max(max_results, 60)]]

    vec_refs = _vector_search_refs(user_id, query, clean_scopes, limit=60) if (query and user_id) else []
    vec_hydrated = _hydrate_refs(
        [r for r in vec_refs if r not in items], user_id, clean_scopes, start_date,
        end_date, viewer_role, companion_scope=companion_scope,
        include_private_notes=include_private_notes, tag=tag_text or None,
        published_only=published_only, exclude_notes=exclude_notes, own_only=own_only) if (vec_refs and not strict_keyword) else {}
    items.update(vec_hydrated)
    vec_refs_valid = [r for r in vec_refs if r in items][:60]

    rrf = {}
    for rank, ref in enumerate(kw_refs):
        rrf[ref] = rrf.get(ref, 0.0) + 1.0 / (60 + rank + 1)
    for rank, ref in enumerate(vec_refs_valid):
        rrf[ref] = rrf.get(ref, 0.0) + 1.0 / (60 + rank + 1)
    if tag_text and not query:
        for rank, ref in enumerate(tag_refs[:max_results]):
            if ref in items:
                rrf[ref] = rrf.get(ref, 0.0) + 0.01 / (rank + 1)

    ordered = sorted(rrf.keys(), key=lambda r: rrf[r], reverse=True)[:max_results]
    results = []
    for ref in ordered:
        item = dict(items[ref])
        item['score'] = round(rrf[ref] * 100, 4)
        clean = item.pop('_clean', '') or item.get('snippet') or ''
        if not item.get('access_limited') and clean and query:
            item['snippet'] = _snippet_around_terms(clean, like_terms, 450)
        results.append(item)
    return results, clean_scopes


def search_records(user_id, query, scopes=None, start_date=None, end_date=None,
                   limit=8, viewer_role=None, companion_scope=True, include_private_notes=False, tag=None,
                   strict_keyword=False):
    """统一混合检索入口：关键词（FTS BM25 + LIKE）与向量 RRF 融合，支持 tag 过滤与 blog/note/knowledge 空间。

    所有候选在回表加载时按业务权限过滤；无命中返回 []（不拿最近记录凑数）。
    strict_keyword=True 时只返回标题/正文真实包含关键词（或所有分段关键词）的条目。
    """
    limit = min(max(int(limit or 8), 1), 50)
    results, _ = _search_ranked(
        user_id, query, scopes=scopes, start_date=start_date, end_date=end_date,
        viewer_role=viewer_role, companion_scope=companion_scope,
        include_private_notes=include_private_notes, tag=tag, max_results=limit,
        strict_keyword=strict_keyword,
    )
    return results


def search_page(user_id, query, scopes=None, limit=20, offset=0, viewer_role=None,
                companion_scope=False, include_private_notes=False, tag=None,
                published_only=False, exclude_notes=False, own_only=False, strict_keyword=False):
    """与 search_records 同一混合排序的分页版本，返回 (当前页 items, 总命中数 total)。"""
    limit = min(max(int(limit or 20), 1), 100)
    offset = max(0, int(offset or 0))
    cap = 2000 if strict_keyword else 500
    floor = 500 if strict_keyword else 100
    fetch_n = min(max(offset + limit, floor), cap)
    ranked, _ = _search_ranked(
        user_id, query, scopes=scopes, viewer_role=viewer_role,
        companion_scope=companion_scope, include_private_notes=include_private_notes,
        tag=tag, max_results=fetch_n, published_only=published_only,
        exclude_notes=exclude_notes, own_only=own_only, strict_keyword=strict_keyword,
    )
    total = len(ranked)
    page_items = []
    for item in ranked[offset:offset + limit]:
        it = dict(item)
        it.pop('_clean', None)
        page_items.append(it)
    return page_items, total


def companion_allowed_post_ids(user_id, post_ids, settings):
    """从候选 posts.id 中筛出伴侣「自动阅读范围」允许的子集（尊重私密开关、草稿开关、排除项与噪声过滤）。"""
    ids = sorted({int(x) for x in (post_ids or []) if x})
    if not ids or not user_id:
        return set()
    from backend.models.companion.settings import _int_list
    settings = settings or {}
    conditions = ['p.deleted_at IS NULL', 'p.author_id = ?']
    params = [user_id]
    if not settings.get('include_private'):
        conditions.append("p.access_level = 'public'")
    if not settings.get('include_unpublished'):
        conditions.append('p.is_published = 1')
    conditions.append('NOT EXISTS (SELECT 1 FROM companion_excluded_posts cep WHERE cep.post_id = p.id AND cep.user_id = ?)')
    params.append(user_id)
    conditions.append(
        "NOT EXISTS (SELECT 1 FROM companion_observation_posts cop WHERE cop.post_id = p.id AND cop.user_id = ? AND cop.status = 'noise')"
    )
    params.append(user_id)
    cat_ids = _int_list(settings.get('excluded_category_ids'))
    if cat_ids:
        ph = ','.join('?' for _ in cat_ids)
        conditions.append(f'(p.category_id IS NULL OR p.category_id NOT IN ({ph}))')
        params.extend(cat_ids)
    tag_ids = _int_list(settings.get('excluded_tag_ids'))
    if tag_ids:
        ph = ','.join('?' for _ in tag_ids)
        conditions.append(f'NOT EXISTS (SELECT 1 FROM post_tags pt2 WHERE pt2.post_id = p.id AND pt2.tag_id IN ({ph}))')
        params.extend(tag_ids)
    out = set()
    with get_db_context() as conn:
        for i in range(0, len(ids), 200):
            chunk = ids[i:i + 200]
            ph = ','.join('?' for _ in chunk)
            rows = conn.execute(
                f"SELECT p.id FROM posts p WHERE p.id IN ({ph}) AND {' AND '.join(conditions)}",
                [*chunk, *params],
            ).fetchall()
            out.update(int(r['id']) for r in rows)
    return out


def get_timeline(user_id, start_date, end_date=None, limit=40, include_reminders=True, viewer_role=None):
    """按本地日期范围拉取时间线：日常随记 + 文章/知识库记录 + 该范围内提醒。"""
    try:
        start_date = _valid_date(start_date)
        end_date = _valid_date(end_date) or start_date
    except ValueError:
        return []
    if not start_date or not user_id:
        return []
    if end_date < start_date:
        start_date, end_date = end_date, start_date
    if viewer_role is None:
        viewer_role = _viewer_role(user_id)
    limit = min(max(int(limit or 40), 1), 100)

    entries = list_unified_notes(user_id, start_date=start_date, end_date=end_date, limit=limit, desc=False)
    timeline = []
    for entry in entries:
        text = entry.get('clean_text') or ''
        time_label = (entry.get('recorded_local') or '')[11:16]
        timeline.append({
            'date': entry['entry_date'],
            'time': time_label,
            'source_type': 'note',
            'id': entry['id'],
            'title': f"{time_label} 随记" + (f"｜{entry['mood']}" if entry.get('mood') else ''),
            'snippet': text[:400],
            'url': entry.get('url') or f"/agent?date={entry['entry_date']}",
        })

    start_utc, end_utc = _date_bounds_utc(start_date, end_date)
    settings = get_companion_settings(user_id)
    scope_cond, scope_params = build_companion_scope(user_id, settings, longterm=False, prefix='p.')
    conds = scope_cond + ["COALESCE(p.type, 'post') != 'note'", 'p.created_at >= ?', 'p.created_at < ?']
    params = [*scope_params, start_utc, end_utc]
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT p.* FROM posts p WHERE {' AND '.join(conds)} ORDER BY p.created_at ASC LIMIT ?",
            [*params, limit],
        ).fetchall()
    for row in rows:
        d = dict(row)
        vis = post_listing_visibility(d, user_id=user_id, role=viewer_role)
        if vis != 'full':
            continue
        clean = _author_plain(d)
        local_dt = utc_to_local(d.get('created_at'), fmt='%Y-%m-%d %H:%M') or ''
        timeline.append({
            'date': local_dt[:10],
            'time': local_dt[11:16],
            'source_type': 'knowledge' if d.get('post_type') == 'knowledge' else 'blog',
            'id': d['id'],
            'title': d.get('title') or '未命名记录',
            'snippet': clean[:400],
            'url': _post_url(d.get('post_type'), d['id']),
        })

    if include_reminders:
        with get_db_context() as conn:
            rrows = conn.execute(
                "SELECT * FROM agent_reminders WHERE user_id = ? AND status != 'cancelled' AND remind_at >= ? AND remind_at < ? ORDER BY remind_at LIMIT 20",
                (user_id, start_utc, end_utc),
            ).fetchall()
        for row in rrows:
            local_rem = utc_to_local(row['remind_at'], fmt='%Y-%m-%d %H:%M') or ''
            timeline.append({
                'date': local_rem[:10], 'time': local_rem[11:16],
                'source_type': 'reminder', 'id': row['id'],
                'title': f"提醒（{row['status']}）", 'snippet': row['content'],
                'url': '/agent',
            })

    timeline.sort(key=lambda x: (x['date'], x.get('time') or ''))
    return timeline[:limit]


def get_full_document(user_id, source_type, doc_id, offset=0, max_chars=8000, viewer_role=None):
    """按类型与 ID 读取单条内容（分页 offset）；越权或不存在返回 None。"""
    if viewer_role is None:
        viewer_role = _viewer_role(user_id)
    try:
        doc_id = int(doc_id)
        offset = max(0, int(offset or 0))
        max_chars = min(max(int(max_chars or 8000), 200), 20000)
    except (TypeError, ValueError):
        return None

    source_type = str(source_type or '').strip()
    post_type_filter = 'knowledge' if source_type == 'knowledge' else 'blog'
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM posts WHERE id = ? AND post_type = ? AND deleted_at IS NULL',
            (doc_id, post_type_filter),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    if source_type == 'note' and d.get('type') != 'note':
        return None
    if not _doc_allowed(d, user_id, viewer_role):
        return None
    vis = post_listing_visibility(d, user_id=user_id, role=viewer_role)
    if vis != 'full':
        return None
    text = d['content'] or '' if (d.get('content_format') == 'markdown') else _author_plain(d)
    result = {
        'source_type': 'note' if d.get('type') == 'note' else post_type_filter,
        'id': doc_id, 'title': d.get('title') or '未命名记录',
        'date': utc_to_local(d.get('created_at'), fmt='%Y-%m-%d') or '',
        'url': _post_url(post_type_filter, doc_id),
        'total_chars': len(text), 'offset': offset, 'content': text[offset:offset + max_chars],
        'has_more': offset + max_chars < len(text),
    }
    tags = []
    linked_notes = []
    with get_db_context() as conn:
        tag_rows = conn.execute(
            'SELECT t.name FROM post_tags pt JOIN tags t ON t.id = pt.tag_id WHERE pt.post_id = ? ORDER BY t.name',
            (doc_id,),
        ).fetchall()
        tags = [r['name'] for r in tag_rows]
        link_rows = conn.execute(
            '''SELECT p.*, 'out' AS _rel FROM note_links nl JOIN posts p ON p.id = nl.target_post_id
               WHERE nl.source_post_id = ? AND p.deleted_at IS NULL
               UNION
               SELECT p.*, 'in' AS _rel FROM note_links nl JOIN posts p ON p.id = nl.source_post_id
               WHERE nl.target_post_id = ? AND p.deleted_at IS NULL LIMIT 20''',
            (doc_id, doc_id),
        ).fetchall()
        for lr in link_rows:
            ld = dict(lr)
            if _doc_allowed(ld, user_id, viewer_role) and post_listing_visibility(
                    ld, user_id=user_id, role=viewer_role) == 'full':
                linked_notes.append({
                    'id': ld['id'], 'title': ld.get('title') or '未命名记录',
                    'url': _post_url(ld.get('post_type'), ld['id']),
                    'relation': '双向链接' if ld.get('_rel') == 'out' else '被链接自',
                })
    result['tags'] = tags
    try:
        from backend.services.agent.vision import extract_image_urls
        imgs = extract_image_urls(d.get('content') or '', limit=4)
        result['images'] = imgs
        result['images_count'] = len(imgs)
    except Exception:
        pass
    if linked_notes:
        result['linked_notes'] = linked_notes[:12]
    return result
