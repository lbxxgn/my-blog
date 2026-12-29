"""自定义周期任务执行器：按用户自然语言指令定时跑有界工具循环，结果进对话流并按需推送。"""

import json
import logging
import time
import uuid

from backend.models import (
    add_companion_message,
    get_or_create_general_conversation,
)
from backend.models.agent_platform import (
    get_scheduled_task,
    record_agent_run,
    touch_scheduled_task_run,
    update_schedule_run,
)
from backend.services.agent.models import resolve_role_provider
from backend.services.agent.notify import send_user_notification
from backend.services.agent.tools import ALL_TOOL_GROUPS, execute_agent_tool
from backend.utils.timezone import local_now

logger = logging.getLogger(__name__)

# 无人值守周期任务只开放只读、记忆与低风险记录/提案工具；绝不开放直接改稿、提醒轰炸或发布。
SCHEDULED_TASK_ALLOWED_TOOLS = (
    'recall_memory', 'search_records', 'get_timeline', 'get_full_document',
    'list_tags', 'list_categories', 'fetch_url', 'list_goals', 'list_reminders',
    'save_memory', 'create_journal', 'propose_goal', 'create_draft',
)

SILENT_TOKEN = '__SILENT__'


def _merge_usage_safe(results):
    try:
        from backend.services.companion.llm.understanding import merge_usage
        return merge_usage(results)
    except Exception:
        return results[-1] if results and isinstance(results[-1], dict) else {}


def _run_task_agent_loop(user_id, task, provider):
    from backend.services.agent.context import get_profile_snapshot
    from backend.services.companion.user_profile import build_about_user_context

    now_local = local_now()
    weekday_cn = '一二三四五六日'[now_local.weekday()]
    system_prompt = (
        '你是用户的个人智能体，现在正在后台执行一条用户提前设定的周期性任务（用户此刻不在线看着）。\n'
        f'当前本地时间：{now_local.strftime("%Y-%m-%d %H:%M")} 星期{weekday_cn}\n'
        '要求：\n'
        '1. 先想清楚需要查哪些资料，用工具查真实记录后再写结论，不编造事实与数字。\n'
        '2. 最终产出一段可直接发给用户看的中文结果（通常 150～500 字，清楚具体，可用简短列表或 Markdown），'
        '像熟人朋友交付一件办好小事，不要写“我调用了工具”这类技术词。\n'
        '3. 你绝不能替用户发布文章；create_draft 只会生成未发布草稿，propose_goal 只是待确认提案，回复时如实说明。\n'
        f'4. 如果任务指令要求“没有新内容就不打扰”，而本次确实没有值得汇报的内容，只输出 {SILENT_TOKEN}（不要加任何其他文字）。\n\n'
        f'<profile_snapshot>\n{get_profile_snapshot(user_id)}\n</profile_snapshot>\n'
        f'{build_about_user_context(user_id)}'
    )
    allowed = set(SCHEDULED_TASK_ALLOWED_TOOLS)
    from backend.services.agent.tools import TOOL_REGISTRY
    tool_specs = [TOOL_REGISTRY[n]['spec'] for n in SCHEDULED_TASK_ALLOWED_TOOLS if n in TOOL_REGISTRY]
    messages = [
        {'role': 'system', 'content': system_prompt},
        {'role': 'user', 'content': f"请执行周期任务「{task['title']}」：\n{task['prompt']}"},
    ]
    usage_results = []
    tool_audit = []
    tool_actions = []
    executed = set()

    supports_tools = bool(
        getattr(provider, 'SUPPORTS_CHAT_TOOLS', False)
        and callable(getattr(provider, 'chat_messages', None))
    )
    if supports_tools:
        for round_idx in range(4):
            kwargs = {'temperature': 0.5, 'max_tokens': 1400}
            if round_idx < 3:
                kwargs['tools'] = tool_specs
            try:
                res = provider.chat_messages(messages, **kwargs)
            except TypeError:
                supports_tools = False
                break
            usage_results.append(res)
            calls = res.get('tool_calls') or []
            if not calls or round_idx >= 3:
                text = (res.get('text') or '').strip()
                if text:
                    return text, _merge_usage_safe(usage_results), tool_audit, tool_actions
                break
            assistant_msg = {
                'role': 'assistant', 'content': res.get('text') or '',
                'tool_calls': [],
            }
            tool_msgs = []
            for idx, tc in enumerate(calls[:3]):
                fn = tc.get('function') or {}
                name = str(fn.get('name') or '')
                raw_args = fn.get('arguments') if isinstance(fn.get('arguments'), str) else json.dumps(fn.get('arguments') or {}, ensure_ascii=False)
                tc_id = tc.get('id') or f'task_call_{round_idx}_{idx}'
                assistant_msg['tool_calls'].append({
                    'id': tc_id, 'type': 'function',
                    'function': {'name': name, 'arguments': raw_args},
                })
                key = (name, raw_args.strip())
                if key in executed or name not in allowed:
                    out_str = json.dumps({'ok': False, 'error': '重复或未开放的工具'}, ensure_ascii=False)
                else:
                    executed.add(key)
                    out_str, rec = execute_agent_tool(
                        user_id, name, raw_args, allowed_tool_names=allowed,
                        allowed_groups=ALL_TOOL_GROUPS,
                    )
                    try:
                        ok_flag = bool(json.loads(out_str).get('ok', True))
                    except (ValueError, AttributeError):
                        ok_flag = True
                    tool_audit.append({'name': name, 'ok': ok_flag})
                    if rec and rec.get('action') != 'recall':
                        tool_actions.append(rec)
                tool_msgs.append({'role': 'tool', 'tool_call_id': tc_id, 'content': out_str})
            messages.append(assistant_msg)
            messages.extend(tool_msgs)

    # 非原生工具模型或工具循环未给出文本时的兜底
    prompt_flat = system_prompt + '\n\n用户任务：\n' + task['prompt'] + '\n\n直接给出本次任务结果正文：'
    res = provider.generate_text(prompt_flat, temperature=0.5, max_tokens=1400)
    usage_results.append(res)
    text = (res.get('text') or '').strip()
    if not text:
        raise ValueError('模型未返回周期任务结果')
    return text, _merge_usage_safe(usage_results), tool_audit, tool_actions


def run_custom_scheduled_task(user_id, task_id, run_key=None, manual=False, push_override=None, provider=None):
    """执行一条自定义周期任务；manual=True 时允许立即试运行已暂停的任务且不强制推送。"""
    task = get_scheduled_task(user_id, task_id)
    if not task:
        return {'skipped': True, 'reason': '周期任务不存在'}
    if not task['enabled'] and not manual:
        return {'skipped': True, 'reason': '周期任务已停用'}

    t0 = time.monotonic()
    try:
        prov = provider or resolve_role_provider(user_id, 'chat')
        text, usage, tool_audit, tool_actions = _run_task_agent_loop(user_id, task, prov)
        is_silent = text.strip() == SILENT_TOKEN
        message_id = None
        push_result = {'skipped': True}
        should_push = task['push_enabled'] if push_override is None else bool(push_override)
        if not is_silent:
            chat_text = f"【{task['title']}】\n\n{text}" if task['title'] not in text[:30] else text
            try:
                conv = get_or_create_general_conversation(user_id)
                msg = add_companion_message(
                    conv['id'], 'assistant', chat_text, kind='message',
                    meta={
                        'custom_task_id': task['id'], 'scheduled_task': True,
                        'tool_actions': tool_actions[:8],
                    },
                )
                message_id = msg['id']
            except Exception as exc:
                logger.warning('周期任务写入对话流失败 task=%s: %s', task_id, exc)
            if should_push:
                push_result = send_user_notification(
                    user_id, f"🤖 {task['title']}", text[:500], url='/companion',
                )

        touch_scheduled_task_run(user_id, task_id)
        latency_ms = int((time.monotonic() - t0) * 1000)
        record_agent_run(
            user_id, uuid.uuid4().hex[:24], run_type='scheduled_task', usage=usage,
            latency_ms=latency_ms, status='ok', tool_calls=tool_audit,
            meta={'task_id': task['id'], 'run_key': run_key or '', 'silent': is_silent, 'manual': manual},
        )
        if run_key:
            update_schedule_run(
                user_id, 'custom_task', run_key,
                'done', detail=f'silent={is_silent} msg={message_id}',
            )
        return {
            'success': True, 'task_id': task['id'], 'title': task['title'],
            'content': text, 'silent': is_silent, 'message_id': message_id,
            'push': push_result, 'tool_actions': tool_actions,
            'latency_ms': latency_ms,
        }
    except Exception as exc:
        latency_ms = int((time.monotonic() - t0) * 1000)
        try:
            record_agent_run(
                user_id, uuid.uuid4().hex[:24], run_type='scheduled_task',
                latency_ms=latency_ms, status='error', error=str(exc)[:300],
                meta={'task_id': task['id'], 'run_key': run_key or ''},
            )
        except Exception:
            pass
        if run_key:
            update_schedule_run(user_id, 'custom_task', run_key, 'failed', detail=str(exc)[:300])
        raise


def run_scheduled_task_background(user_id, task_id, run_key=None):
    return run_custom_scheduled_task(user_id, task_id, run_key=run_key, manual=False)
