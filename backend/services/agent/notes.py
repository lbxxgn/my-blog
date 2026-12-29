"""统一随记/笔记读写：新数据一律存 posts(type='note')，读取合并早期 journal_entries 老数据（不丢历史）。"""

import html
import json
import logging
from datetime import datetime, timedelta

from backend.models import create_post, set_post_tags
from backend.models.agent_platform import list_journal_entries, update_journal_entry
from backend.models.db import get_db_context
from backend.utils.text import auto_title, strip_html_tags
from backend.utils.timezone import DEFAULT_FMT, local_now, local_to_utc, utc_to_local

logger = logging.getLogger(__name__)

NOTE_KINDS = ('moment', 'daily', 'review', 'decision')


def build_note_html(text):
    lines = str(text or '').replace('\r', '').split('\n')
    parts = []
    for line in lines:
        s = line.rstrip()
        if s.strip():
            parts.append(f'<p>{html.escape(s)}</p>')
        else:
            parts.append('<p><br></p>')
    while parts and parts[0] == '<p><br></p>':
        parts.pop(0)
    while parts and parts[-1] == '<p><br></p>':
        parts.pop()
    return ''.join(parts) or '<p><br></p>'


def set_post_metadata(post_id, updates):
    with get_db_context() as conn:
        row = conn.execute('SELECT metadata FROM posts WHERE id = ?', (post_id,)).fetchone()
        current = {}
        if row and row['metadata']:
            try:
                parsed = json.loads(row['metadata'])
                if isinstance(parsed, dict):
                    current = parsed
            except (TypeError, ValueError):
                pass
        for k, v in (updates or {}).items():
            if v in (None, '', []):
                continue
            current[str(k)[:30]] = v
        conn.execute('UPDATE posts SET metadata = ? WHERE id = ?',
                     (json.dumps(current, ensure_ascii=False), post_id))
    return current


def create_quick_note(user_id, content, kind='moment', mood='', energy=None, tags=None,
                      entry_date=None, access_level='private', raw_text=None,
                      audio_path=None, source='note', is_html=False):
    """创建一条统一笔记（posts.type='note'，默认私密），返回 (post_id, True)。"""
    raw_content = str(content or '').strip()
    if not raw_content and not audio_path:
        raise ValueError('笔记内容不能为空')
    kind = kind if kind in NOTE_KINDS else 'moment'
    access_level = access_level if access_level in ('public', 'login', 'private') else 'private'
    html_content = raw_content if is_html else build_note_html(raw_content)
    plain_for_title = strip_html_tags(html_content) or '语音随记'
    title = auto_title(plain_for_title, max_length=24, fallback='随记')

    post_id = create_post(
        title=title, content=html_content, is_published=True, category_id=None,
        author_id=user_id, access_level=access_level, type='note',
        post_type='blog', content_format='html', dedupe=False,
    )
    tag_list = []
    for t in (tags or []):
        s = str(t or '').strip().lstrip('#')[:24]
        if s and s not in tag_list:
            tag_list.append(s)
    if tag_list:
        set_post_tags(post_id, tag_list[:10])

    meta = {
        'kind': kind,
        'mood': str(mood or '').strip()[:30],
        'source': str(source or 'note')[:20],
        'raw_text': (raw_text or '').strip()[:50000] if raw_text else '',
        'audio_path': str(audio_path or '')[:200],
    }
    if energy is not None:
        try:
            meta['energy'] = min(5, max(1, int(energy)))
        except (TypeError, ValueError):
            pass
    set_post_metadata(post_id, meta)

    if entry_date:
        try:
            d = datetime.strptime(str(entry_date)[:10], '%Y-%m-%d').date()
            now_local = local_now()
            local_dt = datetime(d.year, d.month, d.day, now_local.hour, now_local.minute, now_local.second)
            utc_str = local_to_utc(local_dt).strftime(DEFAULT_FMT)
            with get_db_context() as conn:
                conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (utc_str, post_id))
        except ValueError:
            pass

    return post_id, True


def _tags_for_posts(post_ids):
    if not post_ids:
        return {}
    result = {}
    try:
        ph = ','.join('?' for _ in post_ids)
        with get_db_context() as conn:
            rows = conn.execute(
                f'SELECT pt.post_id, t.name FROM post_tags pt JOIN tags t ON t.id = pt.tag_id '
                f'WHERE pt.post_id IN ({ph}) ORDER BY t.id',
                list(post_ids),
            ).fetchall()
        for r in rows:
            result.setdefault(r['post_id'], []).append(r['name'])
    except Exception:
        return {}
    return result


def _post_to_item(row, tags=None):
    d = dict(row)
    meta = {}
    if d.get('metadata'):
        try:
            m = json.loads(d['metadata'])
            if isinstance(m, dict):
                meta = m
        except (TypeError, ValueError):
            pass
    local_dt = utc_to_local(d.get('created_at'), fmt='%Y-%m-%d %H:%M') or ''
    date_str = local_dt[:10]
    audio_name = meta.get('audio_path') or ''
    clean = strip_html_tags(d.get('content') or '')
    if tags is None:
        tags = _tags_for_posts([d['id']]).get(d['id'], [])
    return {
        'id': d['id'],
        'origin': 'post',
        'entry_key': f'post:{d["id"]}',
        'kind': meta.get('kind') or 'moment',
        'mood': meta.get('mood') or '',
        'energy': meta.get('energy'),
        'tags': tags,
        'clean_text': clean,
        'raw_text': meta.get('raw_text') or '',
        'source': meta.get('source') or 'note',
        'date': date_str,
        'entry_date': date_str,
        'recorded_local': local_dt,
        'is_private': (d.get('access_level') == 'private'),
        'url': f'/post/{d["id"]}',
        'edit_url': f'/admin/edit/{d["id"]}',
        'has_audio': bool(audio_name),
        'audio_url': f'/api/agent/note-audio/{d["id"]}' if audio_name else '',
    }


def _legacy_item(e):
    item = dict(e)
    item.update({
        'origin': 'journal',
        'entry_key': f'journal:{e["id"]}',
        'date': e.get('entry_date') or '',
        'entry_date': e.get('entry_date') or '',
        'is_private': True,
        'url': f'/agent?date={e.get("entry_date") or ""}',
        'edit_url': '',
    })
    return item


def list_unified_notes(user_id, start_date=None, end_date=None, limit=100, desc=True):
    """合并 posts 里的笔记（type='note'）与早期 journal_entries，统一按本地日期时间排序。"""
    start_utc = local_to_utc(datetime.strptime(start_date, '%Y-%m-%d')).strftime(DEFAULT_FMT) if start_date else None
    end_utc = local_to_utc(datetime.strptime(end_date, '%Y-%m-%d').replace(hour=0, minute=0) + timedelta(days=1)).strftime(DEFAULT_FMT) if end_date else None
    conditions = ['author_id = ?', "post_type = 'blog'", "type = 'note'", 'deleted_at IS NULL']
    params = [user_id]
    if start_utc:
        conditions.append('created_at >= ?')
        params.append(start_utc)
    if end_utc:
        conditions.append('created_at < ?')
        params.append(end_utc)
    order = 'DESC' if desc else 'ASC'
    limit = min(max(int(limit or 100), 1), 500)
    with get_db_context() as conn:
        rows = conn.execute(
            f"SELECT * FROM posts WHERE {' AND '.join(conditions)} ORDER BY created_at {order}, id {order} LIMIT ?",
            [*params, limit * 2],
        ).fetchall()
    tag_map = _tags_for_posts([r['id'] for r in rows])
    merged = [_post_to_item(r, tags=tag_map.get(r['id'], [])) for r in rows]

    for e in list_journal_entries(user_id, start_date=start_date, end_date=end_date, limit=limit):
        merged.append(_legacy_item(e))

    def sort_key(item):
        dt_part = item.get('recorded_local') or item.get('date') or ''
        return (item.get('date') or '', dt_part)

    merged.sort(key=sort_key, reverse=bool(desc))
    return merged[:limit]


def get_unified_note_item(user_id, item_id, origin='post'):
    if origin == 'journal':
        from backend.models.agent_platform import get_journal_entry
        row = get_journal_entry(user_id, item_id)
        return _legacy_item(row) if row else None
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT * FROM posts WHERE id = ? AND author_id = ? AND type = 'note' AND deleted_at IS NULL",
            (item_id, user_id),
        ).fetchone()
    return _post_to_item(row) if row else None


def update_quick_note(user_id, item_id, origin='post', content=None, mood=None, tags=None):
    if origin == 'journal':
        updated = update_journal_entry(
            user_id, item_id,
            clean_text=content if content is not None else None,
            mood=mood, tags=tags,
        )
        return _legacy_item(updated) if updated else None

    existing = get_unified_note_item(user_id, item_id, origin='post')
    if not existing:
        return None
    new_clean = (str(content).strip() if content is not None else existing['clean_text'])
    if not new_clean:
        raise ValueError('笔记内容不能为空')
    html_content = build_note_html(new_clean)
    title = auto_title(new_clean, max_length=24, fallback='随记')
    with get_db_context() as conn:
        conn.execute(
            'UPDATE posts SET title = ?, content = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND author_id = ?',
            (title, html_content, item_id, user_id),
        )
    meta_updates = {}
    if mood is not None:
        meta_updates['mood'] = str(mood).strip()[:30]
    if meta_updates:
        set_post_metadata(item_id, meta_updates)
    if tags is not None:
        clean_tags = []
        for t in tags:
            s = str(t or '').strip().lstrip('#')[:24]
            if s and s not in clean_tags:
                clean_tags.append(s)
        set_post_tags(item_id, clean_tags[:10])
    return get_unified_note_item(user_id, item_id, origin='post')
