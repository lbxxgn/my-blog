"""自动保存暂存快照 API 路由（内部防丢稿机制；业务草稿是 posts.is_published=0）"""
from flask import Blueprint, request, jsonify, session
from backend.auth_decorators import login_required
from backend.logger import api_internal_error
from backend.models.draft import (
    save_draft,
    get_drafts,
    get_draft,
    update_draft,
    resolve_conflict,
    delete_draft,
)

drafts_bp = Blueprint('drafts', __name__)

@drafts_bp.route('/api/drafts', methods=['POST'])
@login_required
def api_save_draft():
    """保存草稿"""
    try:
        data = request.get_json()
        user_id = session['user_id']

        if not data.get('post_id'):
            return jsonify({
                'success': False,
                'code': 'post_id_required',
                'error': '未保存到内容库的新建内容不做服务端快照，请在本地暂存或先保存为草稿',
            }), 400

        result = save_draft(
            user_id=user_id,
            post_id=data.get('post_id'),
            title=data.get('title', ''),
            content=data.get('content', ''),
            category_id=data.get('category_id'),
            tags=data.get('tags', []),
            device_info=data.get('device_info', ''),
            content_format=data.get('content_format', 'html'),
            access_level=data.get('access_level', 'public'),
            device_token=data.get('device_token', '')
        )

        if result['success']:
            return jsonify(result), 200
        return jsonify(result), (400 if result.get('code') else 500)

    except Exception as e:
        return api_internal_error(e)

@drafts_bp.route('/api/drafts', methods=['GET'])
@login_required
def api_get_drafts():
    """获取草稿列表"""
    try:
        post_id = request.args.get('post_id', type=int)
        user_id = session['user_id']

        drafts = get_drafts(user_id, post_id)
        return jsonify({'success': True, 'drafts': drafts}), 200

    except Exception as e:
        return api_internal_error(e)

@drafts_bp.route('/api/drafts/<int:draft_id>', methods=['GET'])
@login_required
def api_get_draft(draft_id):
    """获取单个草稿"""
    try:
        draft = get_draft(draft_id, user_id=session['user_id'])
        if not draft:
            return jsonify({'success': False, 'error': '草稿不存在'}), 404

        payload = {'success': True, 'draft': draft}
        payload.update(draft)
        return jsonify(payload), 200

    except Exception as e:
        return api_internal_error(e)

@drafts_bp.route('/api/drafts/<int:draft_id>', methods=['PUT'])
@login_required
def api_update_draft(draft_id):
    """更新草稿"""
    try:
        data = request.get_json() or {}
        user_id = session['user_id']
        current = get_draft(draft_id, user_id=user_id)

        if not current:
            return jsonify({'success': False, 'error': '草稿不存在'}), 404

        client_version = data.get('client_version')
        server_version = data.get('server_version')
        if client_version and server_version and client_version != server_version:
            return jsonify({
                'success': False,
                'error': '检测到版本冲突',
                'status': 'conflict',
                'draft': current
            }), 409

        updated = update_draft(
            draft_id=draft_id,
            user_id=user_id,
            title=data.get('title', current.get('title', '')),
            content=data.get('content', current.get('content', '')),
            category_id=data.get('category_id', current.get('category_id')),
            tags=data.get('tags', current.get('tags', [])),
            content_format=data.get('content_format', current.get('content_format')),
            access_level=data.get('access_level', current.get('access_level'))
        )

        if not updated:
            return jsonify({'success': False, 'error': '草稿不存在'}), 404

        payload = {'success': True, 'draft': updated}
        payload.update(updated)
        return jsonify(payload), 200

    except Exception as e:
        return api_internal_error(e)

@drafts_bp.route('/api/drafts/resolve', methods=['POST'])
@login_required
def api_resolve_conflict():
    """解决草稿冲突"""
    try:
        data = request.get_json() or {}

        if 'resolution' in data and 'draft_id' in data:
            resolution = data.get('resolution')
            draft = get_draft(data['draft_id'], user_id=session['user_id'])
            if not draft:
                return jsonify({'success': False, 'error': '草稿不存在'}), 404

            if resolution == 'use_client':
                updated = update_draft(
                    draft_id=data['draft_id'],
                    user_id=session['user_id'],
                    title=draft.get('title', ''),
                    content=data.get('client_content', draft.get('content', '')),
                    category_id=draft.get('category_id'),
                    tags=draft.get('tags', [])
                )
                return jsonify({'success': True, 'draft': updated}), 200

            return jsonify({'success': True, 'draft': draft}), 200

        result = resolve_conflict(
            conflict_draft_id=data['conflict_draft_id'],
            current_draft_id=data['current_draft_id'],
            action=data['action'],
            merged_data=data.get('merged_data'),
            user_id=session['user_id']
        )

        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 500

    except Exception as e:
        return api_internal_error(e)

@drafts_bp.route('/api/drafts/<int:draft_id>', methods=['DELETE'])
@login_required
def api_delete_draft(draft_id):
    """删除草稿"""
    try:
        user_id = session['user_id']
        result = delete_draft(draft_id, user_id)

        if result['success']:
            return jsonify(result), 200
        else:
            return jsonify(result), 500

    except Exception as e:
        return api_internal_error(e)
