"""个人伴侣的全屏对话、后台管理配置与私密 API。 - chat"""

import json
import queue
import threading

import logging
from flask import Response, current_app, jsonify, request, session, stream_with_context
from backend.auth_decorators import login_required
from backend.logger import log_error
from backend.models import (
    get_companion_settings,
    list_general_conversations,
    create_general_conversation,
    update_general_conversation,
)
from backend.services.companion.memory import classify_memory_category
from backend.services.companion.memory import submit_message_feedback as submit_agent_message_feedback
from backend.models.companion_memory import (
    list_agent_memories,
    list_agent_memory_logs,
    get_agent_memory,
    add_agent_memory,
    update_agent_memory,
    archive_agent_memory,
    AGENT_MEMORY_CATEGORIES,
)
from backend.services.companion.conversation import CompanionContentError
from backend.services.companion.conversation import get_companion_post
from backend.services.companion.conversation import conversation_payload
from backend.services.companion.conversation import chat_about_post
from backend.services.companion.conversation import general_conversation_payload
from backend.services.companion.conversation import chat_general
from backend.services.companion.llm import CompanionAINotConfigured
from backend.services.ai_stream_limit import ai_stream_limiter

from .blueprint import (
    companion_bp,
)

logger = logging.getLogger(__name__)


def _with_markdown_html(messages):
    from backend.utils.markdown_renderer import render_markdown

    out = []
    for msg in messages or []:
        item = dict(msg)
        if item.get('role') == 'assistant':
            item['content_html'] = render_markdown(item.get('content') or '')
            meta = dict(item.get('meta') or {})
            blind = meta.get('blind')
            if isinstance(blind, dict) and blind.get('reply'):
                blind_meta = dict(blind)
                blind_meta['reply_html'] = render_markdown(blind_meta['reply'])
                meta['blind'] = blind_meta
            item['meta'] = meta
        out.append(item)
    return out


def _with_result_html(result):
    from backend.utils.markdown_renderer import render_markdown

    payload = dict(result or {})
    if 'messages' in payload:
        payload['messages'] = _with_markdown_html(payload['messages'])
    if payload.get('answer'):
        payload['reply_html'] = render_markdown(payload['answer'])
    return payload


@companion_bp.route('/api/companion/messages/<int:message_id>/feedback', methods=['POST'])
@login_required
def api_companion_message_feedback(message_id):
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        result = submit_agent_message_feedback(
            user_id, message_id,
            action=data.get('action') or '',
            reason=str(data.get('reason') or ''),
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人伴侣消息反馈失败', user_id=user_id)
        return jsonify({'success': False, 'error': '反馈处理失败，请稍后再试'}), 500
    result = dict(result)
    if result.get('message'):
        result['message'] = _with_markdown_html([result['message']])[0]
    if result.get('reply'):
        from backend.utils.markdown_renderer import render_markdown
        result['reply_html'] = render_markdown(result['reply'])
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/agent-memories', methods=['GET'])
@login_required
def api_companion_agent_memories():
    user_id = session['user_id']
    try:
        active = list_agent_memories(user_id, status='active', limit=200)
        logs = list_agent_memory_logs(user_id, limit=80)
        superseded = list_agent_memories(user_id, status='superseded', limit=30)
    except Exception:
        active, logs, superseded = [], [], []
    from backend.services.companion.dream import get_core_profile
    from backend.models import get_memory_state
    return jsonify({
        'success': True, 'memories': active, 'logs': logs,
        'superseded': superseded, 'core_profile': get_core_profile(user_id),
        'last_dream_at': get_memory_state(user_id, 'last_dream_at', ''),
    })


@companion_bp.route('/api/companion/agent-memories', methods=['POST'])
@login_required
def api_companion_agent_memory_create():
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    content = str(data.get('content') or '').strip()
    raw_category = str(data.get('category') or '').strip()
    category = raw_category or classify_memory_category(content)
    if category not in AGENT_MEMORY_CATEGORIES:
        return jsonify({'success': False, 'error': '无效的记忆分类'}), 400
    if not content or len(content) > 300:
        return jsonify({'success': False, 'error': '记忆内容应为 1～300 字'}), 400
    try:
        mem_id, created = add_agent_memory(
            user_id, category=category, content=content,
            pinned=bool(data.get('pinned')), salience=7 if data.get('pinned') else 6,
            source='manual', actor='user', reason='后台手动添加',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({
        'success': True, 'created': created, 'memory': get_agent_memory(user_id, mem_id),
    }), (201 if created else 200)


@companion_bp.route('/api/companion/agent-memories/<int:memory_id>', methods=['PATCH'])
@login_required
def api_companion_agent_memory_update(memory_id):
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    if 'category' in data and data['category'] not in AGENT_MEMORY_CATEGORIES:
        return jsonify({'success': False, 'error': '无效的记忆分类'}), 400
    try:
        emb, emb_model = None, ''
        if data.get('content'):
            try:
                from backend.services.companion.memory import _embed_memory_text
                emb, emb_model = _embed_memory_text(user_id, str(data['content']))
            except Exception:
                emb, emb_model = None, ''
        updated = update_agent_memory(
            user_id, memory_id,
            embedding=emb, embedding_model=emb_model,
            content=data.get('content') if 'content' in data else None,
            category=data.get('category') if 'category' in data else None,
            pinned=data.get('pinned') if 'pinned' in data else None,
            salience=data.get('salience') if 'salience' in data else None,
            actor='user', reason='后台手动修改',
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not updated:
        return jsonify({'success': False, 'error': '记忆不存在'}), 404
    return jsonify({'success': True, 'memory': updated})


@companion_bp.route('/api/companion/agent-memories/dream', methods=['POST'])
@login_required
def api_companion_agent_memory_dream():
    """手动立即触发一次 Dreaming 记忆大整理（同步执行，完成后前端立即可见并可撤销）。"""
    from backend.services.companion.dream import run_memory_dream
    user_id = session['user_id']
    result = run_memory_dream(user_id, force=True)
    return jsonify({'success': True, **result})


@companion_bp.route('/api/companion/agent-memories/logs/<int:log_id>/rollback', methods=['POST'])
@login_required
def api_companion_agent_memory_log_rollback(log_id):
    """撤销某一条记忆变更日志（dream_batch 日志会整批回滚）。"""
    from backend.models import rollback_agent_memory_log
    user_id = session['user_id']
    ok = rollback_agent_memory_log(user_id, log_id)
    if not ok:
        return jsonify({'success': False, 'error': '这条记录不支持撤销，或状态已变化'}), 400
    return jsonify({'success': True})


@companion_bp.route('/api/companion/agent-memories/<int:memory_id>', methods=['DELETE'])
@login_required
def api_companion_agent_memory_delete(memory_id):
    user_id = session['user_id']
    if not archive_agent_memory(user_id, memory_id, reason='后台手动忘掉', actor='user'):
        return jsonify({'success': False, 'error': '记忆不存在'}), 404
    return jsonify({'success': True})


@companion_bp.route('/api/companion/conversation', methods=['GET'])
@login_required
def api_companion_conversation():
    post_id = request.args.get('post_id', type=int)
    limit = request.args.get('limit', default=100, type=int)
    if not post_id:
        return jsonify({'success': False, 'error': '缺少记录 ID'}), 400
    try:
        post = get_companion_post(session['user_id'], post_id)
        payload = conversation_payload(session['user_id'], post_id, limit=limit or 100)
    except CompanionContentError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 404
    return jsonify({
        'success': True,
        'post': {
            'id': post['id'], 'title': post['title'], 'url': post['url'],
            'excerpt': post['excerpt'], 'created_at': post['created_at'],
        },
        **_with_result_html(payload),
    })


@companion_bp.route('/api/companion/conversation', methods=['POST'])
@login_required
def api_companion_chat():
    data = request.get_json(silent=True) or {}
    post_id = data.get('post_id') if isinstance(data, dict) else None
    if isinstance(post_id, bool) or not isinstance(post_id, int) or post_id <= 0:
        return jsonify({'success': False, 'error': '无效的记录 ID'}), 400
    images, ok_imgs = _valid_images_arg(data.get('images'))
    if not ok_imgs:
        return jsonify({'success': False, 'error': '图片参数不正确（最多 6 个地址）'}), 400
    try:
        result = chat_about_post(
            session['user_id'],
            post_id,
            message=data.get('message') or '',
            mode=data.get('mode') or 'understand',
            blind=bool(data.get('blind')),
            images=images,
        )
    except (CompanionContentError, CompanionAINotConfigured, ValueError) as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人伴侣文章对话失败', user_id=session['user_id'])
        return jsonify({'success': False, 'error': '伴侣暂时无法回应，请稍后重试'}), 500
    return jsonify({'success': True, **_with_result_html(result)})


def _valid_images_arg(raw):
    if raw is None:
        return None, True
    if not isinstance(raw, list) or len(raw) > 6:
        return None, False
    if any(not isinstance(u, str) or not u.strip() for u in raw):
        return None, False
    return raw, True


@companion_bp.route('/api/companion/upload-image', methods=['POST'])
@login_required
def api_companion_upload_image():
    """上传一张聊天图片供多模态对话看图；存到 static/uploads/companion/<user_id>/ 下。"""
    import uuid as _uuid
    from pathlib import Path as _Path
    from PIL import Image, ImageOps, UnidentifiedImageError
    from backend.config import BASE_DIR

    file = request.files.get('image') or request.files.get('file')
    if file is None or not file.filename:
        return jsonify({'success': False, 'error': '请选择要上传的图片'}), 400
    ext = _Path(file.filename).suffix.lower()
    if ext not in ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp'):
        return jsonify({'success': False, 'error': '仅支持 JPG / PNG / WebP / GIF / BMP 图片'}), 400

    user_id = int(session['user_id'])
    out_dir = _Path(BASE_DIR) / 'static' / 'uploads' / 'companion' / str(user_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_save = out_dir / f'{_uuid.uuid4().hex}.upload_tmp'
    final_name = f'{_uuid.uuid4().hex}.jpg'
    final_path = out_dir / final_name
    try:
        file.save(str(tmp_save))
        size = tmp_save.stat().st_size
        if size <= 0 or size > 15 * 1024 * 1024:
            return jsonify({'success': False, 'error': '图片大小需在 15MB 以内'}), 400
        try:
            with Image.open(tmp_save) as im:
                im.verify()
            with Image.open(tmp_save) as im:
                if im.width * im.height > 40_000_000:
                    return jsonify({'success': False, 'error': '图片分辨率过大，请压缩后再发'}), 400
                im = ImageOps.exif_transpose(im)
                if im.mode in ('RGBA', 'LA') or (im.mode == 'P' and 'transparency' in im.info):
                    rgba = im.convert('RGBA')
                    bg = Image.new('RGB', rgba.size, (255, 255, 255))
                    bg.paste(rgba, mask=rgba.split()[-1])
                    rgb = bg
                else:
                    rgb = im.convert('RGB')
                rgb.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
                rgb.save(str(final_path), format='JPEG', quality=90, optimize=True)
                width, height = rgb.size
        except (UnidentifiedImageError, OSError, ValueError):
            return jsonify({'success': False, 'error': '文件不是有效的图片或已损坏'}), 400
    finally:
        tmp_save.unlink(missing_ok=True)

    url = f'/static/uploads/companion/{user_id}/{final_name}'
    return jsonify({'success': True, 'url': url, 'width': width, 'height': height}), 201


def _valid_optional_thread_id(raw):
    if raw is None or raw == '':
        return None, True
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        return None, False
    return raw, True


@companion_bp.route('/api/companion/conversations', methods=['GET'])
@login_required
def api_companion_threads_list():
    return jsonify({'success': True, 'conversations': list_general_conversations(session['user_id'])})


@companion_bp.route('/api/companion/conversations', methods=['POST'])
@login_required
def api_companion_threads_create():
    data = request.get_json(silent=True) or {}
    title = data.get('title') if isinstance(data, dict) else None
    conv = create_general_conversation(session['user_id'], title or '新对话')
    return jsonify({
        'success': True, 'conversation': conv,
        'conversations': list_general_conversations(session['user_id']),
    }), 201


@companion_bp.route('/api/companion/conversations/<int:conversation_id>', methods=['PATCH'])
@login_required
def api_companion_threads_update(conversation_id):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    try:
        conv = update_general_conversation(
            session['user_id'], conversation_id,
            title=data.get('title') if 'title' in data else None,
            is_archived=bool(data['is_archived']) if 'is_archived' in data else None,
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not conv:
        return jsonify({'success': False, 'error': '对话话题不存在'}), 404
    return jsonify({
        'success': True, 'conversation': conv,
        'conversations': list_general_conversations(session['user_id']),
    })


@companion_bp.route('/api/companion/general-conversation', methods=['GET'])
@login_required
def api_companion_general_conversation():
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '伴侣还没有开启', 'disabled': True}), 400
    limit = request.args.get('limit', default=100, type=int)
    conversation_id = request.args.get('conversation_id', default=None, type=int)
    try:
        payload = general_conversation_payload(user_id, limit=limit or 100, conversation_id=conversation_id)
    except CompanionContentError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 404
    return jsonify({
        'success': True,
        'threads': list_general_conversations(user_id),
        **_with_result_html(payload),
    })


@companion_bp.route('/api/companion/general-conversation', methods=['POST'])
@login_required
def api_companion_general_chat():
    user_id = session['user_id']
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    conversation_id, ok_tid = _valid_optional_thread_id(data.get('conversation_id'))
    if not ok_tid:
        return jsonify({'success': False, 'error': '无效的话题 ID'}), 400
    images, ok_imgs = _valid_images_arg(data.get('images'))
    if not ok_imgs:
        return jsonify({'success': False, 'error': '图片参数不正确（最多 6 个地址）'}), 400
    try:
        result = chat_general(
            user_id,
            message=data.get('message') or '',
            mode=data.get('mode') or 'understand',
            compact=bool(data.get('compact')),
            blind=bool(data.get('blind')),
            conversation_id=conversation_id,
            images=images,
        )
    except (CompanionContentError, CompanionAINotConfigured, ValueError) as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        log_error(exc, context='个人伴侣连续对话失败', user_id=user_id)
        return jsonify({'success': False, 'error': '伴侣暂时无法回应，请稍后重试'}), 500
    return jsonify({'success': True, **_with_result_html(result)})


@companion_bp.route('/api/companion/chat/stream', methods=['POST'])
@login_required
def api_companion_chat_stream():
    """SSE 流式对话：事件格式 data: {"type": "status|delta|done|error", ...}\n\n。"""
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    user_id = session['user_id']
    post_id = data.get('post_id')
    if post_id is not None and (isinstance(post_id, bool) or not isinstance(post_id, int) or post_id <= 0):
        return jsonify({'success': False, 'error': '无效的记录 ID'}), 400
    message = str(data.get('message') or '')
    mode = data.get('mode') or 'understand'
    compact = bool(data.get('compact'))
    blind = bool(data.get('blind'))
    if mode not in ('chat', 'understand', 'clarify', 'perspective', 'decision'):
        return jsonify({'success': False, 'error': '不支持的交流方式'}), 400
    if len(message.strip()) > 4000:
        return jsonify({'success': False, 'error': '这条消息不能超过 4000 字'}), 400
    conversation_id, ok_tid = _valid_optional_thread_id(data.get('conversation_id'))
    if not ok_tid:
        return jsonify({'success': False, 'error': '无效的话题 ID'}), 400
    images, ok_imgs = _valid_images_arg(data.get('images'))
    if not ok_imgs:
        return jsonify({'success': False, 'error': '图片参数不正确（最多 6 个地址）'}), 400
    if not get_companion_settings(user_id)['enabled']:
        return jsonify({'success': False, 'error': '请先在伴侣设置中开启功能'}), 400

    if not ai_stream_limiter.try_acquire(user_id):
        return jsonify({
            'success': False,
            'error': '当前进行中的 AI 对话较多，请等正在生成的回复完成后再试'
        }), 429, {'Retry-After': '5'}

    app = current_app._get_current_object()
    events = queue.Queue()

    def on_event(ev):
        events.put(ev)

    def worker():
        with app.app_context():
            try:
                if post_id:
                    result = chat_about_post(
                        user_id, post_id, message=message, mode=mode, blind=blind, on_event=on_event, images=images)
                else:
                    result = chat_general(
                        user_id, message=message, mode=mode, compact=compact, blind=blind,
                        on_event=on_event, conversation_id=conversation_id, images=images)
                events.put({'type': 'done', 'data': _with_result_html(result)})
            except (CompanionContentError, CompanionAINotConfigured, ValueError) as exc:
                events.put({'type': 'error', 'error': str(exc), 'recoverable': False})
            except Exception as exc:
                logger.warning('SSE 对话流执行失败: %s', exc)
                events.put({'type': 'error', 'error': '伴侣暂时无法回应，请稍后重试', 'recoverable': True})

    released = False

    def release_once():
        nonlocal released
        if not released:
            released = True
            ai_stream_limiter.release(user_id)

    try:
        thread = threading.Thread(target=worker, name=f'companion-sse-{user_id}', daemon=True)
        thread.start()
    except Exception:
        release_once()
        raise

    def stream():
        from backend.utils.markdown_renderer import render_markdown

        stream_acc = ''
        pending_item = None
        try:
            yield ': connected\n\n'
            while True:
                if pending_item is not None:
                    item, pending_item = pending_item, None
                else:
                    try:
                        item = events.get(timeout=25)
                    except queue.Empty:
                        if thread.is_alive():
                            yield ': keepalive\n\n'
                            continue
                        try:
                            item = events.get_nowait()
                        except queue.Empty:
                            yield 'data: ' + json.dumps({
                                'type': 'error', 'error': '回应进程意外结束，已生成内容会自动尝试恢复',
                            }, ensure_ascii=False) + '\n\n'
                            break
                etype = item.get('type')
                if etype == 'delta':
                    pieces = [str(item.get('text') or '')]
                    while True:
                        try:
                            nxt = events.get_nowait()
                        except queue.Empty:
                            break
                        if nxt.get('type') == 'delta':
                            pieces.append(str(nxt.get('text') or ''))
                        else:
                            pending_item = nxt
                            break
                    chunk = ''.join(pieces)
                    stream_acc += chunk
                    yield 'data: ' + json.dumps({
                        'type': 'delta', 'text': chunk,
                        'html': render_markdown(stream_acc),
                    }, ensure_ascii=False) + '\n\n'
                    continue
                if etype == 'replace':
                    stream_acc = str(item.get('text') or '')
                    yield 'data: ' + json.dumps({
                        'type': 'replace', 'text': stream_acc,
                        'html': render_markdown(stream_acc),
                    }, ensure_ascii=False) + '\n\n'
                    continue
                if etype == 'done':
                    yield 'data: ' + json.dumps({'type': 'done', 'result': item['data']}, ensure_ascii=False) + '\n\n'
                    break
                if etype == 'error':
                    yield 'data: ' + json.dumps({
                        'type': 'error', 'error': item.get('error'),
                        'recoverable': item.get('recoverable', True) is not False,
                    }, ensure_ascii=False) + '\n\n'
                    break
                yield 'data: ' + json.dumps(item, ensure_ascii=False) + '\n\n'
        finally:
            release_once()

    resp = Response(
        stream_with_context(stream()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache, no-transform',
            'X-Accel-Buffering': 'no',
        },
    )
    # 覆盖正常消费完、客户端提前断开以及 Flask 未迭代直接关闭响应等路径
    resp.call_on_close(release_once)
    return resp
