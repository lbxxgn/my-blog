"""浏览器扩展插件 API（/api/plugin/*）：采集内容直接进入知识库默认分类。"""

import json
from urllib.parse import urldefrag, urlparse

from . import knowledge_base_bp  # noqa: F401
from flask import request, jsonify, g

from backend.auth_decorators import api_key_required
from backend.models import (
    get_category_by_id,
    get_post_tags,
    set_post_tags,
)
from backend.models.db import get_db_context, _safe_replace_post_fts
from backend.models.knowledge import (
    create_knowledge_doc,
    get_or_create_extension_category,
    html_to_markdown,
)
from backend.logger import log_operation, api_internal_error
from backend.utils.timezone import local_now
from ._shared import validate_content_length


def normalize_source_url(raw_url):
    """规范化来源 URL：去掉 #锚点 与末尾多余斜杠，便于同网页多次划词合并到同一篇。"""
    url = str(raw_url or '').strip()
    if not url:
        return ''
    url = urldefrag(url)[0].strip()
    if url.startswith(('http://', 'https://')) and len(url) > 10:
        url = url.rstrip('/')
    return url[:2000]


def _clean_tags(raw_tags):
    if not isinstance(raw_tags, list):
        return []
    result = []
    for t in raw_tags:
        s = str(t or '').strip().lstrip('#')[:24]
        if s and s not in result:
            result.append(s)
    return result[:10]


def _to_markdown_content(content):
    text = str(content or '').strip()
    if not text:
        return ''
    lowered = text.lower()
    if '<p' in lowered or '<div' in lowered or '<article' in lowered or '<br' in lowered or '<section' in lowered:
        return html_to_markdown(text).strip()
    return text


def _build_capture_block(content_md, remark):
    parts = []
    if content_md:
        parts.append(content_md)
    remark_text = str(remark or '').strip()
    if remark_text:
        parts.append(f'**我的备注**：{remark_text}')
    return '\n\n'.join(parts)


def _find_existing_capture_doc(user_id, source_url, target_cat_id):
    """优先找目标目录下同 source_url 的文档；找不到再查用户知识库其他目录（尊重用户移动归档）。"""
    with get_db_context() as conn:
        row = conn.execute('''
            SELECT * FROM posts
            WHERE author_id = ? AND post_type = 'knowledge' AND deleted_at IS NULL
              AND source_url IS NOT NULL AND source_url != '' AND source_url = ?
            ORDER BY (category_id = ?) DESC, updated_at DESC, id DESC
            LIMIT 1
        ''', (user_id, source_url, target_cat_id)).fetchone()
        return dict(row) if row else None


def _append_to_capture_doc(doc, content_md, remark, tags):
    """带乐观锁的追加合并（最多重试 3 次防并发双写覆盖），返回 (是否追加了正文, 文档最新dict)。"""
    block_md = _build_capture_block(content_md, remark)
    for _attempt in range(3):
        existing_content = doc.get('content') or ''
        block_plain_core = content_md.strip()
        already_has_block = bool(block_plain_core) and block_plain_core in existing_content
        already_has_remark = (not remark) or (f'**我的备注**：{str(remark).strip()}') in existing_content

        appended = False
        if already_has_block and already_has_remark:
            new_content = existing_content
        else:
            piece = block_md if not already_has_block else f'**我的备注**：{str(remark).strip()}'
            ts_label = local_now().strftime('%m-%d %H:%M')
            new_content = (
                existing_content.rstrip()
                + f'\n\n---\n\n> 追加采集 · {ts_label}\n\n'
                + piece
            )
            appended = True

        existing_tags = [t['name'] for t in get_post_tags(doc['id'])]
        merged_tags = list(existing_tags)
        for t in tags:
            if t not in merged_tags:
                merged_tags.append(t)

        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE posts SET content = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ? AND content = ? AND deleted_at IS NULL
            ''', (new_content, doc['id'], existing_content))
            if cursor.rowcount != 1:
                row = conn.execute(
                    'SELECT * FROM posts WHERE id = ? AND deleted_at IS NULL', (doc['id'],)
                ).fetchone()
                if not row:
                    return False, doc
                doc = dict(row)
                continue
            if appended:
                _safe_replace_post_fts(cursor, doc['id'], doc['title'], new_content)
            conn.commit()

        if merged_tags != existing_tags:
            set_post_tags(doc['id'], merged_tags[:30])
        try:
            from backend.tasks.embedding_task import enqueue_embedding
            enqueue_embedding('doc', doc['id'])
        except Exception:
            pass

        doc['content'] = new_content
        return appended, doc

    return False, doc


@knowledge_base_bp.route('/api/plugin/validate', methods=['POST'])
@api_key_required
def plugin_validate():
    """验证 API Key 是否有效（浏览器扩展配置页使用）"""
    return jsonify({'success': True, 'user_id': g.user_id})


@knowledge_base_bp.route('/api/plugin/submit', methods=['POST'])
@api_key_required
def plugin_submit():
    """接收浏览器插件提交的内容：直接进入知识库默认分类「资料卡片（外部收藏素材）」。"""
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    content = str(data.get('content') or '')
    source_url = normalize_source_url(data.get('source_url') or data.get('url') or '')
    tags = _clean_tags(data.get('tags'))
    remark = str(data.get('remark') or '').strip()[:20000]
    annotation_type = data.get('annotation_type', 'capture')
    create_as_post = data.get('create_as_post', False) is True
    dedupe_mode = str(data.get('dedupe_mode') or 'merge').strip()

    if not content or not content.strip():
        return jsonify({'success': False, 'error': 'Content is required'}), 400

    valid, error_msg = validate_content_length(content)
    if not valid:
        return jsonify({'success': False, 'error': error_msg}), 413

    try:
        target_cat_id = None
        raw_cat_id = data.get('category_id')
        if raw_cat_id not in (None, ''):
            try:
                cat = get_category_by_id(int(raw_cat_id))
            except (TypeError, ValueError):
                cat = None
            if not cat or cat.get('space') != 'knowledge':
                return jsonify({'success': False, 'error': '目标目录必须是知识库空间的有效分类'}), 400
            target_cat_id = cat['id']
        else:
            target_cat_id = get_or_create_extension_category()['id']

        content_md = _to_markdown_content(content)
        block_md = _build_capture_block(content_md, remark)

        doc = None
        appended = False
        created = False
        merged = False

        if dedupe_mode != 'new' and source_url:
            doc = _find_existing_capture_doc(g.user_id, source_url, target_cat_id)

        if doc:
            appended, doc = _append_to_capture_doc(doc, content_md, remark, tags)
            merged = appended
            cat_id = doc.get('category_id') or target_cat_id
            message = (
                f'已追加到知识库《{doc["title"]}》' if appended
                else f'相同内容已在知识库《{doc["title"]}》中'
            )
        else:
            doc_title = title or (urlparse(source_url).netloc if source_url else '外部收藏素材')
            doc_id = create_knowledge_doc(
                title=doc_title,
                content=block_md,
                category_id=target_cat_id,
                tag_names=tags,
                is_published=True,
                author_id=g.user_id,
                source_url=source_url or None,
            )
            if not doc_id:
                raise RuntimeError('创建知识库文档失败')
            meta_json = json.dumps(
                {'capture_source': 'extension', 'annotation_type': str(annotation_type)[:30]},
                ensure_ascii=False,
            )
            with get_db_context() as conn:
                conn.execute('UPDATE posts SET metadata = ? WHERE id = ?', (meta_json, doc_id))
                conn.commit()
            cat_id = target_cat_id
            created = True
            doc = {'id': doc_id, 'title': doc_title, 'content': block_md}
            cat_obj = get_category_by_id(cat_id)
            message = f'已保存到知识库「{cat_obj["name"] if cat_obj else ""}」'

        cat = get_category_by_id(cat_id)
        log_operation(
            g.user_id, 'browser_extension', '浏览器扩展采集',
            f'知识库文档ID: {doc["id"]}, 新建={created}, 追加={merged}, 类型: {annotation_type}',
        )

        resp = {
            'success': True,
            'id': doc['id'],
            'doc_id': doc['id'],
            'type': 'knowledge',
            'content_kind': 'knowledge',
            'url': f'/knowledge/doc/{doc["id"]}',
            'category_id': cat_id,
            'category_name': cat['name'] if cat else '',
            'created': created,
            'merged': merged,
            'is_published': True,
            'message': message,
        }
        if create_as_post:
            resp['deprecated'] = 'create_as_post 参数已废弃，浏览器采集统一存入知识库'
        return jsonify(resp)
    except Exception as e:
        return api_internal_error(e)


@knowledge_base_bp.route('/api/plugin/recent', methods=['GET'])
@api_key_required
def get_recent_captures():
    """获取最近采集的知识库文档（替代原 cards 列表）。"""
    limit = request.args.get('limit', 10, type=int)
    if limit is None or limit < 1:
        limit = 10
    limit = min(limit, 50)

    try:
        ext_cat = get_or_create_extension_category()
        with get_db_context() as conn:
            rows = conn.execute('''
                SELECT id, title, content, created_at, updated_at, source_url, category_id
                FROM posts
                WHERE author_id = ? AND post_type = 'knowledge' AND deleted_at IS NULL
                  AND (source_url IS NOT NULL OR category_id = ?)
                ORDER BY COALESCE(updated_at, created_at) DESC, id DESC
                LIMIT ?
            ''', (g.user_id, ext_cat['id'], limit)).fetchall()

        items = []
        for row in rows:
            tags = [t['name'] for t in get_post_tags(row['id'])]
            items.append({
                'id': row['id'],
                'doc_id': row['id'],
                'title': row['title'],
                'content': row['content'],
                'tags': tags,
                'source_url': row['source_url'] or '',
                'category_id': row['category_id'],
                'url': f'/knowledge/doc/{row["id"]}',
                'created_at': row['created_at'],
            })

        return jsonify({
            'success': True,
            'items': items,
            # 兼容尚未重新加载的旧版扩展 popup（原读取 data.cards）
            'cards': items,
            'count': len(items),
        })
    except Exception as e:
        return api_internal_error(e)
