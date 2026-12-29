"""统一智能体工具层：记忆工具 + 跨空间检索/时间线/全文 + 分级写工具。

所有工具返回 (JSON 字符串, meta 记录或 None)，与现有对话工具循环协议一致；
写操作严格分级：自动执行（低风险写）/ 提案或草稿（绝不直接发布）/ 只读。
"""

import json
import logging
from datetime import datetime

from backend.models.agent_platform import (
    add_agent_reminder,
    add_goal,
    get_agent_reminder,
    get_goal,
    list_agent_reminders,
    list_goals,
    update_goal,
)
from backend.models.db import get_db_context
from backend.services.companion_memory.tools import (
    MEMORY_TOOL_SPECS,
    execute_memory_tool,
)
from backend.utils.timezone import DEFAULT_FMT, utc_now, utc_to_local

logger = logging.getLogger(__name__)

TOOL_GROUP_MEMORY = 'memory'
TOOL_GROUP_READ = 'read'
TOOL_GROUP_WRITE = 'write'
TOOL_GROUP_PROPOSE = 'propose'

ALL_TOOL_GROUPS = (TOOL_GROUP_MEMORY, TOOL_GROUP_READ, TOOL_GROUP_WRITE, TOOL_GROUP_PROPOSE)


def _tool(name, group, description, parameters, required=()):
    return {
        'name': name,
        'group': group,
        'spec': {
            'type': 'function',
            'function': {
                'name': name,
                'description': description,
                'parameters': {
                    'type': 'object',
                    'properties': parameters,
                    'required': list(required),
                },
            },
        },
    }


_AGENT_TOOL_DEFS = [
    _tool(
        'search_records', TOOL_GROUP_READ,
        '跨空间搜索原始记录：博客文章/笔记、知识库文档、日常速记事件流（journal）、灵感卡片。用于找原文细节、某主题我写过什么、引用原始依据；与 recall_memory（查已提炼的长期记忆）区分。返回带日期、ID 和 URL 的片段，片段不够时可再调 get_full_document。',
        {
            'query': {'type': 'string', 'description': '搜索关键词或自然语言问题（不要整段复制用户原话里的无关词）'},
            'scope': {
                'type': 'string', 'enum': ['all', 'blog', 'knowledge', 'journal', 'card'],
                'description': '搜索范围，默认 all',
            },
            'start_date': {'type': 'string', 'description': '可选起始日期（本地 YYYY-MM-DD），按事件发生日期过滤'},
            'end_date': {'type': 'string', 'description': '可选结束日期（本地 YYYY-MM-DD，含当天）'},
            'limit': {'type': 'integer', 'description': '返回条数，默认 6，最多 12'},
        },
        required=['query'],
    ),
    _tool(
        'get_timeline', TOOL_GROUP_READ,
        '按本地日期范围拉取时间线（日常速记事件流 + 博客/笔记 + 该时段提醒）。当对方问“某天/某周发生了什么/我那段时间在忙什么”时优先用这个，比向量检索更适合精确时间范围问题。',
        {
            'start_date': {'type': 'string', 'description': '开始日期 YYYY-MM-DD（本地）'},
            'end_date': {'type': 'string', 'description': '结束日期 YYYY-MM-DD（本地，含当天），单日可省略'},
            'limit': {'type': 'integer', 'description': '最多返回条数，默认 30'},
        },
        required=['start_date'],
    ),
    _tool(
        'get_full_document', TOOL_GROUP_READ,
        '按类型和 ID 读取单条完整内容（默认最多 6000 字，可用 offset 翻页）。只在 search_records 或时间线给出的片段不足以回答时调用。',
        {
            'source_type': {'type': 'string', 'enum': ['blog', 'knowledge', 'journal', 'card']},
            'id': {'type': 'integer'},
            'offset': {'type': 'integer', 'description': '起始字符位置，默认 0'},
        },
        required=['source_type', 'id'],
    ),
    _tool(
        'list_goals', TOOL_GROUP_READ,
        '查询对方的目标列表及最新进展备注（active 进行中的目标、proposed 待确认提案、paused/done 等）。当聊规划、复盘、目标进展时先调用再回答。',
        {
            'status': {'type': 'string', 'enum': ['active', 'proposed', 'paused', 'done', 'dropped'], 'description': '可选状态过滤，默认返回非废弃的全部'},
        },
    ),
    _tool(
        'list_reminders', TOOL_GROUP_READ,
        '查询对方已设置但尚未触发的定时提醒列表。',
        {
            'include_history': {'type': 'boolean', 'description': '是否同时返回已发送/已完成的提醒，默认 false'},
        },
    ),
    _tool(
        'create_journal', TOOL_GROUP_WRITE,
        '把对方口述的日常事件、心情或观察记成一条私密随记（统一存进 posts 笔记体系、默认私密、不进公开博客；用户首页可见带私密标）。适合记录今天发生的事、此刻状态或复盘片段。返回 ok=true 后才可以确认已记下。',
        {
            'content': {'type': 'string', 'description': '整理后的自洽记录正文，保留关键细节与时间线索'},
            'kind': {'type': 'string', 'enum': ['moment', 'daily', 'review', 'decision'], 'description': '默认 moment'},
            'mood': {'type': 'string', 'description': '可选情绪简述（如 平静、疲惫），无则不填'},
            'tags': {'type': 'array', 'items': {'type': 'string'}, 'description': '可选标签数组（最多 8 个）'},
            'entry_date': {'type': 'string', 'description': '可选归属本地日期 YYYY-MM-DD，默认今天'},
        },
        required=['content'],
    ),
    _tool(
        'update_goal_progress', TOOL_GROUP_WRITE,
        '给已有目标追加一条实际进展备注，可同时更新当前数值或标记完成。必须先确认目标存在（list_goals 或上下文给出的 goal_id）再调用；返回 ok=true 后才能说已记录进展。',
        {
            'goal_id': {'type': 'integer', 'description': '目标 ID（优先用 ID；不知道 ID 时可传 goal_title 匹配）'},
            'goal_title': {'type': 'string', 'description': '目标标题关键词（仅在不知道 goal_id 时使用）'},
            'progress_note': {'type': 'string', 'description': '本次进展的一句话事实描述（≤200字）'},
            'current_value': {'type': 'number', 'description': '可选：直接设定当前进度数值'},
            'delta': {'type': 'number', 'description': '可选：在原有 current_value 上增减的数值'},
            'mark_done': {'type': 'boolean', 'description': '对方明确表示目标已完成时设为 true'},
        },
        required=['progress_note'],
    ),
    _tool(
        'propose_goal', TOOL_GROUP_PROPOSE,
        '提出一个新的目标提案（状态为 proposed，需对方在页面上确认后才变为正式进行中的目标）。适合复盘或规划时给出建议目标；绝不能未经确认直接替对方立正式目标。',
        {
            'title': {'type': 'string', 'description': '目标标题（≤60字）'},
            'horizon': {'type': 'string', 'enum': ['year', 'quarter', 'month'], 'description': '周期，默认 quarter'},
            'metric': {'type': 'string', 'description': '可选衡量指标名称（如 次、小时、篇）'},
            'target_value': {'type': 'number', 'description': '可选目标数值'},
            'reason': {'type': 'string', 'description': '提议该目标的理由'},
        },
        required=['title'],
    ),
    _tool(
        'schedule_reminder', TOOL_GROUP_WRITE,
        '创建一条未来定时提醒（到点由系统推送给对方，并在对话流里出现提醒消息）。必须根据背景里的当前本地时间换算成准确的本地日期时间；返回 ok=true 且包含 remind_local 后，才能说已经设好提醒。若要取消提醒请让对方在页面操作（或确认具体 reminder_id）。',
        {
            'content': {'type': 'string', 'description': '到点提醒对方什么内容（一句话）'},
            'remind_at': {'type': 'string', 'description': '提醒触发的本地日期时间，格式 YYYY-MM-DD HH:MM（24小时制）'},
        },
        required=['content', 'remind_at'],
    ),
    _tool(
        'create_draft', TOOL_GROUP_PROPOSE,
        '把一段想沉淀的内容整理成未发布、私密的博客或知识库草稿（绝不直接发布）。对方说“整理成草稿/写成一篇存起来”时使用；完成后给出编辑链接，说明只是草稿。返回 ok=true 后才能确认已创建。',
        {
            'title': {'type': 'string', 'description': '草稿标题（≤80字）'},
            'content': {'type': 'string', 'description': '草稿正文（Markdown 格式，保留对方观点，不擅自扩写编造事实）'},
            'target': {'type': 'string', 'enum': ['post', 'knowledge'], 'description': 'post=博客草稿（默认），knowledge=知识库草稿'},
        },
        required=['title', 'content'],
    ),
]

# 合并 4 个记忆工具（放在最前方便模型优先识别）
_MERGED_SPECS = {d['name']: d for d in _AGENT_TOOL_DEFS}
TOOL_REGISTRY = {}

for _spec in MEMORY_TOOL_SPECS:
    _name = _spec['function']['name']
    TOOL_REGISTRY[_name] = {
        'name': _name,
        'group': TOOL_GROUP_MEMORY,
        'spec': _spec,
    }
for _d in _AGENT_TOOL_DEFS:
    TOOL_REGISTRY[_d['name']] = _d

AGENT_TOOL_SPECS = [entry['spec'] for entry in TOOL_REGISTRY.values()]
AGENT_TOOL_SPECS_ORDER = list(TOOL_REGISTRY.keys())

_WRITE_ACTION_LABELS = {
    'save': '已保存长期记忆',
    'update': '已更新长期记忆',
    'forget': '已忘掉记忆',
    'journal': '已写入日常记录',
    'goal_progress': '已记录目标进展',
    'propose_goal': '已提出目标提案（待确认）',
    'reminder': '已设置定时提醒',
    'draft': '已创建未发布草稿',
}


def tool_specs_for_groups(groups=None):
    allowed = set(groups or ALL_TOOL_GROUPS)
    return [entry['spec'] for entry in TOOL_REGISTRY.values() if entry['group'] in allowed]


def _ok(payload):
    return json.dumps(payload, ensure_ascii=False)


def _compact_goal(g):
    return {
        'goal_id': g['id'],
        'title': g['title'],
        'status': g['status'],
        'horizon': g.get('horizon'),
        'metric': g.get('metric'),
        'target_value': g.get('target_value'),
        'current_value': g.get('current_value'),
        'recent_notes': (g.get('notes') or [])[-2:],
    }


def _execute_read_or_write(user_id, name, args, conversation_id=None, viewer_role=None):
    from backend.services.agent.search import (
        ALL_SCOPES,
        get_full_document,
        get_timeline,
        search_records,
    )

    if name == 'search_records':
        query = str(args.get('query') or '').strip()[:300]
        if not query:
            return {'ok': False, 'error': 'query 不能为空'}
        scope_arg = str(args.get('scope') or 'all').strip()
        scopes = list(ALL_SCOPES) if scope_arg in ('', 'all') else [scope_arg]
        scopes = [s for s in scopes if s in ALL_SCOPES]
        limit = min(max(int(args.get('limit') or 6), 1), 12)
        items = search_records(
            user_id, query, scopes=scopes,
            start_date=args.get('start_date') or None,
            end_date=args.get('end_date') or None,
            limit=limit, viewer_role=viewer_role, include_private_notes=True,
        )
        clean_items = []
        for it in items:
            it.pop('_clean', None)
            clean_items.append(it)
        return {'ok': True, 'count': len(clean_items), 'results': clean_items}

    if name == 'get_timeline':
        start_date = str(args.get('start_date') or '').strip()[:10]
        if not start_date:
            return {'ok': False, 'error': 'start_date 不能为空（YYYY-MM-DD）'}
        items = get_timeline(
            user_id, start_date,
            end_date=str(args.get('end_date') or '').strip()[:10] or None,
            limit=min(max(int(args.get('limit') or 30), 1), 60),
            viewer_role=viewer_role,
        )
        for it in items:
            it['snippet'] = str(it.get('snippet') or '')[:220]
        return {'ok': True, 'count': len(items), 'start_date': start_date, 'items': items}

    if name == 'get_full_document':
        doc = get_full_document(
            user_id, str(args.get('source_type') or ''), args.get('id'),
            offset=args.get('offset') or 0, max_chars=6000, viewer_role=viewer_role,
        )
        if not doc:
            return {'ok': False, 'error': '记录不存在或当前无权读取'}
        return {'ok': True, **doc}

    if name == 'list_goals':
        status = str(args.get('status') or '').strip() or None
        goals = list_goals(user_id, statuses=[status] if status else None, limit=50)
        return {'ok': True, 'goals': [_compact_goal(g) for g in goals]}

    if name == 'list_reminders':
        statuses = None if args.get('include_history') else ['pending', 'sending']
        rems = list_agent_reminders(user_id, status=statuses, limit=40)
        return {
            'ok': True,
            'reminders': [
                {'reminder_id': r['id'], 'content': r['content'], 'remind_at': r['remind_local'], 'status': r['status']}
                for r in rems
            ],
        }

    if name == 'create_journal':
        from backend.services.agent.notes import create_quick_note, get_unified_note_item
        content = str(args.get('content') or '').strip()
        if not content:
            return {'ok': False, 'error': 'content 不能为空'}
        entry_date = args.get('entry_date') or None
        try:
            if entry_date:
                datetime.strptime(str(entry_date)[:10], '%Y-%m-%d')
            eid, created = create_quick_note(
                user_id, content, entry_date=str(entry_date)[:10] if entry_date else None,
                kind=str(args.get('kind') or 'moment'), mood=str(args.get('mood') or ''),
                tags=args.get('tags') if isinstance(args.get('tags'), list) else None,
                access_level='private', source='agent_chat',
            )
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        entry = get_unified_note_item(user_id, eid, origin='post')
        return {
            'ok': True, 'entry_id': eid, 'created': created, 'date': entry['entry_date'],
            'url': entry.get('url') or '', 'preview': content[:120],
            '_record': {'action': 'journal', 'id': eid, 'content': content[:120], 'created': created},
        }

    if name == 'update_goal_progress':
        note = str(args.get('progress_note') or '').strip()[:200]
        if not note:
            return {'ok': False, 'error': 'progress_note 不能为空'}
        goal = None
        if args.get('goal_id'):
            try:
                gid = int(args.get('goal_id'))
            except (TypeError, ValueError):
                gid = 0
            goal = get_goal(user_id, gid) if gid else None
        if not goal and args.get('goal_title'):
            kw = str(args.get('goal_title')).strip()
            for cand in list_goals(user_id, statuses=['active', 'paused'], limit=50):
                if kw and (kw in cand['title'] or cand['title'] in kw):
                    goal = cand
                    break
        if not goal:
            return {'ok': False, 'error': '未找到对应目标，请先用 list_goals 确认目标或提供准确标题'}
        current_val = goal.get('current_value') or 0
        if args.get('current_value') is not None:
            try:
                current_val = float(args['current_value'])
            except (TypeError, ValueError):
                pass
        elif args.get('delta') is not None:
            try:
                current_val = current_val + float(args['delta'])
            except (TypeError, ValueError):
                pass
        new_status = 'done' if args.get('mark_done') else None
        updated = update_goal(
            user_id, goal['id'], status=new_status, current_value=current_val, append_note=note,
        )
        return {
            'ok': True, 'goal': _compact_goal(updated),
            '_record': {'action': 'goal_progress', 'id': goal['id'], 'content': f"{goal['title']}：{note}"},
        }

    if name == 'propose_goal':
        title = str(args.get('title') or '').strip()[:60]
        if not title:
            return {'ok': False, 'error': 'title 不能为空'}
        reason = str(args.get('reason') or '').strip()
        gid, created = add_goal(
            user_id, title, horizon=str(args.get('horizon') or 'quarter'),
            status='proposed', metric=str(args.get('metric') or ''),
            target_value=args.get('target_value'), note=reason or '智能体提案，待你确认后启用',
        )
        return {
            'ok': True, 'goal_id': gid, 'created': created, 'status': 'proposed',
            'hint': '已生成目标提案，需对方确认后才正式启用，请勿说已经替他定了目标',
            '_record': {'action': 'propose_goal', 'id': gid, 'content': title},
        }

    if name == 'schedule_reminder':
        content = str(args.get('content') or '').strip()
        remind_local_raw = str(args.get('remind_at') or '').strip()
        try:
            rid, created = add_agent_reminder(user_id, content, remind_local_raw, source='chat')
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        rem = get_agent_reminder(rid)
        if rem['remind_at'] <= utc_now().strftime(DEFAULT_FMT):
            with get_db_context() as conn:
                conn.execute("UPDATE agent_reminders SET status='cancelled' WHERE id=? AND status='pending'", (rid,))
            return {'ok': False, 'error': '提醒时间已经过去了，请核对今天日期和未来时间（参考背景里的当前本地时间）'}
        remind_local = utc_to_local(rem['remind_at'], fmt='%Y-%m-%d %H:%M')
        return {
            'ok': True, 'reminder_id': rid, 'created': created, 'remind_at': remind_local,
            'confirm_text': f"已设好 {remind_local} 的提醒：{content[:40]}",
            '_record': {'action': 'reminder', 'id': rid, 'content': f"{remind_local} {content[:60]}"},
        }

    if name == 'create_draft':
        from backend.models import create_post
        from backend.models.knowledge import create_knowledge_doc
        title = str(args.get('title') or '').strip()[:80]
        content = str(args.get('content') or '').strip()
        target = str(args.get('target') or 'post').strip()
        if not title or not content:
            return {'ok': False, 'error': 'title 和 content 都不能为空'}
        if len(content) > 30000:
            content = content[:30000]
        if target == 'knowledge':
            doc_id = create_knowledge_doc(
                title=title, content=content, category_id=None,
                is_published=False, author_id=user_id,
            )
            url = f'/knowledge/doc/{doc_id}/edit'
        else:
            doc_id = create_post(
                title=title, content=content, is_published=False,
                category_id=None, author_id=user_id, access_level='private',
                post_type='blog', content_format='markdown',
            )
            url = f'/admin/edit/{doc_id}'
        return {
            'ok': True, 'draft_id': doc_id, 'url': url, 'is_published': False,
            'target': target,
            '_record': {'action': 'draft', 'id': doc_id, 'content': title},
        }

    return None


def execute_agent_tool(user_id, name, arguments, conversation_id=None, viewer_role=None, allowed_groups=None, allowed_tool_names=None):
    """统一工具执行入口：返回 (JSON 结果字符串, meta 动作记录或 None)。

    ok 字段严格反映执行结果；_record 键在执行器内部剥离后转为 meta 记录返回。
    """
    groups = set(allowed_groups or ALL_TOOL_GROUPS)
    entry = TOOL_REGISTRY.get(name)
    if (not entry or entry['group'] not in groups
            or (allowed_tool_names is not None and name not in allowed_tool_names)):
        return _ok({'ok': False, 'error': f'当前环境未开放工具: {name}'}), None

    if isinstance(arguments, str):
        try:
            args = json.loads(arguments or '{}')
        except json.JSONDecodeError:
            return _ok({'ok': False, 'error': '参数不是有效 JSON'}), None
    elif isinstance(arguments, dict):
        args = arguments
    else:
        args = {}
    if not isinstance(args, dict):
        return _ok({'ok': False, 'error': '参数必须是 JSON 对象'}), None

    try:
        if entry['group'] == TOOL_GROUP_MEMORY:
            return execute_memory_tool(user_id, name, args, conversation_id=conversation_id)

        result = _execute_read_or_write(user_id, name, args, conversation_id=conversation_id, viewer_role=viewer_role)
        if result is None:
            return _ok({'ok': False, 'error': f'未知工具: {name}'}), None
        record = result.pop('_record', None)
        return _ok(result), record
    except Exception as exc:
        logger.warning('执行智能体工具失败 %s: %s', name, exc)
        return _ok({'ok': False, 'error': f'工具执行失败：{str(exc)[:160]}'}), None


def build_agent_tool_executor(user_id, conversation_id=None, viewer_role=None, allowed_groups=None, allowed_tool_names=None):
    def executor(name, arguments):
        return execute_agent_tool(
            user_id, name, arguments, conversation_id=conversation_id,
            viewer_role=viewer_role, allowed_groups=allowed_groups,
            allowed_tool_names=allowed_tool_names,
        )
    return executor
