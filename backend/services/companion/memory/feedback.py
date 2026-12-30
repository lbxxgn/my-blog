"""伴侣长期记忆：工具调用、向量检索、显式记忆指令、反思整理与回复反馈。 - feedback"""

import copy
import logging
from backend.models import (
    add_agent_memory,
    adjust_style_counters,
    get_companion_settings,
    set_companion_message_feedback,
    update_companion_message_reply,
)
from backend.models.companion_memory import get_db_context
from backend.services.companion.llm.memory import extract_style_lesson
from backend.services.companion.llm.memory import rewrite_companion_reply

from backend.services.companion.memory.tools import save_style_lesson

logger = logging.getLogger(__name__)


def _provider_for_user(user_id, provider=None):
    if provider is not None:
        return provider
    from backend.services.agent.models import resolve_role_provider
    return resolve_role_provider(user_id, 'reason', provider=None)


def _apply_chat_model_override(provider, model_name):
    model_name = (model_name or '').strip()
    if model_name and getattr(provider, 'model', None) != model_name and hasattr(provider, 'model'):
        cloned = copy.copy(provider)
        if hasattr(cloned, 'set_model'):
            cloned.set_model(model_name)
        else:
            cloned.model = model_name
        return cloned
    return provider


def submit_message_feedback(user_id, message_id, action, reason='', provider=None):
    action = str(action or '').strip().lower()
    reason = (reason or '').strip()[:300]
    if action not in ('up', 'down', 'rewrite', 'clear'):
        raise ValueError('不支持的反馈操作')

    if action == 'clear':
        msg = set_companion_message_feedback(user_id, message_id, '')
        if not msg:
            raise ValueError('消息不存在')
        return {'message': msg, 'lesson': ''}

    with get_db_context() as conn:
        cur_row = conn.execute(
            'SELECT feedback FROM companion_messages WHERE id = ?',
            (message_id,),
        ).fetchone()
    prev_feedback = (cur_row['feedback'] or '') if cur_row else ''

    msg = set_companion_message_feedback(user_id, message_id, 'down' if action in ('down', 'rewrite') else 'up')
    if not msg or msg['role'] != 'assistant':
        raise ValueError('只能对自己的伴侣回复给出反馈')
    if msg.get('kind') != 'message':
        raise ValueError('这条消息类型不支持此反馈')

    injected_ids = (msg.get('meta') or {}).get('injected_style_ids') or []

    if action == 'down':
        # 轻量点踩：零 LLM 秒回、绝不覆盖原回复正文，只记不满意标记与可选原因；首次由非 down 变 down 时归因扣一次
        if prev_feedback != 'down' and injected_ids:
            adjust_style_counters(user_id, injected_ids, harmful_delta=1)
        updated_msg = update_companion_message_reply(
            user_id, message_id, msg['content'],
            meta_patch={'feedback_reason': reason} if reason else {},
        ) or msg
        return {
            'message': {**updated_msg, 'feedback': 'down'}, 'lesson': '',
            'feedback': 'down',
            'toast': '收到，已记下这条不合你意；想换个说法可以点「重写这条」',
        }

    with get_db_context() as conn:
        prev_user_row = conn.execute(
            '''
            SELECT content FROM companion_messages
            WHERE conversation_id = ? AND id < ? AND role = 'user'
            ORDER BY id DESC LIMIT 1
            ''',
            (msg['conversation_id'], message_id),
        ).fetchone()
    prev_user = prev_user_row['content'] if prev_user_row else ''

    if action == 'up':
        content = (
            f'用户喜欢「{prev_user[:30]}」这类语境下简洁具体、不端着的回应方式'
            '（参考下面配好的好例子语感，不必照搬字面）'
        )
        mem_id, _ = add_agent_memory(
            user_id, category='style', content=content, salience=7, source='feedback',
            example_user=prev_user[:300], example_reply=msg['content'][:600],
            actor='feedback', reason='用户点赞回复',
        )
        reinforced = adjust_style_counters(user_id, injected_ids, helpful_delta=1)
        return {
            'message': msg, 'lesson': '',
            'feedback': 'up', 'toast': '记住这种感觉了，以后类似话题多往这个方向回',
            'style_example_id': mem_id, 'reinforced_styles': reinforced,
        }

    # action == 'rewrite'：用户显式点击重写时，才花模型重写 + 对比提炼说话经验
    settings = get_companion_settings(user_id)
    provider = _apply_chat_model_override(
        _provider_for_user(user_id, provider), settings.get('chat_model'),
    )

    with get_db_context() as conn:
        hist = conn.execute(
            '''
            SELECT role, content FROM companion_messages
            WHERE conversation_id = ? AND id < ? ORDER BY id DESC LIMIT 6
            ''',
            (msg['conversation_id'], message_id),
        ).fetchall()
    history_turns = [{'role': r['role'], 'content': r['content']} for r in reversed(hist)]

    usage_results = []
    rewrite, rewrite_usage = _rewrite_reply_compat(
        user_id, prev_user, msg['content'], history_turns=history_turns,
        reason=reason, persona_prompt=settings.get('persona_prompt') or '', provider=provider,
    )
    if rewrite_usage:
        usage_results.append(rewrite_usage)
    new_text = (rewrite.get('reply') or '').strip()
    if not new_text:
        raise ValueError('重写没有生成有效内容，请稍后再试')

    lesson = ''
    lesson_payload = {}
    lesson_result = None
    try:
        lesson_payload, lesson_result = extract_style_lesson(
            user_id, prev_user, msg['content'], good_reply=new_text, reason=reason, provider=provider,
        )
        lesson = (lesson_payload.get('lesson') or '').strip()
    except Exception as exc:
        logger.info('风格经验提炼跳过: %s', exc)
    if lesson_result:
        usage_results.append(lesson_result)
    if not lesson:
        lesson = '相似话题少套模板句式、共情开场和空洞总结，直接回应对方最具体的细节'

    cond_text = (lesson_payload or {}).get('condition') or '' if isinstance(lesson_payload, dict) else ''
    if prev_feedback != 'down' and injected_ids:
        adjust_style_counters(user_id, injected_ids, harmful_delta=1)
    save_style_lesson(
        user_id, lesson, condition=cond_text, salience=8,
        source='feedback', actor='feedback', reason='差评提炼的说话经验',
    )
    updated_msg = update_companion_message_reply(
        user_id, message_id, new_text,
        meta_patch={
            'rewritten_from': msg['content'][:800], 'style_lesson': lesson,
            'injected_style_ids': [],
        },
    )
    msg = set_companion_message_feedback(user_id, message_id, 'down')

    try:
        from backend.services.companion.llm.understanding import merge_usage
        from backend.services.companion.understanding import _record_deep_usage
        total_usage = merge_usage(usage_results)
        _record_deep_usage(user_id, 'companion_feedback_rewrite', total_usage, post_id=msg.get('post_id'))
    except Exception:
        pass

    return {
        'message': {**updated_msg, 'feedback': 'down'}, 'reply': new_text, 'lesson': lesson,
        'feedback': 'down',
        'toast': f'已重写，并把这条经验记下了：{lesson}',
    }


def _rewrite_reply_compat(user_id, user_message, bad_reply, history_turns=None,
                          reason='', persona_prompt='', provider=None):
    if callable(getattr(provider, 'chat_messages', None)):
        return rewrite_companion_reply(
            user_id, user_message, bad_reply, history_turns=history_turns,
            reason=reason, persona_prompt=persona_prompt, provider=provider,
        )
    # 兼容只实现 generate_text 的桩
    prompt_lines = [
        persona_prompt or '你是对方熟悉的朋友，说话自然直接。',
        '现在请重写一条被用户嫌“太套路”的回复，直接输出重写正文，不要解释：',
        f'对方原话：{user_message}',
        f'被嫌套路的旧回复：{bad_reply}',
    ]
    if reason:
        prompt_lines.append(f'用户补充原因：{reason}')
    result = provider.generate_text('\n\n'.join(prompt_lines), temperature=1.0, max_tokens=1200)
    text = (result.get('text') or '').strip()
    return {'reply': text}, result
