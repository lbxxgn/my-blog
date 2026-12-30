"""日常随记统一读写：所有随记（含快速记事、语音、外部 API）一律存 posts(type='note')，默认私密。

早期 journal_entries 表已由迁移 040 全量迁入 posts，本模块不再做任何跨表合并。
"""
import json
from datetime import datetime, timedelta

from backend.models import create_post, set_post_tags, get_content_kind, get_lifecycle_status
from backend.models.db import get_db_context
from backend.services.note_title import (
    NOTE_KINDS,
    build_note_html,
    build_quick_note_title,
)
from backend.utils.text import auto_title, strip_html_tags
from backend.utils.timezone import DEFAULT_FMT, local_now, local_to_utc, utc_to_local

__all__ = [
    'NOTE_KINDS',
    'build_note_html',
    'set_post_metadata',
    'create_quick_note',
    'list_unified_notes',
    'get_unified_note_item',
    'update_quick_note',
]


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
            if v is None or v == '' or v == []:
                continue
            current[str(k)[:30]] = v
        conn.execute('UPDATE posts SET metadata = ? WHERE id = ?',
                     (json.dumps(current, ensure_ascii=False), post_id))
    return current


def create_quick_note(user_id, content, kind='moment', mood='', energy=None, tags=None,
                      entry_date=None, access_level='private', raw_text=None,
                      audio_path=None, source='note', is_html=False,
                      title=None, title_rule='paragraph', local_date=None, is_published=True,
                      category_id=None):
    """创建一条日常随记（posts.type='note'，默认私密）。

    - 快速记事弹窗默认 title_rule='paragraph'（PC/移动端统一首段 24 字规则）；
    - 语音 / 外部 API / 伴侣工具显式传 title_rule='sentence'（首句 24 字，不拼移动随记前缀）。
    返回 (post_id, True)。
    """
    raw_content = str(content or '').strip()
    if not raw_content and not audio_path:
        raise ValueError('笔记内容不能为空')
    kind = kind if kind in NOTE_KINDS else 'moment'
    access_level = access_level if access_level in ('public', 'login', 'private') else 'private'
    html_content = raw_content if is_html else build_note_html(raw_content)

    image_count = html_content.lower().count('<img')
    title_text, title_locked = build_quick_note_title(
        title, html_content, image_count=image_count,
        local_date=local_date, title_rule=title_rule,
    )

    post_id = create_post(
        title=title_text, content=html_content, is_published=bool(is_published),
        category_id=category_id, author_id=user_id, access_level=access_level,
        type='note', post_type='blog', content_format='html', dedupe=False,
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
        'title_locked': bool(title_locked),
    }
    if raw_text:
        meta['raw_text'] = str(raw_text).strip()[:50000]
    if audio_path:
        meta['audio_path'] = str(audio_path or '')[:200]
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
                conn.commit()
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
        'title': d.get('title') or '',
        'kind': meta.get('kind') or 'moment',
        'mood': meta.get('mood') or '',
        'energy': meta.get('energy'),
        'tags': tags,
        'clean_text': clean,
        'content': d.get('content') or '',
        'raw_text': meta.get('raw_text') or '',
        'source': meta.get('source') or 'note',
        'date': date_str,
        'entry_date': date_str,
        'recorded_local': local_dt,
        'is_private': (d.get('access_level') == 'private'),
        'access_level': d.get('access_level') or 'private',
        'is_published': bool(d.get('is_published')),
        'status': get_lifecycle_status(d),
        'content_kind': get_content_kind(d),
        'category_id': d.get('category_id'),
        'updated_at': d.get('updated_at') or '',
        'url': f'/post/{d["id"]}',
        'edit_url': f'/admin/edit/{d["id"]}',
        'has_audio': bool(audio_name),
        'audio_url': f'/api/agent/note-audio/{d["id"]}' if audio_name else '',
    }


def list_unified_notes(user_id, start_date=None, end_date=None, limit=100, desc=True, status='published'):
    """按本地日期查询用户日常随记（只查 posts(type='note')）。

    status: 'published'（已记下，默认）/ 'draft'（草稿箱）/ 'all'（全部）。
    """
    start_utc = local_to_utc(datetime.strptime(start_date, '%Y-%m-%d')).strftime(DEFAULT_FMT) if start_date else None
    end_utc = local_to_utc(datetime.strptime(end_date, '%Y-%m-%d').replace(hour=0, minute=0) + timedelta(days=1)).strftime(DEFAULT_FMT) if end_date else None
    conditions = ['author_id = ?', "post_type = 'blog'", "type = 'note'", 'deleted_at IS NULL']
    order_col = 'created_at'
    if status == 'published':
        conditions.append('is_published = 1')
    elif status == 'draft':
        conditions.extend(['is_published = 0', 'publish_at IS NULL'])
        order_col = 'COALESCE(updated_at, created_at)'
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
            f"SELECT * FROM posts WHERE {' AND '.join(conditions)} ORDER BY {order_col} {order}, id {order} LIMIT ?",
            [*params, limit],
        ).fetchall()
    tag_map = _tags_for_posts([r['id'] for r in rows])
    items = [_post_to_item(r, tags=tag_map.get(r['id'], [])) for r in rows]
    if status != 'draft':
        items.sort(key=lambda item: (item.get('date') or '', item.get('recorded_local') or ''), reverse=bool(desc))
    return items


def get_unified_note_item(user_id, item_id, origin='post'):
    with get_db_context() as conn:
        row = conn.execute(
            "SELECT * FROM posts WHERE id = ? AND author_id = ? AND type = 'note' AND post_type = 'blog' AND deleted_at IS NULL",
            (item_id, user_id),
        ).fetchone()
    return _post_to_item(row) if row else None


def update_quick_note(user_id, item_id, origin='post', content=None, mood=None, tags=None,
                      title=None, access_level=None, is_published=None, clear_publish_at=False):
    existing = get_unified_note_item(user_id, item_id)
    if not existing:
        return None

    new_content_html = None
    if content is not None:
        new_clean = str(content).strip()
        if not new_clean:
            raise ValueError('笔记内容不能为空')
        new_content_html = build_note_html(new_clean)

    with get_db_context() as conn:
        meta_row = conn.execute('SELECT metadata FROM posts WHERE id = ?', (item_id,)).fetchone()
    meta = {}
    if meta_row and meta_row['metadata']:
        try:
            meta = json.loads(meta_row['metadata'])
        except (TypeError, ValueError):
            meta = {}

    title_locked = bool(meta.get('title_locked'))
    if title is not None and str(title).strip():
        title_val = str(title).strip()[:200]
        title_locked = True
    elif new_content_html is not None and not title_locked:
        title_val = auto_title(strip_html_tags(new_content_html), max_length=24, fallback='随记')
    else:
        title_val = existing['title']

    sets = ['title = ?', 'updated_at = CURRENT_TIMESTAMP']
    params = [title_val]
    if new_content_html is not None:
        sets.append('content = ?')
        params.append(new_content_html)
    if access_level in ('public', 'login', 'private'):
        sets.append('access_level = ?')
        params.append(access_level)
    if is_published is not None:
        sets.append('is_published = ?')
        params.append(1 if is_published else 0)
        if is_published or clear_publish_at:
            sets.append('publish_at = NULL')

    meta['title_locked'] = title_locked
    if mood is not None:
        meta['mood'] = str(mood).strip()[:30]
    sets.append('metadata = ?')
    params.append(json.dumps(meta, ensure_ascii=False))
    params.extend([item_id, user_id])

    with get_db_context() as conn:
        conn.execute(f"UPDATE posts SET {', '.join(sets)} WHERE id = ? AND author_id = ?", params)
        conn.commit()

    if tags is not None:
        clean_tags = []
        for t in tags:
            s = str(t or '').strip().lstrip('#')[:24]
            if s and s not in clean_tags:
                clean_tags.append(s)
        set_post_tags(item_id, clean_tags[:10])
    return get_unified_note_item(user_id, item_id)
