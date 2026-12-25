"""伴侣自进化记忆服务：记忆工具执行、混合召回上下文、显式记/忘、后台反思与反馈重写。"""

import copy
import json
import logging
import re
import sqlite3

from backend.models import (
    add_agent_memory,
    add_agent_memory_note,
    archive_agent_memory,
    find_forget_matches,
    get_agent_memory,
    get_companion_settings,
    is_user_forgotten,
    list_agent_memories,
    list_style_examples,
    recall_agent_memories,
    set_companion_message_feedback,
    touch_agent_memories_used,
    update_agent_memory,
    update_companion_message_reply,
)
from backend.models.companion_memory import _bigrams, _lexical_overlap, get_db_context
from backend.ai_services.companion_memory import (
    extract_style_lesson,
    reflect_chat_memory,
    rewrite_companion_reply,
    serialize_tool_result,
)

logger = logging.getLogger(__name__)

MEMORY_TOOL_SPECS = [
    {
        'type': 'function',
        'function': {
            'name': 'recall_memory',
            'description': '检索你过去跨会话记住的、关于对方和你们之间的事。当对方问“你还记得…吗/我上次说的…”，或背景里的 agent_memories 不够回答时调用。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': '想找什么，用简短的关键词或问题'},
                    'category': {
                        'type': 'string',
                        'enum': ['fact', 'event', 'preference', 'relationship', 'style'],
                        'description': '可选，限定记忆类别',
                    },
                    'limit': {'type': 'integer', 'description': '返回条数，默认 5，最多 8'},
                },
                'required': ['query'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'save_memory',
            'description': '主动把一件值得长期记住的事存进你的记忆库。只存对方明确说过的事实、近况/计划、持久喜好雷点或你们的约定；绝不存你对对方性格的猜测。背景里已有的记忆不要重复存。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'category': {
                        'type': 'string',
                        'enum': ['fact', 'event', 'preference', 'relationship', 'style'],
                        'description': 'fact=事实档案, event=近况与计划, preference=喜好与雷点, relationship=共同记忆与约定, style=对方要求的相处方式',
                    },
                    'content': {'type': 'string', 'description': '自洽的一句记忆陈述（≤80字，写清主语，不用“刚才”）'},
                    'salience': {'type': 'integer', 'description': '重要度 1～10，默认 5'},
                },
                'required': ['category', 'content'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'update_memory',
            'description': '当对方修正、补充了某条已存记忆（或新情况与旧记忆冲突）时更新那条记忆，memory_id 来自背景里的 agent_memories 或 recall_memory 结果。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'memory_id': {'type': 'integer'},
                    'content': {'type': 'string', 'description': '修正后的完整记忆陈述'},
                    'salience': {'type': 'integer', 'description': '可选，新的重要度 1～10'},
                    'pinned': {'type': 'boolean', 'description': '可选，是否置顶为重要长期记忆'},
                },
                'required': ['memory_id'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'forget_memory',
            'description': '当对方明确说“忘掉…/别记这个了/这不算数了/别再提…”时调用，把对应记忆忘掉并标记不再自动记起。memory_id 来自背景或 recall_memory。',
            'parameters': {
                'type': 'object',
                'properties': {
                    'memory_id': {'type': 'integer'},
                    'reason': {'type': 'string', 'description': '对方要求忘掉的原因简述'},
                },
                'required': ['memory_id'],
            },
        },
    },
]

_SECRET_SKIP_RE = re.compile(
    r'(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}'
    r'|(?:密码|password)\s*[=:：]\s*\S{4,})',
    re.IGNORECASE,
)

# 明确针对伴侣的记忆指令（避免误匹配“我忘不了他”这类日常叙述）
_REMEMBER_RE = re.compile(
    r'^(?:请)?(?:帮我)?(?:你)?(永远|给我|帮我)?记住[：:，,\s]*(.{2,300}?)\s*$'
)
_FORGET_PATTERNS = [
    re.compile(r'^忘掉[：:，,\s]*(.{2,80}?)[。！!\s]*$'),
    re.compile(r'^(?:请|帮我)?(?:把)?(.{2,80}?)(?:给我)?(?:忘掉|忘了它|别再记了|别记了)[。！!\s]*$'),
]


def _safe_list_active(user_id, **kwargs):
    try:
        return list_agent_memories(user_id, status='active', **kwargs)
    except sqlite3.OperationalError:
        return []


def _embed_memory_text(user_id, text):
    """尝试调用已配置的 Embedding 服务；未启用或失败时返回 (None, '')，不影响主链路。"""
    try:
        from backend.ai_services.embeddings import embed_text, get_embedding_config
        config = get_embedding_config(user_id)
        if not config or not config.get('enabled') or not config.get('api_key'):
            return None, ''
        vector = embed_text((text or '')[:1500], config)
        model = config.get('model') or ''
        return vector, model
    except Exception as exc:
        logger.info('伴侣记忆向量生成跳过: %s', exc)
        return None, ''


def _embed_with_model_name(user_id, text, model_name=''):
    vector, model = _embed_memory_text(user_id, text)
    return vector, (model_name or model)


def save_memory_with_vector(user_id, category, content, salience=5, pinned=False, source='chat_auto',
                            conversation_id=None, evidence_quote='', actor='agent', reason='',
                            respect_tombstone=False):
    """带向量化与墓碑检查的统一写入入口。"""
    content = ' '.join(str(content or '').split()).strip()[:300]
    if not content:
        return None, False
    if _SECRET_SKIP_RE.search(content):
        return None, False
    if respect_tombstone and source != 'manual' and is_user_forgotten(user_id, content):
        logger.info('伴侣记忆被用户遗忘墓碑拦截: user=%s content=%s', user_id, content[:60])
        return None, False
    if source != 'manual' and _find_near_duplicate(user_id, content):
        # 近似内容已存在：只提升重要度，不重复造条
        dup = _find_near_duplicate(user_id, content)
        return dup['id'], False
    vector, model = _embed_memory_text(user_id, content)
    return add_agent_memory(
        user_id, category=category, content=content, salience=salience, pinned=pinned,
        source=source, conversation_id=conversation_id, evidence_quote=evidence_quote,
        embedding=vector, embedding_model=model, actor=actor, reason=reason,
    )


def _find_near_duplicate(user_id, content):
    content_terms = _bigrams(content)
    for item in _safe_list_active(user_id, limit=400):
        if _lexical_overlap(content_terms, item['content']) >= 0.88:
            return item
    return None


def execute_memory_tool(user_id, name, arguments, conversation_id=None):
    """执行模型发来的一次记忆工具调用，返回 (JSON结果字符串, 供前端展示的meta动作或None)。"""
    if isinstance(arguments, str):
        try:
            args = json.loads(arguments or '{}')
        except json.JSONDecodeError:
            return serialize_tool_result({'ok': False, 'error': '参数不是有效 JSON'}), None
    elif isinstance(arguments, dict):
        args = arguments
    else:
        args = {}
    if not isinstance(args, dict):
        args = {}

    try:
        if name == 'recall_memory':
            query = str(args.get('query') or '')[:200]
            category = str(args.get('category') or '').strip() or None
            categories = [category] if category else None
            try:
                limit = min(max(int(args.get('limit') or 5), 1), 8)
            except (TypeError, ValueError):
                limit = 5
            items = recall_relevant_memories(user_id, query, limit=limit, categories=categories)
            ids = [m['id'] for m in items]
            if ids:
                touch_agent_memories_used(user_id, ids)
            payload = {
                'ok': True,
                'memories': [
                    {
                        'memory_id': m['id'],
                        'category': m['category'],
                        'content': m['content'],
                        'pinned': m['pinned'],
                        'updated_at': m.get('updated_at') or m.get('created_at') or '',
                    }
                    for m in items
                ],
            }
            return serialize_tool_result(payload), {'action': 'recall', 'ids': ids, 'count': len(items)}

        if name == 'save_memory':
            category = str(args.get('category') or 'fact').strip()
            content = str(args.get('content') or '')
            mem_id, created = save_memory_with_vector(
                user_id, category=category, content=content,
                salience=args.get('salience', 5), source='agent_tool',
                conversation_id=conversation_id, actor='agent',
                reason='对话中主动记下', respect_tombstone=False,
            )
            record = None
            if mem_id:
                record = {'action': 'save', 'id': mem_id, 'content': content[:120], 'created': created}
            return serialize_tool_result({'ok': bool(mem_id), 'memory_id': mem_id, 'created': created}), record

        if name == 'update_memory':
            mid = int(args.get('memory_id') or 0)
            existing = get_agent_memory(user_id, mid)
            if not existing or existing['status'] != 'active':
                return serialize_tool_result({'ok': False, 'error': '这条记忆不存在'}), None
            vector, model = (None, '')
            if args.get('content'):
                vector, model = _embed_memory_text(user_id, args['content'])
            updated = update_agent_memory(
                user_id, mid, content=args.get('content'),
                salience=args.get('salience'), pinned=args.get('pinned'),
                embedding=vector, embedding_model=model,
                actor='agent', reason='对话中主动更新',
            )
            record = {
                'action': 'update', 'id': mid,
                'content': (updated or {}).get('content', existing['content'])[:120],
            }
            return serialize_tool_result({'ok': True, 'memory': updated}), record

        if name == 'forget_memory':
            mid = int(args.get('memory_id') or 0)
            existing = get_agent_memory(user_id, mid)
            if not existing:
                return serialize_tool_result({'ok': False, 'error': '这条记忆不存在'}), None
            reason = str(args.get('reason') or '用户要求忘掉')[:200]
            archive_agent_memory(user_id, mid, reason=reason, actor='user')
            record = {'action': 'forget', 'id': mid, 'content': existing['content'][:120]}
            return serialize_tool_result({'ok': True, 'forgotten': existing['content'][:100]}), record

        return serialize_tool_result({'ok': False, 'error': f'未知工具: {name}'}), None
    except (ValueError, TypeError, sqlite3.OperationalError) as exc:
        logger.info('伴侣记忆工具执行失败 %s: %s', name, exc)
        return serialize_tool_result({'ok': False, 'error': str(exc)}), None


def build_memory_tool_executor(user_id, conversation_id=None):
    """生成供 generate_deep_chat_response 使用的工具执行回调。"""

    def executor(name, arguments):
        return execute_memory_tool(user_id, name, arguments, conversation_id=conversation_id)

    return executor


def recall_relevant_memories(user_id, query, limit=10, categories=None):
    """词法 + 可选向量 + 重要度混合召回。"""
    query_vector, _ = _embed_memory_text(user_id, query) if query else (None, '')
    try:
        return recall_agent_memories(
            user_id, query, limit=limit, query_vector=query_vector,
            categories=categories, min_score=0.14,
        )
    except sqlite3.OperationalError:
        return []


def build_agent_memory_context(user_id, message, prior_user_context='', exclude_ids=None):
    """构建注入本轮动态上下文的记忆块（放在末尾 context_for_this_turn 中，不动 system 前缀）。"""
    exclude_ids = set(exclude_ids or [])
    query = f'{prior_user_context}\n{message}'.strip()
    try:
        recalled = recall_relevant_memories(user_id, query, limit=10)
        pinned = [m for m in _safe_list_active(user_id, limit=500) if m.get('pinned')]
        # 兜底少量高重要度事实/喜好：用户问宽泛问题时也能带出来
        fallback = []
        if len(recalled) < 4 and len(message.strip()) >= 4:
            fallback = _safe_list_active(user_id, category=['fact', 'preference'], limit=12)[:4]
    except Exception as exc:
        logger.info('伴侣记忆上下文读取跳过: %s', exc)
        recalled, pinned, fallback = [], [], []

    merged, seen = [], set()
    for item in pinned + recalled + fallback:
        mid = item['id']
        if mid in seen or mid in exclude_ids:
            continue
        seen.add(mid)
        merged.append(item)
    merged = merged[:12]

    lines = []
    for item in merged:
        label = item.get('category_label') or item['category']
        pin_mark = '｜长期置顶' if item['pinned'] else ''
        date_hint = (item.get('updated_at') or item.get('created_at') or '')[:10]
        lines.append(
            f"- [ID {item['id']}｜{label}{pin_mark}｜记于 {date_hint}] {item['content']}"
        )

    # 相处经验（style）单独汇总：不只靠语义召回，避免重要规则沉底
    style_items = []
    for item in _safe_list_active(user_id, category='style', limit=8):
        if item['id'] not in seen:
            style_items.append(item['content'])
            seen.add(item['id'])
    style_items = style_items[:5]

    text_parts = []
    if lines:
        text_parts.append(
            '（你主动记住的、关于对方和你们之间的事，跨会话共享。像熟人一样自然带出来；'
            '对方刚说的近况与纠正永远优先；标“记于”较早的近况不要当成永远不变的现状；'
            '不要提“记忆库、ID、档案、上下文包”这些内部词。）'
        )
        text_parts.extend(lines)
    if style_items:
        text_parts.append('你从这些经历里总结出的相处经验（下次聊天照着做）：')
        text_parts.extend(f"- {text}" for text in style_items)
    if lines or style_items:
        # 更新非置顶的命中统计（不影响 updated_at 排序）
        used_ids = [m['id'] for m in merged if not m['pinned']]
        try:
            touch_agent_memories_used(user_id, used_ids)
        except sqlite3.OperationalError:
            pass

    try:
        examples = list_style_examples(user_id, limit=2)
    except sqlite3.OperationalError:
        examples = []

    return {
        'text': '\n'.join(text_parts) if (lines or style_items) else '',
        'style_examples': examples,
        'memory_ids': [m['id'] for m in merged],
    }


# ---------------------------------------------------------------------------
# 聊天内显式记 / 忘指令（不依赖 LLM，立即生效）
# ---------------------------------------------------------------------------

def _guess_explicit_category(text):
    if re.search(r'喜欢|讨厌|爱吃|不爱吃|过敏|忌讳|雷点|受不了|爱喝|不喝', text):
        return 'preference'
    if re.search(r'叫我|称呼|叫我|名字|备注', text):
        return 'preference'
    if re.search(r'明天|后天|下周|下个月|这周|月底|年底|准备去|打算|计划|约好了|即将', text):
        return 'event'
    return 'fact'


def handle_explicit_memory_command(user_id, message, conversation_id=None):
    message = (message or '').strip()
    if not message or len(message) > 360:
        return None
    match = _REMEMBER_RE.match(message)
    if match:
        content = match.group(2).strip().rstrip('。')
        pinned = bool(match.group(1) and '永远' in match.group(1))
        category = _guess_explicit_category(content)
        mem_id, created = save_memory_with_vector(
            user_id, category=category, content=content, salience=8 if pinned else 7,
            pinned=pinned, source='manual', conversation_id=conversation_id,
            actor='user', reason='聊天中明确要求记住',
        )
        if mem_id:
            return {
                'type': 'remember', 'id': mem_id, 'content': content,
                'category': category, 'created': created,
            }
        return None

    for pattern in _FORGET_PATTERNS:
        fmatch = pattern.match(message)
        if not fmatch:
            continue
        target = fmatch.group(1).strip().rstrip('。')
        # 防止误伤“我不想活了/把今天忘掉”等无关短语里的泛主语
        if len(target) < 2 or target in ('我', '我们', '你', '这个', '这个了', '这些', '它', '他', '她'):
            return None
        matches = find_forget_matches(user_id, target, limit=5)
        forgotten = []
        for item in matches:
            if archive_agent_memory(user_id, item['id'], reason=f'用户说“{message[:60]}”', actor='user'):
                forgotten.append(item['content'])
        if not forgotten and len(target) >= 2:
            try:
                with get_db_context() as conn:
                    conn.execute(
                        """
                        INSERT INTO companion_agent_memory_logs (user_id, memory_id, action, actor, content, reason)
                        VALUES (?, NULL, 'forget', 'user', ?, '用户口头要求忘掉')
                        """,
                        (user_id, target[:200]),
                    )
            except sqlite3.OperationalError:
                pass
        return {'type': 'forget', 'query': target, 'forgotten': forgotten}
    return None


# ---------------------------------------------------------------------------
# 后台反思：把一轮聊天中用户明确说的事实沉淀成长期记忆
# ---------------------------------------------------------------------------

_REFLECTION_OP_LIMIT = 3


def process_memory_reflection(user_id, user_message, assistant_reply, conversation_id=None,
                              recent_messages=None, provider=None):
    user_message = (user_message or '').strip()
    assistant_reply = (assistant_reply or '').strip()
    if len(user_message) < 4:
        return {'skipped': True, 'added': 0, 'updated': 0, 'archived': 0, 'ops': []}
    # 用户已经用“记住/忘掉”显式处理过了，不再由反思器重复加工
    if handle_explicit_memory_command_is_pure_command(user_message):
        return {'skipped': True, 'explicit': True, 'added': 0, 'updated': 0, 'archived': 0, 'ops': []}

    related = recall_relevant_memories(user_id, user_message, limit=10)
    active_recent = _safe_list_active(user_id, limit=16)
    pinned = [m for m in _safe_list_active(user_id, limit=200) if m.get('pinned')][:4]
    seen = set()
    candidates = []
    for m in related + pinned + active_recent:
        if m['id'] not in seen:
            seen.add(m['id'])
            candidates.append(m)
        if len(candidates) >= 20:
            break

    recent_lines = ''
    for item in (recent_messages or [])[-6:]:
        role = '用户' if item.get('role') == 'user' else '伴侣'
        recent_lines += f"{role}：{str(item.get('content') or '')[:300]}\n"

    result = None
    reflection = None
    usage = {'tokens_used': 0, 'input_tokens': 0, 'output_tokens': 0}
    try:
        reflection, result = reflect_chat_memory(
            user_id, user_message, assistant_reply, recent_context=recent_lines,
            candidate_memories=candidates, provider=provider,
        )
        usage = {
            'tokens_used': result.get('tokens_used', 0),
            'input_tokens': result.get('input_tokens', 0),
            'output_tokens': result.get('output_tokens', 0),
            'model': result.get('model'),
            'cost': result.get('cost'),
            'currency': result.get('currency', 'CNY'),
        }
    except Exception as exc:
        logger.info('伴侣后台记忆反思跳过: user=%s err=%s', user_id, exc)
        return {'skipped': True, 'error': str(exc)[:120], 'added': 0, 'updated': 0, 'archived': 0, 'ops': []}

    applied, added, updated, archived = [], 0, 0, 0
    for op in reflection.get('ops', [])[:_REFLECTION_OP_LIMIT]:
        kind = op['op']
        if kind == 'add':
            mem_id, created = save_memory_with_vector(
                user_id, category=op['category'], content=op['content'],
                salience=op['salience'], source='reflection',
                conversation_id=conversation_id, evidence_quote=user_message[:120],
                actor='reflector', reason=op['reason'] or '后台反思自动记录',
                respect_tombstone=True,
            )
            if mem_id and created:
                added += 1
                applied.append({'op': 'add', 'id': mem_id, 'content': op['content']})
        elif kind == 'update':
            mid = op['memory_id']
            existing = get_agent_memory(user_id, mid)
            if not existing or existing['status'] != 'active':
                continue
            # 用户若已把新陈述忘掉过，不再覆盖回去
            if is_user_forgotten(user_id, op['content']):
                continue
            updated_row = update_agent_memory(
                user_id, mid, content=op['content'], category=op['category'],
                salience=op['salience'], actor='reflector',
                reason=op['reason'] or '后台反思修正记忆',
            )
            if updated_row:
                vector, model = _embed_memory_text(user_id, updated_row['content'])
                if vector:
                    try:
                        with get_db_context() as conn:
                            from array import array
                            conn.execute(
                                'UPDATE companion_agent_memories SET embedding = ?, embedding_model = ? WHERE id = ? AND user_id = ?',
                                (array('f', vector).tobytes(), model, mid, user_id),
                            )
                    except sqlite3.OperationalError:
                        pass
                updated += 1
                applied.append({'op': 'update', 'id': mid, 'content': updated_row['content']})
        elif kind == 'archive':
            mid = op['memory_id']
            existing = get_agent_memory(user_id, mid)
            if not existing or existing['status'] != 'active':
                continue
            # 反思器只能归档自己/系统管理的非置顶记忆；用户置顶的记忆只有用户本人能删
            if existing.get('pinned'):
                continue
            if archive_agent_memory(user_id, mid, reason=op['reason'] or '背景反思认为已过时', actor='reflector'):
                archived += 1
                applied.append({'op': 'archive', 'id': mid, 'content': existing['content']})

    inner_note = (reflection.get('inner_note') or '').strip()
    if inner_note:
        try:
            add_agent_memory_note(user_id, inner_note, actor='reflector')
        except sqlite3.OperationalError:
            pass

    if usage.get('tokens_used'):
        try:
            from backend.services.companion_understanding import _record_deep_usage
            _record_deep_usage(user_id, 'companion_memory_reflect', usage)
        except Exception:
            pass

    return {
        'skipped': False, 'added': added, 'updated': updated,
        'archived': archived, 'ops': applied, 'inner_note': inner_note,
    }


def handle_explicit_memory_command_is_pure_command(message):
    return bool(_REMEMBER_RE.match(message))


def run_memory_reflection_task(user_id, user_message, assistant_reply, conversation_id=None):
    """后台任务队列入口：直接按 ID 重读最近对话做反思。"""
    recent = []
    try:
        with get_db_context() as conn:
            rows = conn.execute(
                '''
                SELECT role, content FROM companion_messages
                WHERE conversation_id = ? ORDER BY id DESC LIMIT 6
                ''',
                (conversation_id,),
            ).fetchall()
        recent = [{'role': r['role'], 'content': r['content']} for r in reversed(rows)]
    except sqlite3.OperationalError:
        pass
    return process_memory_reflection(
        user_id, user_message, assistant_reply, conversation_id=conversation_id,
        recent_messages=recent,
    )


def schedule_memory_reflection(user_id, conversation_id, user_message, assistant_reply, message_id=None):
    """把反思任务异步塞进后台队列（聊天接口立即返回，零延迟增加）。"""
    if len((user_message or '').strip()) < 6:
        return None
    if handle_explicit_memory_command_is_pure_command((user_message or '').strip()):
        return None
    try:
        from backend.services.task_queue import enqueue
        dedupe = f"companion-mem-reflect:{user_id}:{message_id}" if message_id else None
        return enqueue(
            'companion_memory_reflect',
            {
                'user_id': user_id, 'conversation_id': conversation_id,
                'user_message': user_message, 'assistant_reply': assistant_reply,
            },
            dedupe_key=dedupe,
            delay_seconds=8,
        )
    except Exception as exc:
        logger.info('伴侣记忆反思任务入队跳过: %s', exc)
        return None


# ---------------------------------------------------------------------------
# 气泡反馈：👍 语感范本 / 👎「太套路了，重说」
# ---------------------------------------------------------------------------

def _provider_for_user(user_id, provider=None):
    if provider is not None:
        return provider
    from backend.ai_services.companion import create_companion_provider
    return create_companion_provider(user_id)


def _apply_chat_model_override(provider, model_name):
    model_name = (model_name or '').strip()
    if model_name and getattr(provider, 'model', None) != model_name and hasattr(provider, 'model'):
        cloned = copy.copy(provider)
        cloned.model = model_name
        return cloned
    return provider


def submit_message_feedback(user_id, message_id, action, reason='', provider=None):
    action = str(action or '').strip().lower()
    reason = (reason or '').strip()[:300]
    if action not in ('up', 'down', 'clear'):
        raise ValueError('不支持的反馈操作')

    if action == 'clear':
        msg = set_companion_message_feedback(user_id, message_id, '')
        if not msg:
            raise ValueError('消息不存在')
        return {'message': msg, 'lesson': ''}

    msg = set_companion_message_feedback(user_id, message_id, '')
    if action == 'up':
        msg = set_companion_message_feedback(user_id, message_id, 'up')
    if not msg or msg['role'] != 'assistant':
        raise ValueError('只能对自己的伴侣回复给出反馈')
    if msg.get('kind') != 'message':
        raise ValueError('这条消息类型不支持此反馈')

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
    settings = get_companion_settings(user_id)
    provider = None
    if action == 'down':
        provider = _apply_chat_model_override(
            _provider_for_user(user_id, provider), settings.get('chat_model'),
        )

    if action == 'up':
        # 点赞直接存为动态 few-shot 范本（同句重复点赞复用原行），零额外模型调用
        content = (
            f'用户喜欢「{prev_user[:30]}」这类语境下简洁具体、不端着的回应方式'
            '（参考下面配好的好例子语感，不必照搬字面）'
        )
        mem_id, _ = add_agent_memory(
            user_id, category='style', content=content, salience=7, source='feedback',
            example_user=prev_user[:300], example_reply=msg['content'][:600],
            actor='feedback', reason='用户点赞回复',
        )
        return {
            'message': msg, 'lesson': '',
            'feedback': 'up', 'toast': '记住这种感觉了，以后类似话题多往这个方向回',
            'style_example_id': mem_id,
        }

    # action == 'down'：重写这条回复 + 对比提炼说话经验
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
    rewrite_usage = None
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

    lesson_full = f'避开这类回复里的毛病：{lesson}'[:200]
    add_agent_memory(
        user_id, category='style', content=lesson_full, salience=8,
        source='feedback', actor='feedback', reason='差评提炼的说话经验',
    )
    updated_msg = update_companion_message_reply(
        user_id, message_id, new_text,
        meta_patch={'rewritten_from': msg['content'][:800], 'style_lesson': lesson},
    )
    msg = set_companion_message_feedback(user_id, message_id, 'down')

    try:
        from backend.ai_services.companion_understanding import merge_usage
        from backend.services.companion_understanding import _record_deep_usage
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
