"""伴侣长期记忆：工具调用、向量检索、显式记忆指令、反思整理与回复反馈。 - tools"""

import json
import logging
import re
import sqlite3
from backend.models import (
    add_agent_memory,
    add_related_links,
    adjust_style_counters,
    find_near_duplicate_memory,
    merge_agent_memory_evidence,
    supersede_agent_memory,
    archive_agent_memory,
    find_forget_matches,
    get_agent_memory,
    is_user_forgotten,
    list_agent_memories,
    touch_agent_memories_used,
    update_agent_memory,
)
from backend.models.companion_memory import _bigrams, _lexical_overlap, get_db_context
from backend.services.companion.llm.memory import serialize_tool_result

from backend.services.companion.memory.retrieval import _embed_memory_text
from backend.services.companion.memory.retrieval import recall_relevant_memories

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
                    'include_history': {'type': 'boolean', 'description': '对方问“以前/过去/曾经/去年”时设为 true，以检索已被新情况取代的历史记忆'},
                },
                'required': ['query'],
            },
        },
    },
    {
        'type': 'function',
        'function': {
            'name': 'save_memory',
            'description': '把值得跨会话长期记住的事存进长期记忆。对方要求记住、修改近况或出现重要新事实/日程/偏好且需要立即记住时调用；返回 ok=true 后才能说已记住。只存对方明确说过的事实，不存你的性格猜测，不重复存背景里已有的内容。',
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


CHAT_MEMORY_TOOL_SPECS = list(MEMORY_TOOL_SPECS)


_SECRET_SKIP_RE = re.compile(
    r'(?:sk-[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{20,}'
    r'|(?:密码|password)\s*[=:：]\s*\S{4,})',
    re.IGNORECASE,
)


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


def save_memory_with_vector(user_id, content, category='fact', salience=5, source='chat_auto',
                            actor='reflection', pinned=False, evidence_quote='',
                            conversation_id=None, reason='', respect_tombstone=True,
                            condition='', related_ids=None, batch_id=''):
    """去重 + 向量入库统一入口；返回 (memory_id, created)。

    非用户亲记来源命中近重时真正合并强化（提升重要度、补充细节、刷新确认时间），
    不再静默丢弃新细节；用户亲记（manual）始终独立成条。
    """
    if respect_tombstone and is_user_forgotten(user_id, content):
        return None, False

    vector, model_name = _embed_memory_text(user_id, content)

    if source != 'manual' and category != 'style':
        dup = find_near_duplicate_memory(user_id, content, category=None, vector=vector)
        if dup:
            can_edit = not dup.get('pinned') and dup.get('source') != 'manual'
            has_extra_detail = (
                len(content) >= len(dup['content']) + 8
                and content not in dup['content']
                and _lexical_overlap(_bigrams(content), dup['content']) >= 0.5
            )
            if can_edit and has_extra_detail:
                update_agent_memory(
                    user_id, dup['id'], content=content,
                    salience=max(int(dup.get('salience') or 5), int(salience or 5)),
                    embedding=vector, embedding_model=model_name,
                    actor=actor, reason=reason or '相近记忆合并补充新细节', batch_id=batch_id,
                )
            else:
                merge_agent_memory_evidence(
                    user_id, dup['id'],
                    salience=max(int(salience or 5), int(dup.get('salience') or 5)),
                    evidence_quote=evidence_quote,
                    actor=actor, reason=reason or '相近记忆再次确认，强化重要度', batch_id=batch_id,
                )
            return dup['id'], False

    mem_id, created = add_agent_memory(
        user_id, category=category, content=content,
        salience=salience, source=source, actor=actor, pinned=pinned,
        conversation_id=conversation_id, evidence_quote=evidence_quote, reason=reason,
        embedding=vector, embedding_model=model_name, condition=condition,
        related_ids=related_ids, batch_id=batch_id,
    )
    if created and category != 'style':
        # 零 LLM 开销的轻量自动关联：词法相近的记忆自动连边（供 1-hop 召回）
        try:
            neighbors = recall_relevant_memories(
                user_id, content, limit=3, categories=['fact', 'event', 'preference', 'relationship'],
                exclude_ids=[mem_id],
            )
            pairs = [
                (mem_id, n['id']) for n in neighbors
                if _lexical_overlap(_bigrams(content), n['content']) >= 0.35
            ]
            if pairs:
                add_related_links(user_id, pairs, actor='system', reason='自动关联相近记忆', batch_id=batch_id)
        except Exception as exc:
            logger.info('伴侣记忆自动关联跳过: memory_id=%s error=%s', mem_id, exc)
    return mem_id, created


def save_style_lesson(user_id, lesson, condition='', salience=8, source='feedback',
                      actor='feedback', reason='差评提炼的说话经验'):
    """ACE Curator 式写入经验条目：相近经验只强化计数/合并，不无限追加新行。

    返回 (memory_id, created)。
    """
    lesson = (lesson or '').strip()
    condition = (condition or '').strip()
    if not lesson:
        return None, False
    content = (f'{condition}：{lesson}' if condition and condition not in lesson else lesson)[:200]
    existing = [
        m for m in list_agent_memories(user_id, status='active', category='style', limit=200)
        if not m.get('example_reply')
    ]
    for item in existing:
        cand_text = (item.get('condition') or '') + ' ' + item['content']
        qb, db = _bigrams(content), _bigrams(cand_text)
        overlap = _lexical_overlap(qb, cand_text)
        cover_min = len(qb & db) / max(1, min(len(qb), len(db)))
        if overlap >= 0.8 or (cover_min >= 0.85 and overlap >= 0.5):
            merge_agent_memory_evidence(
                user_id, item['id'], salience=max(int(salience or 8), int(item.get('salience') or 5) + 1),
                evidence_quote='', actor=actor, reason=reason or '同类经验再次验证',
            )
            adjust_style_counters(user_id, [item['id']], helpful_delta=1)
            if condition and not item.get('condition'):
                update_agent_memory(user_id, item['id'], condition=condition, actor=actor, reason='补充经验触发场景')
            return item['id'], False
    mem_id, created = add_agent_memory(
        user_id, category='style', content=content, condition=condition,
        salience=salience, source=source, actor=actor, reason=reason,
    )
    return mem_id, created


def _find_near_duplicate(user_id, content):
    content_terms = _bigrams(content)
    for item in _safe_list_active(user_id, limit=400):
        if _lexical_overlap(content_terms, item['content']) >= 0.88:
            return item
    return None


def execute_memory_tool(user_id, name, arguments, conversation_id=None):
    """执行一次记忆工具调用，返回 (JSON结果字符串, 供前端展示的meta动作或None)。

    聊天主流程开放 recall/save/update/forget 四个工具，返回的 ok 严格反映真实落库结果；
    所有写入分支一律尊重遗忘墓碑与用户亲记护栏。
    """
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
            include_history = bool(args.get('include_history')) or bool(
                re.search(r'以前|过去|曾经|去年|之前是|当时|早年', query)
            )
            items = recall_relevant_memories(
                user_id, query, limit=limit, categories=categories, include_history=include_history,
            )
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
                        'is_history': bool(m.get('is_history')),
                        'time_note': ('旧记忆（记于' + str(m.get('created_at') or '')[:10] + '，后被新情况取代）')
                                     if m.get('is_history') else '当前有效记忆',
                        'updated_at': m.get('updated_at') or m.get('created_at') or '',
                    }
                    for m in items
                ],
            }
            return serialize_tool_result(payload), {'action': 'recall', 'ids': ids, 'count': len(items)}

        if name == 'save_memory':
            from backend.models.companion_memory.common import AGENT_MEMORY_CATEGORIES
            category = str(args.get('category') or 'fact').strip()
            content = str(args.get('content') or '').strip()[:200]
            if category not in AGENT_MEMORY_CATEGORIES:
                return serialize_tool_result({'ok': False, 'error': f'无效的记忆分类: {category}'}), None
            if not content:
                return serialize_tool_result({'ok': False, 'error': '记忆内容不能为空'}), None
            mem_id, created = save_memory_with_vector(
                user_id, category=category, content=content,
                salience=args.get('salience', 5), source='agent_tool',
                conversation_id=conversation_id, actor='agent',
                reason='对话中主动记下', respect_tombstone=True,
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
            new_content = str(args.get('content') or '').strip()[:200]
            if 'content' in args and not new_content:
                return serialize_tool_result({'ok': False, 'error': '记忆内容不能为空'}), None
            vector, model = (None, '')
            if new_content:
                vector, model = _embed_memory_text(user_id, new_content)
            updated = update_agent_memory(
                user_id, mid, content=new_content or None,
                salience=args.get('salience'), pinned=args.get('pinned'),
                embedding=vector, embedding_model=model,
                actor='agent', reason='对话中主动更新',
            )
            if not updated:
                return serialize_tool_result({'ok': False, 'error': '更新未生效'}), None
            record = {
                'action': 'update', 'id': mid,
                'content': updated.get('content', existing['content'])[:120],
            }
            return serialize_tool_result({'ok': True, 'memory': updated}), record

        if name == 'forget_memory':
            mid = int(args.get('memory_id') or 0)
            existing = get_agent_memory(user_id, mid)
            if not existing or existing['status'] != 'active':
                return serialize_tool_result({'ok': False, 'error': '这条记忆不存在或已忘掉'}), None
            reason = str(args.get('reason') or '用户要求忘掉')[:200]
            ok = archive_agent_memory(user_id, mid, reason=reason, actor='user')
            if not ok:
                return serialize_tool_result({'ok': False, 'error': '忘掉操作未生效'}), None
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


def classify_memory_category(text):
    """给用户随手写的一句话做轻量分类，避免后台再要求用户理解记忆分类。"""
    text = (text or '').strip()
    if re.search(r'说话|语气|别用|少用|不要用|别讲|少讲|反问句|大道理|讲道理|先听|给建议|安慰|回复我|回我|叫我|称呼', text):
        return 'style'
    if re.search(r'喜欢|讨厌|爱吃|不爱吃|过敏|忌讳|雷点|受不了|爱喝|不喝|反感|不想聊', text):
        return 'preference'
    if re.search(r'我们|一起|约好|约定|说好|之前说过|记得', text):
        return 'relationship'
    if re.search(r'明天|后天|下周|下个月|这周|月底|年底|准备去|打算|计划|约好了|即将|出差|安排', text):
        return 'event'
    return 'fact'


def _guess_explicit_category(text):
    return classify_memory_category(text)


def handle_explicit_memory_command(user_id, message, conversation_id=None):
    message = (message or '').strip()
    if not message or len(message) > 360:
        return None
    match = _REMEMBER_RE.match(message)
    if match:
        content = match.group(2).strip().rstrip('。')
        pinned = bool(match.group(1) and '永远' in match.group(1))
        category = _guess_explicit_category(content)
        superseded_old = []
        if not pinned and category in ('fact', 'preference', 'relationship', 'event'):
            for item in _safe_list_active(user_id, limit=200):
                if item['category'] != category or item.get('pinned') or item['content'] == content:
                    continue
                if _lexical_overlap(_bigrams(content), item['content']) >= 0.64:
                    vec, mname = _embed_memory_text(user_id, content)
                    new_id, ok = supersede_agent_memory(
                        user_id, item['id'], content, category=category, salience=7,
                        source='manual', actor='user', reason='用户明确告知新情况，保留旧版本',
                        embedding=vec, embedding_model=mname,
                    )
                    if ok and new_id:
                        superseded_old.append(item['id'])
                        result_new_id = new_id
            if superseded_old:
                return {
                    'type': 'remember', 'id': result_new_id, 'content': content,
                    'category': category, 'created': True, 'superseded': superseded_old,
                }
        mem_id, created = save_memory_with_vector(
            user_id, category=category, content=content, salience=8 if pinned else 7,
            pinned=pinned, source='manual', conversation_id=conversation_id,
            actor='user', reason='聊天中明确要求记住', respect_tombstone=False,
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


def handle_explicit_memory_command_is_pure_command(message):
    text = (message or '').strip()
    if not text or len(text) > 360:
        return False
    if _REMEMBER_RE.match(text):
        return True
    return any(p.match(text) for p in _FORGET_PATTERNS)
