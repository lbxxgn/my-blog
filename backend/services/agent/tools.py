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
from backend.services.companion.memory.tools import MEMORY_TOOL_SPECS
from backend.services.companion.memory.tools import execute_memory_tool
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
        '跨空间混合搜索原始记录：文章（blog）、日常随记（note）、知识库文档（knowledge，含浏览器扩展采集的外部资料）。用于找原文细节、某主题我写过什么、按标签找记录；与 recall_memory（查已提炼的长期记忆）区分。返回带日期、ID 和 URL 的片段，片段不够时可再调 get_full_document。',
        {
            'query': {'type': 'string', 'description': '搜索关键词或自然语言问题（提取核心词，不要整段复制无关词）'},
            'scope': {
                'type': 'string', 'enum': ['all', 'blog', 'note', 'knowledge'],
                'description': '搜索范围，默认 all（文章 + 日常随记 + 知识库）',
            },
            'tag': {'type': 'string', 'description': '可选标签过滤（如“工作”“读书”），只返回打了该标签的笔记/文章'},
            'start_date': {'type': 'string', 'description': '可选起始日期（本地 YYYY-MM-DD），按事件发生日期过滤'},
            'end_date': {'type': 'string', 'description': '可选结束日期（本地 YYYY-MM-DD，含当天）'},
            'limit': {'type': 'integer', 'description': '返回条数，默认 6，最多 12'},
        },
        required=['query'],
    ),
    _tool(
        'get_timeline', TOOL_GROUP_READ,
        '按本地日期范围拉取时间线（日常随记 + 文章/知识库记录 + 该时段提醒）。当对方问“某天/某周发生了什么/我那段时间在忙什么”时优先用这个，比向量检索更适合精确时间范围问题。',
        {
            'start_date': {'type': 'string', 'description': '开始日期 YYYY-MM-DD（本地）'},
            'end_date': {'type': 'string', 'description': '结束日期 YYYY-MM-DD（本地，含当天），单日可省略'},
            'limit': {'type': 'integer', 'description': '最多返回条数，默认 30'},
        },
        required=['start_date'],
    ),
    _tool(
        'get_full_document', TOOL_GROUP_READ,
        '按类型和 ID 读取单条完整内容（默认最多 6000 字，可用 offset 翻页；文章类结果还附标签与双向链接笔记）。只在 search_records 或时间线给出的片段不足以回答时调用。',
        {
            'source_type': {'type': 'string', 'enum': ['blog', 'note', 'knowledge']},
            'id': {'type': 'integer'},
            'offset': {'type': 'integer', 'description': '起始字符位置，默认 0'},
        },
        required=['source_type', 'id'],
    ),
    _tool(
        'look_at_images', TOOL_GROUP_READ,
        '真正查看某篇记录里的图片像素内容（而不只是标题/alt）：传入 source_type（blog/note/knowledge）和记录 id（来自 search_records/get_full_document/get_timeline）。当对方问某篇里的照片、截图、白板、图表内容或让你看图分析时调用。图片会在下一轮自动进入你的视野。',
        {
            'source_type': {'type': 'string', 'enum': ['blog', 'note', 'knowledge'], 'description': '记录类型，普通文章传 blog，日常随记传 note，知识库传 knowledge'},
            'id': {'type': 'integer', 'description': '记录 ID'},
            'limit': {'type': 'integer', 'description': '最多看几张，默认 4（最多 4 张）'},
        },
        required=['source_type', 'id'],
    ),
    _tool(
        'list_tags', TOOL_GROUP_READ,
        '列出对方记录里最常用的标签及使用次数，方便按标签检索或归类前确认已有标签名。',
        {
            'query': {'type': 'string', 'description': '可选标签名过滤关键词'},
        },
    ),
    _tool(
        'list_categories', TOOL_GROUP_READ,
        '列出博客与知识库的分类列表（id、名称、所属空间），移动文档分类前可先查分类 ID。',
        {},
    ),
    _tool(
        'fetch_url', TOOL_GROUP_READ,
        '读取一个公开网页文章的正文（自动去导航/脚本、防内网地址）。当对方发来链接让你看看、总结网页或结合网页内容讨论时使用；内容较长可用 offset 继续读。',
        {
            'url': {'type': 'string', 'description': '完整的 http(s) 网页链接'},
            'offset': {'type': 'integer', 'description': '从第几个字符开始读，默认 0'},
        },
        required=['url'],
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
        '查询对方已设置但尚未触发的定时提醒列表（含重复周期）。',
        {
            'include_history': {'type': 'boolean', 'description': '是否同时返回已发送/已完成的提醒，默认 false'},
        },
    ),
    _tool(
        'create_journal', TOOL_GROUP_WRITE,
        '把对方口述的日常事件、心情或观察记成一条私密日常随记（存进 posts(type=\'note\')、默认私密、不进 RSS；本人登录首页可见带随记私密标）。适合记录今天发生的事、此刻状态或复盘片段。返回 ok=true 后才可以确认已记下。',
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
        'update_document', TOOL_GROUP_WRITE,
        '修改对方已有的日常随记或未发布草稿正文（追加或整篇替换；已正式发布的公开文章/知识库文档不能直接改，可建议另存草稿）。系统会自动保存修改前版本快照。返回 ok=true 后才能说改好了。',
        {
            'id': {'type': 'integer', 'description': '知识库文档或随记 ID（先用 search_records 查到准确 ID）'},
            'post_type': {'type': 'string', 'enum': ['blog', 'knowledge'], 'description': '默认 blog（日常随记也传 blog）'},
            'mode': {'type': 'string', 'enum': ['append', 'replace'], 'description': 'append=在末尾追加（默认），replace=整篇替换'},
            'content': {'type': 'string', 'description': '要追加或替换的新正文'},
            'title': {'type': 'string', 'description': '可选：同时修改标题'},
        },
        required=['id', 'content'],
    ),
    _tool(
        'organize_document', TOOL_GROUP_WRITE,
        '给对方的笔记、文章或知识库文档设置标签、调整分类（只整理标签/归类，不修改正文、不改变发布状态）。',
        {
            'id': {'type': 'integer'},
            'post_type': {'type': 'string', 'enum': ['blog', 'knowledge'], 'description': '默认 blog'},
            'tags': {'type': 'array', 'items': {'type': 'string'}, 'description': '设置后的完整标签列表（会替换原标签，最多 8 个；先说明或保留原标签可用 list_tags/全文确认）'},
            'category_id': {'type': 'integer', 'description': '可选目标分类 ID（0 表示移出分类）'},
        },
        required=['id'],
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
        '创建定时提醒（支持单次、每天、每周固定星期重复；到点推送并在对话流出现）。必须根据当前本地时间换算成首次触发的本地日期时间；返回 ok=true 后才能说设好了。周期提醒会自动推进到下一次，不需要对方每天重设。',
        {
            'content': {'type': 'string', 'description': '到点提醒对方什么内容（一句话）'},
            'remind_at': {'type': 'string', 'description': '首次提醒触发的本地日期时间 YYYY-MM-DD HH:MM（24小时制）；若该时间已过且为周期提醒，系统会自动顺延到下一期'},
            'repeat_type': {'type': 'string', 'enum': ['none', 'daily', 'weekly'], 'description': 'none=单次（默认），daily=每天，weekly=每周固定星期'},
            'repeat_weekdays': {'type': 'array', 'items': {'type': 'integer'}, 'description': 'repeat_type=weekly 时的星期数组（0=周一，6=周日，如 [0,2,4] 表示周一三五）；省略则按首次触发那天星期'},
        },
        required=['content', 'remind_at'],
    ),
    _tool(
        'create_draft', TOOL_GROUP_PROPOSE,
        '把一段想沉淀的内容整理成未发布、私密的博客或知识库草稿（绝不直接发布）。对方说“整理成草稿/写成一篇存起来”时使用；完成后给出编辑链接，说明只是草稿。返回 ok=true 后才能确认已创建。',
        {
            'title': {'type': 'string', 'description': '草稿标题（≤80字）'},
            'content': {'type': 'string', 'description': '草稿正文（纯 Markdown 段落，不要用 <p> 等 HTML 标签，也不要写“配图建议/这里插图”等说明；需要插图的位置单独一行写 [[image:编号]]，编号对应 images 顺序）'},
            'target': {'type': 'string', 'enum': ['post', 'knowledge'], 'description': 'post=博客草稿（默认），knowledge=知识库草稿'},
            'images': {'type': 'array', 'items': {'type': 'string'}, 'description': '可选：配进草稿的图片 URL 数组（优先取上下文 <user_uploaded_images> 里的真实地址，按编号顺序；不填时系统自动取对方最近发来的图片）'},
        },
        required=['title', 'content'],
    ),
    _tool(
        'prepare_publish', TOOL_GROUP_PROPOSE,
        '为对方的未发布草稿准备“确认发布”卡片。此工具本身绝不发布文章，只生成一次性确认令牌；对方必须亲自点击回复里的「确认发布」按钮后系统才会发布。对方明确要求“发布这篇草稿”时调用它。',
        {
            'post_id': {'type': 'integer', 'description': '要发布的未发布草稿 ID'},
            'post_type': {'type': 'string', 'enum': ['blog', 'knowledge'], 'description': '默认 blog'},
        },
        required=['post_id'],
    ),
]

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

TOOL_STATUS_LABELS = {
    'look_at_images': '正在加载图片准备看图…',
    'recall_memory': '正在回忆相关长期记忆…',
    'save_memory': '正在记住这条…',
    'update_memory': '正在更新这条记忆…',
    'forget_memory': '正在忘掉这条…',
    'search_records': '正在搜索你的文章、随记和知识库…',
    'get_timeline': '正在翻那段时间的时间线…',
    'get_full_document': '正在读这条记录的完整内容…',
    'list_tags': '正在看你的标签…',
    'list_categories': '正在看分类目录…',
    'fetch_url': '正在读取网页正文…',
    'list_goals': '正在看你的目标清单…',
    'list_reminders': '正在看你的提醒列表…',
    'create_journal': '正在记进私密随记…',
    'update_document': '正在修改文档（先留版本快照）…',
    'organize_document': '正在整理标签与分类…',
    'update_goal_progress': '正在记下目标进展…',
    'propose_goal': '正在准备目标提案…',
    'schedule_reminder': '正在设置提醒…',
    'create_draft': '正在整理成未发布草稿…',
    'prepare_publish': '正在准备发布确认（不会直接发布）…',
}


def tool_label_for(name):
    return TOOL_STATUS_LABELS.get(name, '正在处理…')


_BASE_TURN_TOOL_NAMES = (
    'recall_memory', 'save_memory', 'update_memory', 'forget_memory',
    'search_records', 'get_timeline', 'get_full_document',
    'create_journal', 'create_draft', 'fetch_url',
)


def tool_specs_for_turn(user_id=None, message='', mode='chat', include_vision=False):
    """按本轮问题意图给出精简且够用的工具子集，减少 schema token 与误选。"""
    import re
    text = str(message or '')
    names = list(_BASE_TURN_TOOL_NAMES)
    if include_vision:
        names.append('look_at_images')
    if re.search(r'提醒|闹钟|叫我|定时|别忘了|每周|每天.{0,8}(?:点|提醒|起|睡|喝水|吃药)', text):
        names.extend(['schedule_reminder', 'list_reminders'])
    if mode in ('decision', 'perspective') or re.search(r'目标|计划|进展|复盘|习惯|坚持|打卡|规划', text):
        names.extend(['list_goals', 'propose_goal', 'update_goal_progress'])
    if re.search(r'修改|改一下|帮我改|更新|追加|替换|润色|整理|标签|分类|发布|归档|归类', text):
        names.extend(['update_document', 'organize_document', 'prepare_publish'])
    if re.search(r'标签|tag', text, re.I):
        names.append('list_tags')
    if re.search(r'分类|目录|栏目', text):
        names.append('list_categories')
    seen = set()
    ordered = []
    for n in names:
        if n in TOOL_REGISTRY and n not in seen:
            seen.add(n)
            ordered.append(TOOL_REGISTRY[n]['spec'])
    return ordered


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


def _execute_read_or_write(user_id, name, args, conversation_id=None, viewer_role=None, image_sink=None):
    from backend.services.agent.search import (
        ALL_SCOPES,
        get_full_document,
        get_timeline,
        search_records,
    )

    if name == 'look_at_images':
        if image_sink is None:
            return {'ok': False, 'error': '当前对话未开启看图能力（可在智能体设置里开启或切换支持多模态的对话模型）'}
        try:
            doc_id = int(args.get('id'))
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'id 必须是整数'}
        from backend.services.agent.vision import build_image_blocks, get_post_images_for_viewer
        max_imgs = min(max(int(args.get('limit') or 4), 1), 4)
        found = get_post_images_for_viewer(
            user_id, str(args.get('source_type') or 'blog'), doc_id,
            limit=max_imgs, viewer_role=viewer_role,
        )
        if not found:
            return {'ok': False, 'error': '找不到这条记录或当前无权查看它的图片'}
        if not found['images']:
            return {'ok': True, 'count': 0, 'title': found['title'], 'message': '这篇记录正文里没有图片，直接按文字内容回答即可'}
        blocks, infos = build_image_blocks(found['images'], max_count=max_imgs)
        if not blocks:
            return {'ok': False, 'error': '图片文件暂时读不出来（可能已被清理或格式不支持）'}
        image_sink.extend(blocks)
        return {
            'ok': True, 'count': len(blocks), 'title': found['title'],
            'images': [{'url': it['url'], 'alt': it['alt']} for it in infos],
            'note': '图片已加载到下一轮对话里，请直接观察图片内容回答，不要复述本提示。',
            '_record': {'action': 'look_images', 'id': doc_id, 'count': len(blocks),
                        'content': f"查看了《{found['title']}》的 {len(blocks)} 张图片"},
        }

    if name == 'search_records':
        query = str(args.get('query') or '').strip()[:300]
        tag = str(args.get('tag') or '').strip()[:40]
        if not query and not tag:
            return {'ok': False, 'error': 'query 不能为空（只按标签筛选时 query 可填标签名）'}
        scope_arg = str(args.get('scope') or 'all').strip()
        legacy_scope_map = {'journal': 'note', 'card': 'knowledge', 'annotation': 'knowledge'}
        scope_arg = legacy_scope_map.get(scope_arg, scope_arg)
        scopes = list(ALL_SCOPES) if scope_arg in ('', 'all') else [scope_arg]
        scopes = [s for s in scopes if s in ALL_SCOPES]
        limit = min(max(int(args.get('limit') or 6), 1), 12)
        items = search_records(
            user_id, query, scopes=scopes, tag=tag or None,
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
                {
                    'reminder_id': r['id'], 'content': r['content'], 'remind_at': r['remind_local'],
                    'status': r['status'], 'repeat': r.get('repeat_label') or '',
                }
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
                access_level='private', source='agent_chat', title_rule='sentence',
            )
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        entry = get_unified_note_item(user_id, eid)
        return {
            'ok': True, 'entry_id': eid, 'created': created, 'date': entry['entry_date'],
            'url': entry.get('url') or '', 'preview': content[:120],
            '_record': {'action': 'journal', 'id': eid, 'content': content[:120], 'created': created,
                        'url': entry.get('url') or ''},
        }

    if name == 'list_tags':
        kw = str(args.get('query') or '').strip()[:30]
        from backend.utils.text import escape_like
        params = [user_id]
        sql = (
            'SELECT t.name AS name, COUNT(DISTINCT p.id) AS count FROM tags t '
            'JOIN post_tags pt ON pt.tag_id = t.id '
            'JOIN posts p ON p.id = pt.post_id AND p.deleted_at IS NULL AND p.author_id = ?'
        )
        if kw:
            sql += " WHERE t.name LIKE ? ESCAPE '\\'"
            params.append(f'%{escape_like(kw)}%')
        sql += ' GROUP BY t.id ORDER BY count DESC, t.name ASC LIMIT 60'
        with get_db_context() as conn:
            rows = conn.execute(sql, params).fetchall()
        return {'ok': True, 'tags': [{'name': r['name'], 'count': r['count']} for r in rows]}

    if name == 'list_categories':
        with get_db_context() as conn:
            rows = conn.execute(
                'SELECT id, name, space, parent_id FROM categories ORDER BY space ASC, sort_order ASC, id ASC LIMIT 150'
            ).fetchall()
        return {'ok': True, 'categories': [dict(r) for r in rows]}

    if name == 'fetch_url':
        from backend.services.agent.webfetch import read_web_page_chunk
        try:
            data = read_web_page_chunk(args.get('url'), offset=args.get('offset') or 0)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        except Exception as exc:
            logger.info('fetch_url 抓取失败: %s', exc)
            return {'ok': False, 'error': f'网页暂时读取失败：{str(exc)[:120]}'}
        return {'ok': True, **data}

    if name in ('update_document', 'organize_document'):
        try:
            doc_id = int(args.get('id'))
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'id 必须是整数'}
        pt_arg = str(args.get('post_type') or '').strip()
        with get_db_context() as conn:
            if pt_arg in ('blog', 'knowledge'):
                row = conn.execute(
                    'SELECT id, title, content, content_format, post_type, type, author_id, is_published, category_id '
                    'FROM posts WHERE id = ? AND post_type = ? AND deleted_at IS NULL',
                    (doc_id, pt_arg),
                ).fetchone()
            else:
                row = conn.execute(
                    'SELECT id, title, content, content_format, post_type, type, author_id, is_published, category_id '
                    'FROM posts WHERE id = ? AND deleted_at IS NULL',
                    (doc_id,),
                ).fetchone()
        if not row:
            return {'ok': False, 'error': '没找到这篇文档或随记，请先用 search_records 确认 ID 和类型'}
        post_type = 'knowledge' if row['post_type'] == 'knowledge' else 'blog'
        d = dict(row)
        if d['author_id'] != user_id:
            return {'ok': False, 'error': '只能修改你自己的文档'}
        url = f'/knowledge/doc/{doc_id}' if post_type == 'knowledge' else f'/post/{doc_id}'

        if name == 'update_document':
            is_note = d.get('type') == 'note'
            if not is_note and d.get('is_published'):
                return {
                    'ok': False,
                    'error': '这篇已经正式发布了，为保护公开内容我不直接覆盖正文；可以帮你另存一份修改后的草稿，或到编辑页手动修改。',
                }
            new_piece = str(args.get('content') or '').strip()
            new_title = str(args.get('title') or '').strip()[:120]
            if not new_piece and not new_title:
                return {'ok': False, 'error': 'content 不能为空'}
            mode = str(args.get('mode') or 'append').strip()
            is_markdown = d.get('content_format') == 'markdown' or post_type == 'knowledge'
            from backend.services.agent.notes import build_note_html
            piece_formatted = new_piece if (is_markdown or new_piece.lstrip().startswith('<')) else build_note_html(new_piece)
            if mode == 'replace':
                merged_content = piece_formatted
            else:
                sep = '\n\n' if is_markdown else ''
                merged_content = (d.get('content') or '') + (sep if d.get('content') else '') + piece_formatted

            from backend.models.db import _safe_replace_post_fts
            from backend.models.revisions import create_post_revision
            create_post_revision(doc_id)
            final_title = new_title or d['title']
            with get_db_context() as conn:
                cur = conn.cursor()
                cur.execute(
                    'UPDATE posts SET title = ?, content = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
                    (final_title, merged_content, doc_id),
                )
                _safe_replace_post_fts(cur, doc_id)
            try:
                from backend.models.posts import _enqueue_post_embedding
                _enqueue_post_embedding(doc_id, post_type=post_type)
            except Exception:
                pass
            return {
                'ok': True, 'id': doc_id, 'title': final_title, 'url': url,
                'mode': mode, 'is_published': bool(d.get('is_published')),
                'message': '已更新并保留了修改前版本快照',
                '_record': {'action': 'update_doc', 'id': doc_id, 'content': final_title, 'url': url},
            }

        # organize_document
        tag_names = None
        if isinstance(args.get('tags'), list):
            tag_names = [str(t).strip()[:30] for t in args['tags'] if str(t).strip()][:8]
        cat_id = args.get('category_id')
        if tag_names is None and cat_id is None:
            return {'ok': False, 'error': '请至少提供 tags 或 category_id 之一'}
        from backend.models.tags import set_post_tags
        with get_db_context() as conn:
            if cat_id is not None:
                try:
                    cat_id_int = int(cat_id)
                except (TypeError, ValueError):
                    return {'ok': False, 'error': 'category_id 必须是整数'}
                if cat_id_int > 0:
                    cat_row = conn.execute('SELECT id FROM categories WHERE id = ?', (cat_id_int,)).fetchone()
                    if not cat_row:
                        return {'ok': False, 'error': f'分类 ID {cat_id_int} 不存在，可先调 list_categories 查看'}
                conn.execute(
                    'UPDATE posts SET category_id = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?',
                    (cat_id_int or None, doc_id),
                )
        if tag_names is not None:
            set_post_tags(doc_id, tag_names)
        parts = []
        if tag_names is not None:
            parts.append('标签：' + ('、'.join(tag_names) or '（已清空）'))
        if cat_id is not None:
            parts.append('已调整分类')
        return {
            'ok': True, 'id': doc_id, 'title': d['title'], 'url': url,
            'tags': tag_names, 'category_id': cat_id,
            '_record': {'action': 'organize', 'id': doc_id, 'content': f"{d['title']}（{'；'.join(parts)}）", 'url': url},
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
        repeat_type = str(args.get('repeat_type') or 'none').strip().lower()
        repeat_weekdays = args.get('repeat_weekdays') if isinstance(args.get('repeat_weekdays'), list) else None
        try:
            from backend.models.agent_platform import compute_next_remind_utc, parse_local_datetime
            from backend.utils.timezone import local_now
            _first_utc, first_local_str = parse_local_datetime(remind_local_raw)
            local_now_dt = local_now()
            first_local_dt = datetime.strptime(first_local_str, '%Y-%m-%d %H:%M')
            if repeat_type in ('daily', 'weekly') and first_local_dt <= local_now_dt:
                nxt_utc = compute_next_remind_utc(_first_utc, repeat_type, repeat_weekdays)
                if nxt_utc:
                    remind_local_raw = utc_to_local(nxt_utc, fmt='%Y-%m-%d %H:%M')
            rid, created = add_agent_reminder(
                user_id, content, remind_local_raw, source='chat',
                repeat_type=repeat_type, repeat_weekdays=repeat_weekdays,
            )
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        rem = get_agent_reminder(rid)
        if rem['remind_at'] <= utc_now().strftime(DEFAULT_FMT):
            with get_db_context() as conn:
                conn.execute("UPDATE agent_reminders SET status='cancelled' WHERE id=? AND status='pending'", (rid,))
            return {'ok': False, 'error': '提醒时间已经过去了，请核对今天日期和未来时间（参考背景里的当前本地时间）'}
        remind_local = utc_to_local(rem['remind_at'], fmt='%Y-%m-%d %H:%M')
        repeat_label = rem.get('repeat_label') or ''
        confirm_text = f"已设好 {repeat_label + ' ' if repeat_label else ''}{remind_local} 的提醒：{content[:40]}"
        return {
            'ok': True, 'reminder_id': rid, 'created': created, 'remind_at': remind_local,
            'repeat_type': rem.get('repeat_type') or 'none', 'repeat_label': repeat_label,
            'confirm_text': confirm_text,
            '_record': {'action': 'reminder', 'id': rid, 'content': f"{repeat_label + ' ' if repeat_label else ''}{remind_local} {content[:60]}"},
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
        images_raw = args.get('images')
        images = (
            [u.strip() for u in images_raw if isinstance(u, str) and u.strip()][:6]
            if isinstance(images_raw, list) else []
        )
        if not images:
            images = _recent_user_image_urls(user_id, conversation_id)
        from backend.utils.source_blocks import place_images_in_markdown
        content = place_images_in_markdown(content, images)
        if not content.strip():
            return {'ok': False, 'error': '草稿正文为空'}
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
            '_record': {'action': 'draft', 'id': doc_id, 'content': title, 'url': url},
        }

    if name == 'prepare_publish':
        from backend.models.agent_platform import create_agent_confirmation
        try:
            post_id = int(args.get('post_id'))
        except (TypeError, ValueError):
            return {'ok': False, 'error': 'post_id 必须是整数'}
        pt_arg = str(args.get('post_type') or '').strip()
        with get_db_context() as conn:
            if pt_arg in ('blog', 'knowledge'):
                row = conn.execute(
                    'SELECT id, title, post_type, author_id, is_published FROM posts WHERE id = ? AND post_type = ? AND deleted_at IS NULL',
                    (post_id, pt_arg),
                ).fetchone()
            else:
                row = conn.execute(
                    'SELECT id, title, post_type, author_id, is_published FROM posts WHERE id = ? AND deleted_at IS NULL',
                    (post_id,),
                ).fetchone()
        if not row or row['author_id'] != user_id:
            return {'ok': False, 'error': '没找到这篇属于对方的草稿'}
        if row['is_published']:
            return {'ok': False, 'error': f"《{row['title']}》已经是发布状态，不需要再发布"}
        token = create_agent_confirmation(user_id, 'publish_post', post_id, ttl_minutes=30)
        return {
            'ok': True, 'post_id': post_id, 'title': row['title'],
            'confirmation_token': token,
            'expires_in_minutes': 30,
            'hint': '尚未发布！请明确告诉对方：我在下面放了一张确认卡片，你亲自点「确认发布」后才会正式发布（30 分钟内有效）。',
            '_record': {
                'action': 'confirm_publish', 'id': post_id, 'content': row['title'] or '未命名草稿',
                'token': token,
            },
        }

    return None


def execute_agent_tool(user_id, name, arguments, conversation_id=None, viewer_role=None, allowed_groups=None, allowed_tool_names=None,
                       image_sink=None):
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

        result = _execute_read_or_write(
            user_id, name, args, conversation_id=conversation_id,
            viewer_role=viewer_role, image_sink=image_sink,
        )
        if result is None:
            return _ok({'ok': False, 'error': f'未知工具: {name}'}), None
        record = result.pop('_record', None)
        return _ok(result), record
    except Exception as exc:
        logger.warning('执行智能体工具失败 %s: %s', name, exc)
        return _ok({'ok': False, 'error': f'工具执行失败：{str(exc)[:160]}'}), None


def _recent_user_image_urls(user_id, conversation_id=None):
    """取本次对话（缺省跨会话按最近）最近一条带图用户消息里的真实图片 URL，按原顺序返回。"""
    try:
        if conversation_id is not None:
            sql = (
                "SELECT meta_json FROM companion_messages "
                "WHERE role = 'user' AND conversation_id = ? ORDER BY id DESC LIMIT 20"
            )
            params = (conversation_id,)
        else:
            sql = (
                "SELECT m.meta_json FROM companion_messages m "
                "JOIN companion_conversations c ON c.id = m.conversation_id "
                "WHERE m.role = 'user' AND c.user_id = ? ORDER BY m.id DESC LIMIT 20"
            )
            params = (user_id,)
        with get_db_context() as conn:
            rows = conn.execute(sql, params).fetchall()
    except Exception:
        return []
    for row in rows:
        try:
            meta = json.loads(row['meta_json'] or '{}')
        except (ValueError, TypeError):
            continue
        imgs = meta.get('images') if isinstance(meta, dict) else None
        if not isinstance(imgs, list) or not imgs:
            continue
        urls = []
        for it in imgs:
            u = it.get('url') if isinstance(it, dict) else it
            if isinstance(u, str) and u.strip().startswith(('/static/uploads/', 'https://', 'http://')):
                s = u.strip()
                if len(s) <= 1200 and s not in urls:
                    urls.append(s)
        if urls:
            return urls[:6]
    return []


def build_agent_tool_executor(user_id, conversation_id=None, viewer_role=None, allowed_groups=None, allowed_tool_names=None,
                              image_sink=None):
    def executor(name, arguments):
        return execute_agent_tool(
            user_id, name, arguments, conversation_id=conversation_id,
            viewer_role=viewer_role, allowed_groups=allowed_groups,
            allowed_tool_names=allowed_tool_names, image_sink=image_sink,
        )
    return executor
