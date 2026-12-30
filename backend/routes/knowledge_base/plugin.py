"""浏览器扩展插件 API（/api/plugin/*）。"""

from . import knowledge_base_bp  # noqa: F401
from flask import request
from flask import jsonify
from flask import g
from backend.auth_decorators import api_key_required
from backend.models import create_card
from backend.models import create_annotation
from backend.models import get_annotations_by_url
from backend.models import create_post
from backend.models import get_category_by_name
from backend.models import create_category
from backend.logger import log_operation
from backend.logger import api_internal_error
from ._shared import validate_annotation_data, validate_content_length


@knowledge_base_bp.route('/api/plugin/validate', methods=['POST'])
@api_key_required
def plugin_validate():
    """验证 API Key 是否有效（浏览器扩展配置页使用）"""
    return jsonify({'success': True, 'user_id': g.user_id})


@knowledge_base_bp.route('/api/plugin/submit', methods=['POST'])
@api_key_required
def plugin_submit():
    """接收浏览器插件提交的内容"""
    data = request.get_json()
    title = data.get('title', 'Untitled')
    content = data.get('content', '')
    source_url = data.get('source_url') or data.get('url', '')
    tags = data.get('tags', []) if isinstance(data.get('tags', []), list) else []
    annotation_type = data.get('annotation_type', 'capture')
    # 默认存为知识库卡片（与扩展「最近捕获」读取的 cards 表一致），绝不默认公开建博客文章
    create_as_post = data.get('create_as_post', False) is True

    # Validate content is not empty
    if not content or not content.strip():
        return jsonify({'success': False, 'error': 'Content is required'}), 400

    # Validate content length
    valid, error_msg = validate_content_length(content)
    if not valid:
        return jsonify({'success': False, 'error': error_msg}), 413

    try:
        if create_as_post:
            # 调用方显式要求存为文章时，也默认保存为未发布的私密草稿，需作者到后台确认后才发布，
            # 避免外部脚本/误触把网页内容直接公开发表到博客首页。
            category = get_category_by_name('转载')
            if not category:
                category_id = create_category('转载')
            else:
                category_id = category['id']

            body_text = f"{content}\n\n来源: {source_url}" if source_url else content
            post_id = create_post(
                title=title,
                content=body_text,
                is_published=False,
                category_id=category_id,
                author_id=g.user_id,
                access_level='private',
                content_format='markdown'
            )

            log_operation(g.user_id, 'browser_extension',
                          '浏览器插件提交(文章草稿)', f'文章ID: {post_id}, 类型: {annotation_type}')

            return jsonify({
                'success': True,
                'post_id': post_id,
                'type': 'post',
                'is_published': False,
                'message': '已保存为文章草稿（未发布，请在后台确认后发布）'
            })

        # 默认创建为卡片：进入 cards 表，与扩展 popup 的「最近捕获」读取保持一致。
        # 来源 URL 采用 "Source: <url>\n\n正文" 规范格式，便于扩展预览提取来源且不丢失出处。
        card_content = content
        if source_url and not str(content).lstrip().startswith(('Source:', '来源:')):
            card_content = f"Source: {source_url}\n\n{content}"

        card_id = create_card(
            user_id=g.user_id,
            title=title,
            content=card_content,
            tags=tags,
            status='idea',
            source='plugin'
        )

        log_operation(g.user_id, 'browser_extension',
                      '浏览器插件提交', f'卡片ID: {card_id}, 类型: {annotation_type}')

        return jsonify({
            'success': True,
            'card_id': card_id,
            'type': 'card',
            'message': '已保存到知识库卡片'
        })
    except Exception as e:
        return api_internal_error(e)


@knowledge_base_bp.route('/api/plugin/sync-annotations', methods=['POST'])
@api_key_required
def sync_annotations():
    """同步页面标注"""
    data = request.get_json()
    url = data.get('url', '')
    annotations = data.get('annotations', [])

    if not annotations:
        return jsonify({'success': False, 'error': 'No annotations provided'}), 400

    try:
        annotation_ids = []

        for ann in annotations:
            annotation_url = url or ann.get('url', '')
            if not annotation_url:
                return jsonify({'success': False, 'error': 'URL is required'}), 400

            # Validate annotation data
            errors = validate_annotation_data(ann)
            if errors:
                return jsonify({'success': False, 'error': 'Validation failed: ' + '; '.join(errors)}), 400

            # Create annotation
            ann_id = create_annotation(
                user_id=g.user_id,
                source_url=annotation_url,
                annotation_text=ann.get('text') or ann.get('selection', ''),
                xpath=ann.get('xpath', ''),
                color=ann.get('color', 'yellow'),
                note=ann.get('note', ''),
                annotation_type=ann.get('annotation_type', 'highlight')
            )
            annotation_ids.append(ann_id)

        log_operation(g.user_id, 'browser_extension',
                      '浏览器插件同步标注', f'URL: {url}, 标注数: {len(annotation_ids)}')

        return jsonify({
            'success': True,
            'annotation_ids': annotation_ids,
            'count': len(annotation_ids)
        })
    except Exception as e:
        return api_internal_error(e)


@knowledge_base_bp.route('/api/plugin/annotations', methods=['GET'])
@api_key_required
def get_annotations():
    """获取页面的标注"""
    url = request.args.get('url')

    if not url:
        return jsonify({'success': False, 'error': 'URL parameter is required'}), 400

    try:
        annotations = get_annotations_by_url(g.user_id, url)

        # Format response
        formatted_annotations = []
        for ann in annotations:
            formatted_annotations.append({
                'id': ann['id'],
                'annotation_text': ann['annotation_text'],
                'xpath': ann['xpath'],
                'color': ann['color'],
                'note': ann['note'],
                'annotation_type': ann['annotation_type'],
                'created_at': ann['created_at']
            })

        return jsonify({
            'success': True,
            'annotations': formatted_annotations,
            'count': len(formatted_annotations)
        })
    except Exception as e:
        return api_internal_error(e)


@knowledge_base_bp.route('/api/plugin/recent', methods=['GET'])
@api_key_required
def get_recent_captures():
    """获取最近捕获的卡片"""
    from backend.models import get_cards_by_user

    limit = request.args.get('limit', 10, type=int)
    limit = min(limit, 50)  # Cap at 50

    try:
        cards = get_cards_by_user(g.user_id, limit=limit)

        # Format cards for response
        formatted_cards = []
        for card in cards:
            formatted_cards.append({
                'id': card['id'],
                'title': card['title'],
                'content': card['content'],
                'tags': card['tags'],  # Already parsed by get_cards_by_user
                'status': card['status'],
                'source': card['source'],
                'created_at': card['created_at']
            })

        return jsonify({
            'success': True,
            'cards': formatted_cards,
            'count': len(formatted_cards)
        })
    except Exception as e:
        return api_internal_error(e)
