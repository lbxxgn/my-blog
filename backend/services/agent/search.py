"""统一检索与只读查询网关：FTS5 trigram + 词法覆盖 + 向量 RRF，回表时按各业务权限过滤。"""

import logging
import re
from datetime import datetime, timedelta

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

JOURNAL_OFFSET = 100_000_000
CARD_OFFSET = 200_000_000

ALL_SCOPES = ('blog', 'knowledge', 'journal', 'card')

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
    if rid >= CARD_OFFSET:
        return ('card', rid - CARD_OFFSET)
    if rid >= JOURNAL_OFFSET:
        return ('journal', rid - JOURNAL_OFFSET)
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
        return [_rowid_to_ref(r['rowid']) for r in rows]
    except Exception as exc:
        logger.info('agent_search_fts(%s) 检索跳过: %s', mode, exc)
        _FTS_MODE_CACHE['ts'] = 0.0
        return []


def _like_candidate_refs(user_id, like_terms, scopes=ALL_SCOPES, per_source=50):
    from backend.utils.text import escape_like
    terms = [t for t in like_terms if len(t) >= 2][:10]
    if not terms or not user_id:
        return []
    refs = []
    patterns = [f'%{escape_like(t)}%' for t in terms]
    try:
        with get_db_context() as conn:
            allowed_types = ['blog' if s == 'blog' else 'knowledge' for s in scopes if s in ('blog', 'knowledge')]
            if allowed_types:
                conds = ' OR '.join("(title LIKE ? ESCAPE '\\' OR content LIKE ? ESCAPE '\\')" for _ in terms)
                params = []
                for p in patterns:
                    params.extend([p, p])
                ph_types = ','.join('?' for _ in allowed_types)
                rows = conn.execute(
                    f'SELECT id FROM posts WHERE author_id = ? AND deleted_at IS NULL AND post_type IN ({ph_types}) '
                    f'AND ({conds}) ORDER BY created_at DESC LIMIT ?',
                    [user_id, *allowed_types, *params, per_source * 2],
                ).fetchall()
                refs.extend(('post', r['id']) for r in rows)

            if 'journal' in scopes:
                jconds = ' OR '.join("(clean_text LIKE ? ESCAPE '\\' OR raw_text LIKE ? ESCAPE '\\')" for _ in terms)
                jparams = []
                for p in patterns:
                    jparams.extend([p, p])
                jrows = conn.execute(
                    f'SELECT id FROM journal_entries WHERE user_id = ? AND ({jconds}) ORDER BY entry_date DESC LIMIT ?',
                    [user_id, *jparams, per_source],
                ).fetchall()
                refs.extend(('journal', r['id']) for r in jrows)

            if 'card' in scopes:
                cconds = ' OR '.join("(COALESCE(title,'') LIKE ? ESCAPE '\\' OR COALESCE(content,'') LIKE ? ESCAPE '\\')" for _ in terms)
                cparams = []
                for p in patterns:
                    cparams.extend([p, p])
                crows = conn.execute(
                    f'SELECT id FROM cards WHERE user_id = ? AND ({cconds}) ORDER BY created_at DESC LIMIT ?',
                    [user_id, *cparams, per_source],
                ).fetchall()
                refs.extend(('card', r['id']) for r in crows)
    except Exception as exc:
        logger.info('LIKE 兜底召回跳过: %s', exc)
    seen = set()
    result = []
    for ref in refs:
        if ref not in seen:
            seen.add(ref)
            result.append(ref)
    return result


def _author_plain(row):
    from backend.services.companion_understanding.evidence import _AuthorHTMLParser
    parser = _AuthorHTMLParser()
    parser.feed(row.get('content') or '')
    author_text, _ = parser.texts()
    return author_text or strip_html_tags(row.get('content') or '')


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


def _journal_to_item(row):
    text = row.get('clean_text') or row.get('raw_text') or ''
    snippet = text[:450]
    title_bits = row.get('mood') or ''
    return {
        'id': row['id'],
        'source_type': 'journal',
        'title': f"{row.get('entry_date', '')} 记录" + (f"（{title_bits}）" if title_bits else ''),
        'date': row.get('entry_date') or '',
        'url': f"/agent?date={row.get('entry_date', '')}#journal-{row['id']}",
        'snippet': snippet,
        '_clean': text,
        'access_limited': False,
    }


def _card_to_item(row):
    text = strip_html_tags(row.get('content') or '')
    return {
        'id': row['id'],
        'source_type': 'card',
        'title': row.get('title') or '未命名卡片',
        'date': str(row.get('created_at') or '')[:10],
        'url': '/knowledge_base/api/cards',
        'snippet': text[:450],
        '_clean': text,
        'access_limited': False,
    }


def _hydrate_refs(refs, user_id, scopes, start_date, end_date, viewer_role, companion_scope=True, include_private_notes=False):
    """按 scopes 与权限批量回表加载候选；只返回允许访问的结果。"""
    if not refs:
        return {}
    post_ids = sorted({rid for kind, rid in refs if kind == 'post'})
    want_note = 'journal' in scopes
    want_blog = 'blog' in scopes
    journal_ids = sorted({rid for kind, rid in refs if kind == 'journal'}) if want_note else []
    card_ids = sorted({rid for kind, rid in refs if kind == 'card'}) if 'card' in scopes else []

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
            if 'knowledge' in scopes and (want_blog or want_note):
                _add('p.post_type IN (?, ?)', 'blog', 'knowledge')
            elif 'knowledge' in scopes:
                _add("p.post_type = 'knowledge'")
            else:
                _add("p.post_type = 'blog'")

            if companion_scope and 'knowledge' not in scopes:
                settings = get_companion_settings(user_id)
                if include_private_notes:
                    _add('p.author_id = ?', user_id)
                    _add('NOT EXISTS (SELECT 1 FROM companion_excluded_posts cep WHERE cep.post_id = p.id AND cep.user_id = ?)', user_id)
                else:
                    scope_cond, scope_params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
                    conditions.extend(scope_cond)
                    params.extend(scope_params)

            if start_utc:
                _add('p.created_at >= ?', start_utc)
            if end_utc:
                _add('p.created_at < ?', end_utc)
            _add(f'p.id IN ({ph_ids})', *post_ids)
            rows = conn.execute(
                f"SELECT p.* FROM posts p WHERE {' AND '.join(conditions)}", params,
            ).fetchall()
            for row in rows:
                d = dict(row)
                item = _post_to_item(d, user_id, viewer_role, [])
                if not item or not _doc_allowed(d, user_id, viewer_role):
                    continue
                sk = item['source_type']
                ok_scope = (
                    (sk == 'note' and (want_blog or want_note))
                    or (sk == 'blog' and want_blog)
                    or (sk == 'knowledge' and 'knowledge' in scopes)
                )
                if ok_scope:
                    items[('post', d['id'])] = item

        if journal_ids:
            ph = ','.join('?' for _ in journal_ids)
            conditions = [f'id IN ({ph})', 'user_id = ?']
            params = [*journal_ids, user_id]
            if start_date:
                conditions.append('entry_date >= ?')
                params.append(start_date)
            if end_date:
                conditions.append('entry_date <= ?')
                params.append(end_date)
            rows = conn.execute(
                f"SELECT * FROM journal_entries WHERE {' AND '.join(conditions)}", params,
            ).fetchall()
            for row in rows:
                d = dict(row)
                items[('journal', d['id'])] = _journal_to_item(d)

        if card_ids:
            ph = ','.join('?' for _ in card_ids)
            conditions = [f'id IN ({ph})', 'user_id = ?']
            params = [*card_ids, user_id]
            if start_utc:
                conditions.append('created_at >= ?')
                params.append(start_utc)
            if end_utc:
                conditions.append('created_at < ?')
                params.append(end_utc)
            rows = conn.execute(
                f"SELECT * FROM cards WHERE {' AND '.join(conditions)}", params,
            ).fetchall()
            for row in rows:
                d = dict(row)
                items[('card', d['id'])] = _card_to_item(d)
    return items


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
        type_map = {'blog': 'post', 'knowledge': 'doc', 'card': 'card'}
        emb_types = [type_map[s] for s in scopes if s in type_map]
        if 'journal' in scopes:
            emb_types.extend(['journal', 'post'])
        matches = search_similar(
            vector, top_k=max(limit, 60), source_types=emb_types, model=config.get('model'))
        refs = []
        for emb_type, sid, score in matches:
            if score <= 0:
                continue
            if emb_type == 'journal':
                refs.append(('journal', int(sid)))
            elif emb_type == 'card':
                refs.append(('card', int(sid)))
            elif emb_type == 'post':
                refs.append(('post', int(sid)))
            elif emb_type == 'doc':
                refs.append(('post', int(sid)))
        return refs
    except Exception as exc:
        logger.info('统一检索向量通道跳过: %s', exc)
        return []


def search_records(user_id, query, scopes=None, start_date=None, end_date=None,
                   limit=8, viewer_role=None, companion_scope=True, include_private_notes=False):
    """统一混合检索入口：关键词（trigram BM25 + LIKE）与向量 RRF 融合。

    所有候选在回表加载时按业务权限过滤；无命中返回 []（不拿最近记录凑数）。
    """
    query = str(query or '').strip()
    limit = min(max(int(limit or 8), 1), 20)
    if not query or not user_id:
        return []
    try:
        start_date = _valid_date(start_date)
        end_date = _valid_date(end_date)
    except ValueError:
        start_date = end_date = None
    clean_scopes = []
    for s in (scopes or ALL_SCOPES):
        if s in ALL_SCOPES and s not in clean_scopes:
            clean_scopes.append(s)
    if not clean_scopes:
        return []
    if viewer_role is None:
        viewer_role = _viewer_role(user_id)

    fts_terms, like_terms = _query_terms(query)
    fts_refs = _fts_candidate_refs(query, fts_terms, limit=80)
    like_refs = _like_candidate_refs(user_id, like_terms, scopes=clean_scopes, per_source=50)
    cand_refs = list(dict.fromkeys(fts_refs + like_refs))
    items = _hydrate_refs(cand_refs, user_id, clean_scopes, start_date, end_date, viewer_role,
                          companion_scope=companion_scope, include_private_notes=include_private_notes)

    kw_ranked = []
    for idx, ref in enumerate(cand_refs):
        item = items.get(ref)
        if not item:
            continue
        cov = _lexical_coverage(like_terms, item)
        fts_bonus = 0.2 / (1 + idx) if ref in set(fts_refs) else 0.0
        score = cov + fts_bonus
        if score > 0:
            kw_ranked.append((score, ref))
    kw_ranked.sort(key=lambda pair: pair[0], reverse=True)
    kw_refs = [ref for _s, ref in kw_ranked[:60]]

    vec_refs = _vector_search_refs(user_id, query, clean_scopes, limit=60)
    vec_hydrated = _hydrate_refs(
        [r for r in vec_refs if r not in items], user_id, clean_scopes, start_date,
        end_date, viewer_role, companion_scope=companion_scope, include_private_notes=include_private_notes) if vec_refs else {}
    items.update(vec_hydrated)
    vec_refs_valid = [r for r in vec_refs if r in items][:60]

    rrf = {}
    for rank, ref in enumerate(kw_refs):
        rrf[ref] = rrf.get(ref, 0.0) + 1.0 / (60 + rank + 1)
    for rank, ref in enumerate(vec_refs_valid):
        rrf[ref] = rrf.get(ref, 0.0) + 1.0 / (60 + rank + 1)

    ordered = sorted(rrf.keys(), key=lambda r: rrf[r], reverse=True)[:limit]
    results = []
    for ref in ordered:
        item = dict(items[ref])
        item['score'] = round(rrf[ref] * 100, 4)
        clean = item.pop('_clean', '') or item.get('snippet') or ''
        if not item.get('access_limited') and clean:
            item['snippet'] = _snippet_around_terms(clean, like_terms, 450)
        results.append(item)
    return results


def get_timeline(user_id, start_date, end_date=None, limit=40, include_reminders=True, viewer_role=None):
    """按本地日期范围拉取时间线：日记事件流 + 博客/笔记记录 + 该范围内提醒。"""
    try:
        start_date = _valid_date(start_date)
        end_date = _valid_date(end_date) or start_date
    except ValueError:
        return []
    if not start_date:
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
            'source_type': 'note' if entry.get('origin') == 'post' else 'journal',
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
    if source_type == 'journal':
        with get_db_context() as conn:
            row = conn.execute('SELECT * FROM journal_entries WHERE id = ? AND user_id = ?',
                               (doc_id, user_id)).fetchone()
        if not row:
            return None
        text = row['clean_text'] or row['raw_text'] or ''
        return {
            'source_type': 'journal', 'id': doc_id, 'title': f"{row['entry_date']} 记录",
            'date': row['entry_date'], 'url': f'/agent?date={row["entry_date"]}',
            'total_chars': len(text), 'offset': offset, 'content': text[offset:offset + max_chars],
            'has_more': offset + max_chars < len(text),
        }

    if source_type == 'card':
        with get_db_context() as conn:
            row = conn.execute('SELECT * FROM cards WHERE id = ? AND user_id = ?',
                               (doc_id, user_id)).fetchone()
        if not row:
            return None
        text = strip_html_tags(row['content'] or '')
        return {
            'source_type': 'card', 'id': doc_id, 'title': row['title'] or '未命名卡片',
            'date': str(row['created_at'] or '')[:10], 'url': '/knowledge_base/api/cards',
            'total_chars': len(text), 'offset': offset, 'content': text[offset:offset + max_chars],
            'has_more': offset + max_chars < len(text),
        }

    post_type_filter = 'knowledge' if source_type == 'knowledge' else 'blog'
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM posts WHERE id = ? AND post_type = ? AND deleted_at IS NULL',
            (doc_id, post_type_filter),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    if not _doc_allowed(d, user_id, viewer_role):
        return None
    vis = post_listing_visibility(d, user_id=user_id, role=viewer_role)
    if vis != 'full':
        return None
    text = d['content'] or '' if (d.get('content_format') == 'markdown') else _author_plain(d)
    return {
        'source_type': post_type_filter, 'id': doc_id, 'title': d.get('title') or '未命名记录',
        'date': utc_to_local(d.get('created_at'), fmt='%Y-%m-%d') or '',
        'url': _post_url(post_type_filter, doc_id),
        'total_chars': len(text), 'offset': offset, 'content': text[offset:offset + max_chars],
        'has_more': offset + max_chars < len(text),
    }
