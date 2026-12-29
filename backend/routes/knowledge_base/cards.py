"""卡片与批注管理 API（/api/cards、/api/card/*）。"""

from . import knowledge_base_bp  # noqa: F401
from flask import request
from flask import jsonify
from flask import session
from backend.auth_decorators import login_required
from backend.models import create_card
from backend.models import get_card_by_id
from backend.models import get_cards_by_user
from backend.models import update_card_status
from backend.models import update_card
from backend.models import delete_card
from backend.models import merge_cards_to_post
from backend.models import get_user_ai_config
from backend.models import ai_merge_cards_to_post
from backend.models import get_category_by_id
from backend.models import get_db_context
from backend.logger import log_operation
from backend.logger import api_internal_error
from ._shared import validate_content_length


@knowledge_base_bp.route('/api/cards', methods=['POST'])
@login_required
def api_create_card():
    """Session 版建卡片端点（编辑器/扩展建卡片使用）

    JSON {title, content, source_url?} -> create_card(source='share', status='idea')
    """
    data = request.get_json(silent=True) or {}
    title = (data.get('title') or '').strip()
    content = data.get('content') or ''
    source_url = data.get('source_url') or ''

    if not content.strip():
        return jsonify({'success': False, 'error': '内容不能为空'}), 400

    valid, error_msg = validate_content_length(content)
    if not valid:
        return jsonify({'success': False, 'error': error_msg}), 413

    if not title:
        title = content.strip()[:50]

    try:
        card_id = create_card(
            user_id=session['user_id'],
            title=title,
            content=content,
            tags=[],
            status='idea',
            source='share',
            source_url=source_url or None
        )

        log_operation(session['user_id'], session.get('username', 'Unknown'),
                      '建卡片', f'卡片ID: {card_id}')

        return jsonify({'success': True, 'id': card_id}), 201
    except Exception as e:
        return api_internal_error(e)


@knowledge_base_bp.route('/api/cards', methods=['GET'])
@login_required
def card_list():
    """获取当前用户的卡片列表。"""
    status = request.args.get('status')
    limit = request.args.get('limit', type=int)
    query = (request.args.get('q') or '').strip().lower()

    cards = get_cards_by_user(session['user_id'], status=status, limit=limit)
    if query:
        cards = [
            card for card in cards
            if query in (card.get('title') or '').lower()
            or query in (card.get('content') or '').lower()
            or any(query in str(tag).lower() for tag in (card.get('tags') or []))
        ]
    return jsonify({
        'success': True,
        'cards': cards,
        'count': len(cards)
    })


@knowledge_base_bp.route('/api/cards/<int:card_id>', methods=['GET', 'PUT', 'DELETE'])
@login_required
def card_detail(card_id):
    """卡片详情API"""
    card = get_card_by_id(card_id)

    if not card or card['user_id'] != session['user_id']:
        return jsonify({'success': False, 'error': '卡片不存在'}), 404

    if request.method == 'PUT':
        data = request.get_json()
        update_card(
            card_id,
            title=data.get('title'),
            content=data.get('content'),
            tags=data.get('tags'),
            status=data.get('status')
        )
        return jsonify({'success': True})

    elif request.method == 'DELETE':
        delete_card(card_id)
        return jsonify({'success': True})

    return jsonify({'success': True, 'card': card})


@knowledge_base_bp.route('/api/cards/<int:card_id>/status', methods=['PUT'])
@login_required
def card_status(card_id):
    """更新卡片状态"""
    card = get_card_by_id(card_id)

    if not card or card['user_id'] != session['user_id']:
        return jsonify({'success': False, 'error': '卡片不存在'}), 404

    data = request.get_json()
    new_status = data.get('status')

    if new_status not in ['idea', 'draft', 'incubating', 'published']:
        return jsonify({'success': False, 'error': '无效的状态'}), 400

    update_card_status(card_id, new_status)
    log_operation(session['user_id'], session.get('username', 'Unknown'),
                  '更新卡片状态', f'卡片ID: {card_id}, 新状态: {new_status}')

    return jsonify({'success': True})


@knowledge_base_bp.route('/api/cards/merge', methods=['POST'])
@login_required
def merge_cards():
    """合并卡片到文章"""
    data = request.get_json()
    card_ids = data.get('card_ids', [])
    action = data.get('action', 'create_post')
    post_id = data.get('post_id')

    if not card_ids:
        return jsonify({'success': False, 'error': '请选择要合并的卡片'}), 400

    try:
        if action == 'create_post':
            post_id = merge_cards_to_post(card_ids, session['user_id'])
        elif action == 'append_post':
            if not post_id:
                return jsonify({'success': False, 'error': '请指定目标文章'}), 400
            post_id = merge_cards_to_post(card_ids, session['user_id'], post_id)
        else:
            return jsonify({'success': False, 'error': '无效的操作'}), 400

        log_operation(session['user_id'], session.get('username', 'Unknown'),
                      '合并卡片', f'卡片IDs: {card_ids} -> 文章ID: {post_id}')

        return jsonify({'success': True, 'post_id': post_id})

    except PermissionError as e:
        return jsonify({'success': False, 'error': str(e)}), 403
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        return api_internal_error(e)


@knowledge_base_bp.route('/api/cards/generate-tags', methods=['POST'])
@login_required
def generate_card_tags():
    """AI生成卡片标签"""
    from backend.ai_services import TagGenerator

    data = request.get_json()
    card_id = data.get('card_id')

    if not card_id:
        return jsonify({'success': False, 'error': '卡片ID不能为空'}), 400

    # Get card
    card = get_card_by_id(card_id)
    if not card or card['user_id'] != session['user_id']:
        return jsonify({'success': False, 'error': '卡片不存在'}), 404

    # Get user AI config
    user_ai_config = get_user_ai_config(session['user_id'])

    if not user_ai_config or not user_ai_config.get('ai_tag_generation_enabled', False):
        return jsonify({'success': False, 'error': 'AI标签生成功能未启用'}), 503

    try:
        # Generate tags using existing TagGenerator
        title = card['title'] or '无标题'
        content = card['content']

        result = TagGenerator.generate_for_post(
            title=title,
            content=content,
            user_config=user_ai_config,
            max_tags=5
        )

        if result and result.get('tags'):
            # Update card with generated tags
            update_card(card_id, tags=result['tags'])

            log_operation(session['user_id'], session.get('username', 'Unknown'),
                         'AI生成卡片标签', f'卡片ID: {card_id}, 标签: {result["tags"]}')

            return jsonify({
                'success': True,
                'tags': result['tags'],
                'tokens_used': result.get('tokens_used', 0)
            })
        else:
            return jsonify({'success': False, 'error': '标签生成失败'}), 500

    except ValueError as e:
        # AI service unavailable or not configured
        return jsonify({'success': False, 'error': str(e)}), 503
    except Exception as e:
        return api_internal_error(e)


@knowledge_base_bp.route('/api/cards/ai-merge', methods=['POST'])
@login_required
def ai_merge_cards():
    """AI合并卡片"""
    data = request.get_json()
    card_ids = data.get('card_ids', [])
    merge_style = data.get('merge_style', 'comprehensive')

    if not card_ids:
        return jsonify({'success': False, 'error': '请选择要合并的卡片'}), 400

    # Get user AI config
    user_ai_config = get_user_ai_config(session['user_id'])

    if not user_ai_config or not user_ai_config.get('ai_tag_generation_enabled', False):
        return jsonify({'success': False, 'error': 'AI功能未启用，请先在设置中配置'}), 400

    try:
        category_id = data.get('category_id')
        try:
            cat = get_category_by_id(int(category_id))
        except (TypeError, ValueError):
            cat = None
        if not cat or cat.get('space') != 'knowledge':
            return jsonify({'success': False, 'error': '请选择有效的知识库目标目录'}), 400

        result = ai_merge_cards_to_post(
            card_ids=card_ids,
            user_id=session['user_id'],
            user_config=user_ai_config,
            merge_style=merge_style
        )
        with get_db_context() as conn:
            conn.execute('UPDATE posts SET category_id = ? WHERE id = ?', (cat['id'], result['post_id']))
            conn.commit()

        log_operation(session['user_id'], session.get('username', 'Unknown'),
                     'AI合并卡片', f'卡片IDs: {card_ids} -> 文章ID: {result["post_id"]}')

        return jsonify({
            'success': True,
            'post_id': result['post_id'],
            'title': result['title'],
            'outline': result.get('outline', ''),
            'tags': result.get('tags', []),
            'tokens_used': result.get('tokens_used', 0)
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return api_internal_error(e)


@knowledge_base_bp.route('/api/card/<int:card_id>/convert-to-post', methods=['POST'])
@login_required
def convert_card_to_post(card_id):
    """将卡片转换为文章"""
    from backend.models import get_card_by_id, create_post, get_category_by_name, create_category, delete_card

    # 获取卡片
    card = get_card_by_id(card_id)
    if not card:
        return jsonify({'success': False, 'error': '卡片不存在'}), 404

    # 检查权限
    current_user_id = session.get('user_id')
    if card['user_id'] != current_user_id:
        return jsonify({'success': False, 'error': '无权操作此卡片'}), 403

    try:
        # 获取或创建"转载"分类
        category = get_category_by_name('转载')
        if not category:
            category_id = create_category('转载')
        else:
            category_id = category['id']

        # 创建已发布的文章（卡片正文是文本/Markdown，按 Markdown 渲染）
        post_id = create_post(
            title=card['title'] or '未命名',
            content=card['content'],
            is_published=True,
            category_id=category_id,
            author_id=current_user_id,
            content_format='markdown'
        )

        # 删除原卡片
        delete_card(card_id)

        log_operation(current_user_id, 'card_convert',
                      '卡片转换为文章', f'卡片ID: {card_id}, 文章ID: {post_id}')

        return jsonify({
            'success': True,
            'post_id': post_id,
            'message': '卡片已成功转换为文章'
        })

    except Exception as e:
        import traceback
        traceback.print_exc()
        return api_internal_error(e)
