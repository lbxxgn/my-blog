"""个人智能体页面与 API：日常速记事件流、语音转写、目标、提醒、定时简报、推送与运行审计。"""

import logging
import os
from pathlib import Path
import uuid

from flask import Blueprint, g, jsonify, render_template, request, send_file, session

from backend.auth_decorators import api_key_required, login_required
from backend.config import BASE_DIR
from backend.models import get_companion_settings, update_companion_settings
from backend.models.agent_platform import (
    add_agent_reminder,
    add_goal,
    get_agent_preferences,
    get_agent_reminder,
    get_goal,
    get_agent_run_summary,
    list_agent_reminders,
    list_agent_runs,
    list_goals,
    update_agent_preferences,
    update_agent_reminder_status,
    update_goal,
)
from backend.services.agent.briefings import BRIEFING_KINDS, generate_agent_briefing
from backend.services.agent.notify import send_user_notification
from backend.models.db import get_db_context
from backend.services.agent.notes import (
    create_quick_note,
    get_unified_note_item,
    list_unified_notes,
    update_quick_note,
)

logger = logging.getLogger(__name__)

agent_bp = Blueprint('agent', __name__)

ALLOWED_AUDIO_EXTS = {'.webm', '.mp4', '.m4a', '.mp3', '.wav', '.ogg', '.aac', '.caf'}
MAX_AUDIO_BYTES = 25 * 1024 * 1024


def _audio_dir():
    p = Path(BASE_DIR) / 'static' / 'uploads' / 'journal_audio'
    p.mkdir(parents=True, exist_ok=True)
    return p


def _public_journal(entry):
    if not entry:
        return None
    item = dict(entry)
    has_audio = bool(item.get('audio_path'))
    item.pop('audio_path', None)
    item['has_audio'] = has_audio
    item['audio_url'] = f"/api/agent/voice/{item['id']}/audio" if has_audio else ''
    return item


def _migration_warning():
    from backend.routes.companion.pages import _pending_migration_versions
    return _pending_migration_versions()


@agent_bp.route('/agent')
@login_required
def agent_page():
    user_id = session['user_id']
    prefs = get_agent_preferences(user_id)
    asr_cfg_safe = _safe_asr_info(user_id)
    return render_template(
        'agent.html',
        today=os.environ.get('_AGENT_TEST_DATE') or _today_local_str(),
        prefs=prefs,
        companion_enabled=get_companion_settings(user_id).get('enabled', False),
        asr_model_name=asr_cfg_safe['model'],
        migration_pending=_migration_warning(),
    )


def _today_local_str():
    from backend.utils.timezone import local_now
    return local_now().strftime('%Y-%m-%d')


def _safe_asr_info(user_id):
    from backend.ai_services.asr import get_asr_config
    cfg = get_asr_config(user_id)
    return {'model': cfg['model'], 'base_url': cfg['base_url'], 'configured': bool(cfg['api_key'])}


@agent_bp.route('/api/agent/overview', methods=['GET'])
@login_required
def api_agent_overview():
    user_id = session['user_id']
    prefs = get_agent_preferences(user_id)
    settings = get_companion_settings(user_id)
    return jsonify({
        'success': True,
        'prefs': prefs,
        'fast_model': settings.get('fast_model') or '',
        'reason_model': settings.get('reason_model') or '',
        'asr': _safe_asr_info(user_id),
        'goals': list_goals(user_id, limit=50),
        'reminders': list_agent_reminders(user_id, status=['pending', 'sending'], limit=30),
        'run_summary': get_agent_run_summary(user_id, days=7),
        'recent_runs': list_agent_runs(user_id, limit=15),
        'companion_enabled': settings.get('enabled', False),
        'migration_pending': _migration_warning(),
    })


@agent_bp.route('/api/agent/journal', methods=['GET'])
@api_key_required
def api_agent_journal_list():
    user_id = g.user_id
    date_arg = request.args.get('date', '').strip()
    start_date = request.args.get('start_date', '').strip() or (date_arg or None)
    end_date = request.args.get('end_date', '').strip() or (date_arg or None)
    limit = min(max(request.args.get('limit', 100, type=int) or 100, 1), 500)
    desc = request.args.get('desc', '1') in ('1', 'true', 'True')
    try:
        entries = list_unified_notes(user_id, start_date=start_date, end_date=end_date, limit=limit, desc=desc)
    except ValueError:
        return jsonify({'success': False, 'error': '日期格式不正确（YYYY-MM-DD）'}), 400
    return jsonify({
        'success': True,
        'entries': entries,
        'date': date_arg or start_date or '',
        'today': _today_local_str(),
    })


@agent_bp.route('/api/agent/journal', methods=['POST'])
@api_key_required
def api_agent_journal_create():
    user_id = g.user_id
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    content = str(data.get('content') or '').strip()
    if not content:
        return jsonify({'success': False, 'error': '记录内容不能为空'}), 400
    try:
        entry_id, _ = create_quick_note(
            user_id, content,
            kind=str(data.get('kind') or 'moment'),
            mood=str(data.get('mood') or ''),
            energy=data.get('energy'),
            tags=data.get('tags') if isinstance(data.get('tags'), list) else None,
            entry_date=data.get('entry_date') or None,
            access_level=str(data.get('access_level') or 'private'),
            source=str(data.get('source') or 'note')[:20],
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    entry = get_unified_note_item(user_id, entry_id, origin='post')
    return jsonify({'success': True, 'created': True, 'entry': entry}), 201


@agent_bp.route('/api/agent/journal/<int:entry_id>', methods=['PATCH'])
@login_required
def api_agent_journal_update(entry_id):
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    origin = str(data.get('origin') or '').strip()
    if not origin:
        from backend.models.agent_platform import get_journal_entry
        origin = 'journal' if get_journal_entry(user_id, entry_id) else 'post'
    try:
        entry = update_quick_note(
            user_id, entry_id, origin=origin,
            content=data.get('clean_text') if 'clean_text' in data else data.get('content'),
            mood=data.get('mood') if 'mood' in data else None,
            tags=data.get('tags') if isinstance(data.get('tags'), list) else None,
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not entry:
        return jsonify({'success': False, 'error': '记录不存在'}), 404
    return jsonify({'success': True, 'entry': entry})


@agent_bp.route('/api/agent/transcribe', methods=['POST'])
@login_required
def api_agent_transcribe():
    """只把上传的语音转成文字并轻整理，返回文本给编辑器预览；不写入任何数据库表，临时文件即删。"""
    import tempfile
    audio = request.files.get('audio') or request.files.get('file')
    if audio is None or not audio.filename:
        return jsonify({'success': False, 'error': '请上传音频文件（字段名 audio）'}), 400
    ext = Path(audio.filename).suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        return jsonify({'success': False, 'error': f'不支持的音频格式 {ext}'}), 400

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
            tmp_path = tf.name
        audio.save(tmp_path)
        size = Path(tmp_path).stat().st_size
        if size > MAX_AUDIO_BYTES:
            return jsonify({'success': False, 'error': '音频文件超过 25MB 上限'}), 400
        if size == 0:
            return jsonify({'success': False, 'error': '音频文件为空'}), 400

        from backend.ai_services.asr import structure_journal_transcript, transcribe_audio
        try:
            raw_text = transcribe_audio(tmp_path, user_id=session['user_id'])
        except Exception as exc:
            logger.warning('语音转写失败 user=%s: %s', session['user_id'], exc)
            return jsonify({'success': False, 'error': f'语音识别失败：{str(exc)[:160]}'}), 502

        structured = {'clean_text': raw_text, 'mood': '', 'energy': None, 'tags': []}
        if request.form.get('structure', '0') != '0':
            structured, _usage = structure_journal_transcript(session['user_id'], raw_text)
        return jsonify({
            'success': True, 'raw_text': raw_text,
            'clean_text': structured['clean_text'], 'mood': structured['mood'],
            'energy': structured['energy'], 'tags': structured['tags'],
        })
    finally:
        if tmp_path:
            Path(tmp_path).unlink(missing_ok=True)


@agent_bp.route('/api/agent/voice', methods=['POST'])
@api_key_required
def api_agent_voice_upload():
    user_id = g.user_id
    audio = request.files.get('audio') or request.files.get('file')
    if audio is None or not audio.filename:
        return jsonify({'success': False, 'error': '请上传音频文件（字段名 audio）'}), 400
    ext = Path(audio.filename).suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTS:
        return jsonify({'success': False, 'error': f'不支持的音频格式 {ext}'}), 400

    filename = f"{uuid.uuid4().hex}{ext}"
    save_path = _audio_dir() / filename
    audio.save(str(save_path))
    try:
        size = save_path.stat().st_size
        if size > MAX_AUDIO_BYTES:
            save_path.unlink(missing_ok=True)
            return jsonify({'success': False, 'error': '音频文件超过 25MB 上限'}), 400
        if size == 0:
            save_path.unlink(missing_ok=True)
            return jsonify({'success': False, 'error': '音频文件为空'}), 400

        from backend.ai_services.asr import structure_journal_transcript, transcribe_audio
        try:
            raw_text = transcribe_audio(str(save_path), user_id=user_id)
        except Exception as exc:
            logger.warning('语音转写失败 user=%s file=%s: %s', user_id, filename, exc)
            save_path.unlink(missing_ok=True)
            return jsonify({'success': False, 'error': f'语音识别失败：{str(exc)[:160]}'}), 502

        kind = request.form.get('kind') or 'moment'
        entry_date = request.form.get('entry_date') or None
        structured = {'clean_text': raw_text, 'mood': '', 'energy': None, 'tags': []}
        if request.form.get('structure', '1') != '0':
            structured, _usage = structure_journal_transcript(user_id, raw_text)
        try:
            entry_id, created = create_quick_note(
                user_id, structured['clean_text'], entry_date=entry_date, kind=kind,
                raw_text=raw_text, mood=structured['mood'], energy=structured['energy'],
                tags=structured['tags'], audio_path=filename, source='voice',
                access_level='private',
            )
        except ValueError as exc:
            save_path.unlink(missing_ok=True)
            return jsonify({'success': False, 'error': str(exc)}), 400
        entry = get_unified_note_item(user_id, entry_id, origin='post')
        return jsonify({
            'success': True, 'created': created, 'entry': entry, 'raw_text': raw_text,
        }), 201
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@agent_bp.route('/api/agent/note-audio/<int:post_id>', methods=['GET'])
@login_required
def api_agent_note_audio(post_id):
    with get_db_context() as conn:
        row = conn.execute('SELECT author_id, metadata FROM posts WHERE id = ? AND deleted_at IS NULL',
                           (post_id,)).fetchone()
    if not row or row['author_id'] != session['user_id']:
        return jsonify({'success': False, 'error': '音频不存在或无权访问'}), 404
    import json as _json
    name = ''
    try:
        name = (_json.loads(row['metadata'] or '{}') or {}).get('audio_path') or ''
    except ValueError:
        name = ''
    if not name or Path(name).name != name or '..' in name:
        return jsonify({'success': False, 'error': '音频不存在'}), 404
    path = _audio_dir() / name
    if not path.exists():
        return jsonify({'success': False, 'error': '音频文件已清理'}), 404
    return send_file(str(path), conditional=True)


@agent_bp.route('/api/agent/goals', methods=['POST'])
@login_required
def api_agent_goal_create():
    data = request.get_json(silent=True) or {}
    try:
        gid, created = add_goal(
            session['user_id'], data.get('title'),
            horizon=str(data.get('horizon') or 'quarter'), status='active',
            metric=str(data.get('metric') or ''), target_value=data.get('target_value'),
            end_at=data.get('end_at'),
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'created': created, 'goal': get_goal(session['user_id'], gid)}), 201


@agent_bp.route('/api/agent/goals/<int:goal_id>', methods=['PATCH'])
@login_required
def api_agent_goal_update(goal_id):
    data = request.get_json(silent=True) or {}
    try:
        goal = update_goal(
            session['user_id'], goal_id,
            status=data.get('status'), title=data.get('title'),
            target_value=data.get('target_value'), current_value=data.get('current_value'),
            append_note=data.get('note') or data.get('progress_note'),
        )
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not goal:
        return jsonify({'success': False, 'error': '目标不存在'}), 404
    return jsonify({'success': True, 'goal': goal})


@agent_bp.route('/api/agent/goals/<int:goal_id>/confirm', methods=['POST'])
@login_required
def api_agent_goal_confirm(goal_id):
    user_id = session['user_id']
    goal = get_goal(user_id, goal_id)
    if not goal:
        return jsonify({'success': False, 'error': '目标不存在'}), 404
    data = request.get_json(silent=True) or {}
    approve = bool(data.get('approve', True))
    updated = update_goal(
        user_id, goal_id,
        status='active' if approve else 'dropped',
        append_note='你确认了这条目标提案，正式启用' if approve else '你忽略了这条目标提案',
    )
    return jsonify({'success': True, 'goal': updated})


@agent_bp.route('/api/agent/reminders', methods=['POST'])
@login_required
def api_agent_reminder_create():
    data = request.get_json(silent=True) or {}
    try:
        rid, created = add_agent_reminder(
            session['user_id'], data.get('content'), data.get('remind_at'), source='web')
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    rem = get_agent_reminder(rid)
    from backend.utils.timezone import utc_to_local
    rem['remind_local'] = utc_to_local(rem['remind_at'], fmt='%Y-%m-%d %H:%M')
    return jsonify({'success': True, 'created': created, 'reminder': rem}), (201 if created else 200)


@agent_bp.route('/api/agent/reminders/<int:reminder_id>', methods=['PATCH'])
@login_required
def api_agent_reminder_update(reminder_id):
    data = request.get_json(silent=True) or {}
    try:
        ok = update_agent_reminder_status(session['user_id'], reminder_id, str(data.get('status') or ''))
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    if not ok:
        return jsonify({'success': False, 'error': '提醒不存在或状态不可修改'}), 400
    return jsonify({'success': True})


@agent_bp.route('/api/agent/preferences', methods=['POST'])
@login_required
def api_agent_preferences_save():
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': '请求格式不正确'}), 400
    user_id = session['user_id']
    try:
        prefs = update_agent_preferences(user_id, **data)
        if 'fast_model' in data or 'reason_model' in data:
            current = get_companion_settings(user_id)
            settings = update_companion_settings(
                user_id,
                enabled=current['enabled'],
                include_private=current['include_private'],
                include_unpublished=current['include_unpublished'],
                fast_model=data.get('fast_model', current.get('fast_model', '')),
                reason_model=data.get('reason_model', current.get('reason_model', '')),
            )
            prefs['fast_model'] = settings.get('fast_model') or ''
            prefs['reason_model'] = settings.get('reason_model') or ''
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    return jsonify({'success': True, 'prefs': prefs})


@agent_bp.route('/api/agent/push-test', methods=['POST'])
@login_required
def api_agent_push_test():
    res = send_user_notification(
        session['user_id'], '✅ 个人智能体测试推送',
        '这是一条测试消息：收到它说明你的离线推送通道已经配通，简报和定时提醒会发到这里。',
    )
    return jsonify({'success': True, 'sent': bool(res.get('sent')), 'push': res})


@agent_bp.route('/api/agent/briefings/run', methods=['POST'])
@login_required
def api_agent_briefing_run():
    user_id = session['user_id']
    data = request.get_json(silent=True) or {}
    kind = str(data.get('kind') or 'morning').strip()
    if kind not in BRIEFING_KINDS:
        return jsonify({'success': False, 'error': '简报类型只能是 morning / evening / weekly'}), 400
    try:
        result = generate_agent_briefing(
            user_id, kind, push=bool(data.get('push', False)), save_to_chat=True)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400
    except Exception as exc:
        logger.warning('手动生成简报失败: %s', exc)
        return jsonify({'success': False, 'error': f'生成失败：{str(exc)[:200]}'}), 502
    return jsonify({'success': True, 'result': result})


@agent_bp.route('/api/agent/runs', methods=['GET'])
@login_required
def api_agent_runs_list():
    user_id = session['user_id']
    return jsonify({
        'success': True,
        'runs': list_agent_runs(user_id, limit=40),
        'summary': get_agent_run_summary(user_id, days=7),
    })
