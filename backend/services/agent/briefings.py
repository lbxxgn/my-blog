"""早间简报、晚间复盘与周度成长审计：基于事件流、目标与历史记录生成并投递。"""

import logging
import time
from collections import Counter
from datetime import datetime, timedelta

from backend.models import (
    add_companion_message,
    create_knowledge_doc,
    get_db_context,
    get_or_create_general_conversation,
    list_companion_user_assertions,
)
from backend.models.agent_platform import (
    list_goals,
    record_agent_run,
    update_schedule_run,
)
from backend.services.agent.models import ROLE_CHAT, ROLE_REASON, resolve_role_provider
from backend.services.agent.notify import send_user_notification
from backend.services.agent.notes import list_unified_notes
from backend.utils.timezone import DEFAULT_FMT, local_now, local_to_utc

logger = logging.getLogger(__name__)

BRIEFING_KINDS = ('morning', 'evening', 'weekly')


def _goals_lines(user_id):
    lines = []
    for g in list_goals(user_id, statuses=['active'], limit=6):
        goal_str = f"- {g['title']}（目标 {g.get('target_value') if g.get('target_value') is not None else '未定数值'}{g.get('metric') or ''}，当前 {g.get('current_value') or 0}）"
        recent = (g.get('notes') or [])[-2:]
        for n in recent:
            goal_str += f"\n  进展：{n.get('text', '')}"
        lines.append(goal_str)
    return '\n'.join(lines) or '（暂无进行中的正式目标）'


def _today_reminders_text(user_id, target_local_date):
    day_start_local = datetime.combine(target_local_date, datetime.min.time())
    start_utc = local_to_utc(day_start_local).strftime(DEFAULT_FMT)
    end_utc = local_to_utc(day_start_local + timedelta(days=1)).strftime(DEFAULT_FMT)
    with get_db_context() as conn:
        rows = conn.execute(
            "SELECT content, remind_at FROM agent_reminders WHERE user_id = ? AND status = 'pending' AND remind_at >= ? AND remind_at < ? ORDER BY remind_at LIMIT 10",
            (user_id, start_utc, end_utc),
        ).fetchall()
    if not rows:
        return '（今天暂无已排定的提醒）'
    from backend.utils.timezone import utc_to_local
    return '\n'.join(f"- {utc_to_local(r['remind_at'], fmt='%H:%M')}：{r['content']}" for r in rows)


def _on_this_day(user_id, today):
    mmdd = today.strftime('%m-%d')
    with get_db_context() as conn:
        rows = conn.execute(
            """SELECT id, title, created_at FROM posts
               WHERE author_id = ? AND post_type = 'blog' AND is_published = 1 AND deleted_at IS NULL
                 AND strftime('%m-%d', datetime(created_at, '+8 hours')) = ?
                 AND CAST(strftime('%Y', datetime(created_at, '+8 hours')) AS INTEGER) < ?
               ORDER BY created_at DESC LIMIT 4""",
            (user_id, mmdd, today.year),
        ).fetchall()
    return [(r['title'] or '未命名记录', f"/post/{r['id']}", str(r['created_at'])[:4]) for r in rows]


def _empty_journal_streak(user_id, today):
    """计算距离最近一次历史记录连续断档的天数；从未记过的新用户返回 0（不催更）。"""
    recent = list_unified_notes(
        user_id, start_date=(today - timedelta(days=14)).isoformat(),
        end_date=(today - timedelta(days=1)).isoformat(), limit=200, desc=True,
    )
    dates = sorted({e.get('entry_date') for e in recent if e.get('entry_date')}, reverse=True)
    last_d = dates[0] if dates else None
    if not last_d:
        return 0
    try:
        last_date = datetime.strptime(last_d, '%Y-%m-%d').date()
    except ValueError:
        return 0
    return max(0, (today - last_date).days - 1)


def _call_text_briefing(user_id, role, prompt, system_prompt, max_tokens=900, provider=None):
    t0 = time.monotonic()
    prov = resolve_role_provider(user_id, role, provider=provider)
    supports_thinking = bool(getattr(prov, 'SUPPORTS_THINKING_LEVEL', False))
    kwargs = {'thinking_level': 'low'} if supports_thinking else {}
    res = prov.generate_text(
        prompt, system_prompt=system_prompt, temperature=0.5, max_tokens=max_tokens, **kwargs,
    )
    text = (res.get('text') or '').strip()
    if not text:
        retry_kwargs = {'thinking_level': 'off'} if supports_thinking else {}
        retry_max_tokens = max(int(max_tokens * 1.5), max_tokens + 600)
        logger.warning(
            '简报模型首次返回为空，关闭思考并放宽 max_tokens=%s 重试 (model=%s)',
            retry_max_tokens, (res or {}).get('model') if isinstance(res, dict) else None,
        )
        retry_res = prov.generate_text(
            prompt, system_prompt=system_prompt, temperature=0.5,
            max_tokens=retry_max_tokens, **retry_kwargs,
        )
        retry_text = (retry_res.get('text') or '').strip() if isinstance(retry_res, dict) else ''
        if retry_text:
            res, text = retry_res, retry_text
    if not text:
        raise ValueError('模型未返回简报内容（已重试仍为空），请稍后重试或检查简报所用模型配置')
    return text, res, int((time.monotonic() - t0) * 1000)


def generate_agent_briefing(user_id, kind, provider=None, push=True, save_to_chat=True):
    """生成指定类型的简报/复盘/周审计；返回内容、来源、对话消息与推送结果。"""
    if kind not in BRIEFING_KINDS:
        raise ValueError('未知的简报类型')
    t_start = time.monotonic()
    today = local_now().date()
    today_str = today.isoformat()
    title = ''
    sources = []
    usage = {}
    latency_ms = 0

    if kind == 'morning':
        yesterday = (today - timedelta(days=1)).isoformat()
        y_entries = list_unified_notes(user_id, start_date=yesterday, end_date=yesterday, limit=20)
        y_lines = '\n'.join(f"- [{e['kind']}] {e['clean_text'][:200]}" for e in y_entries) or '（昨天没有日常速记）'
        goals_text = _goals_lines(user_id)
        reminders_text = _today_reminders_text(user_id, today)
        otd = _on_this_day(user_id, today)
        otd_text = '\n'.join(f"- {yr}年《{t}》" for t, _u, yr in otd) or '（无）'
        if not y_entries and not goals_text.startswith('-') and not reminders_text.startswith('-') and not otd:
            text = "早。昨天没有留下速记，手上也没有排定的提醒。今天只想推进一件事的话，哪件最值当？"
            usage = {'model': '(template)'}
        else:
            prompt = f"""请写一条不超过 180 字的早间简报（口语、像熟悉的朋友，不喊口号）。

【昨天（{yesterday}）的日常记录】
{y_lines}

【进行中的目标】
{goals_text}

【今天的定时提醒】
{reminders_text}

【那年今日写过的旧文】
{otd_text}

要求按自然段落包含三层意思（不要生硬的小标题列表，可用自然换行）：
1. 昨天：从记录里点出一句最具体的事或状态（没记录就直说没留记录，不编造）。
2. 今天：结合目标和提醒给一个今天最值得先推进的建议（若材料少就提一个轻建议）。
3. 一个问题：留一个轻巧、能马上回答的小问题收尾。"""
            text, usage, latency_ms = _call_text_briefing(
                user_id, ROLE_CHAT, prompt, '你是简洁克制的个人晨间伙伴，只说记录里有的事实，不制造焦虑。',
                max_tokens=600, provider=provider)
        title = '☀️ 早安 · 今日简报'
        push_text = text

    elif kind == 'evening':
        e_entries = list_unified_notes(user_id, start_date=today_str, end_date=today_str, limit=30)
        streak = _empty_journal_streak(user_id, today)
        if not e_entries:
            if streak >= 3:
                text = "这几天都没来得及留记录，完全不催你。等你想起来的时候，随口说一句就行：今天什么值得记住、什么消耗了你、明天最重要的一件事是什么？"
            else:
                text = "今天还没留日常记录。想补三句短的吗：\n1. 今天有什么值得记住的小事？\n2. 什么最消耗你？\n3. 明天最重要的一件事是什么？"
            usage = {'model': '(template)'}
            latency_ms = 0
        else:
            body = '\n'.join(
                f"- 时间 {e.get('recorded_local') or e['entry_date']}｜心情 {e.get('mood') or '未写'}｜精力 {e.get('energy') or '-'}：{e['clean_text'][:300]}"
                for e in e_entries
            )
            prompt = f"""请写今晚的轻复盘（180～280 字），基于下面今天的真实记录。

【今日记录（{today_str}）】
{body}

要求：
1. 先用两三句话接住今天实际发生的事和状态（引用具体细节，不空泛总结）。
2. 只给一个新的视角或小的观察，不评价、不说教、不变成心理咨询问诊。
3. 最后最多只问一个问题（如果今天记录已经很完整，也可以不问，直接温柔收尾）。
直接输出正文。"""
            text, usage, latency_ms = _call_text_briefing(
                user_id, ROLE_CHAT, prompt, '你克制、懂分寸，知道复盘不是考核。',
                max_tokens=700, provider=provider)
        title = '🌙 晚间轻复盘'
        push_text = text

    else:  # weekly
        start_date = (today - timedelta(days=today.weekday())).isoformat()
        end_date = today_str
        entries = list_unified_notes(user_id, start_date=start_date, end_date=end_date, limit=200)
        goals_text = _goals_lines(user_id)
        tag_counter = Counter(t for e in entries for t in (e.get('tags') or []))
        mood_counter = Counter(e['mood'] for e in entries if e.get('mood'))
        energy_vals = [int(e['energy']) for e in entries if e.get('energy')]
        entry_lines = '\n'.join(
            f"- {e['entry_date']} [{e['mood'] or '-'} / 精力{e.get('energy') or '-'}] {e['clean_text'][:240]}"
            for e in entries[:80]
        ) or '（本周暂无日常速记）'
        assertions = list_companion_user_assertions(user_id, active_only=True, limit=10)
        assertion_text = '\n'.join(f"- {(a.get('content') or '')[:90]}" for a in assertions if a.get('content')) or '（无）'

        prompt = f"""请写一篇本周（{start_date} ~ {end_date}）的成长审计 Markdown 文档（700～1000 字），必须严格基于以下数据，引用具体记录原话作为证据，不要编造数字或事件。

【本周日常记录（共 {len(entries)} 条）】
{entry_lines}

【统计】
- 标签频次：{dict(tag_counter.most_common(10))}
- 情绪词分布：{dict(mood_counter.most_common(10))}
- 平均精力：{round(sum(energy_vals) / len(energy_vals), 2) if energy_vals else '无数据'}（样本 {len(energy_vals)} 次）

【进行中目标】
{goals_text}

【近期明确断言/自述】
{assertion_text}

请按以下 7 个小标题输出 Markdown（## 二级标题，不要额外前言）：
## 1. 本周一句话
## 2. 时间与主题分布
## 3. 情绪与能量曲线
## 4. 目标进展与阻塞
## 5. 重复模式（附 1～3 条原文证据）
## 6. 下周一个实验（可验证、可放弃）
## 7. 写作种子（3 个可成文的选题，各附一句依据）"""
        md_text, usage, latency_ms = _call_text_briefing(
            user_id, ROLE_REASON, prompt, '你是严谨的成长复盘助手，证据优先，没有数据的栏目直接写“本周数据不足”。',
            max_tokens=3200, provider=provider)
        doc_title = f'成长周审计 {start_date} ~ {end_date}'
        try:
            doc_id = create_knowledge_doc(
                title=doc_title, content=md_text, category_id=None,
                is_published=True, author_id=user_id,
            )
            url = f'/knowledge/doc/{doc_id}'
            sources.append({'id': doc_id, 'title': doc_title, 'url': url})
            text = f"{doc_title}\n\n{md_text[:900]}{'…' if len(md_text) > 900 else ''}\n\n（完整审计文档已存入知识库，点击底部来源打开）"
            title = '📚 本周成长审计已生成'
            push_text = f"{doc_title} 已生成并放入知识库。\n\n{md_text[:400]}…"
        except Exception as exc:
            logger.warning('周审计写入知识库失败，直接返回正文: %s', exc)
            text = f"{doc_title}\n\n{md_text}"
            title = '📚 本周成长审计'
            push_text = md_text[:800]

    message_id = None
    if save_to_chat:
        try:
            conv = get_or_create_general_conversation(user_id)
            msg = add_companion_message(
                conv['id'], 'assistant', text, sources=sources,
                kind='proactive' if kind != 'weekly' else 'message',
                meta={'briefing_kind': kind, 'date': today_str},
            )
            message_id = msg['id']
        except Exception as exc:
            logger.warning('简报写入对话流失败（不影响推送）: %s', exc)

    push_result = send_user_notification(user_id, title, push_text, url='/agent') if push else {'skipped': True}
    total_latency = latency_ms or int((time.monotonic() - t_start) * 1000)
    record_agent_run(
        user_id, f'briefing-{kind}-{int(time.time())}', run_type=f'briefing_{kind}',
        usage=usage if isinstance(usage, dict) else {}, latency_ms=total_latency, status='ok',
        meta={'kind': kind},
    )
    return {
        'success': True, 'kind': kind, 'content': text, 'title': title,
        'message_id': message_id, 'sources': sources, 'push': push_result,
        'model': (usage or {}).get('model'),
    }


def run_scheduled_briefing_task(user_id, kind, run_key=None):
    """后台任务入口：执行简报并按结果更新调度幂等记录。"""
    try:
        result = generate_agent_briefing(user_id, kind, push=True, save_to_chat=True)
    except Exception as exc:
        if run_key:
            update_schedule_run(user_id, kind, run_key, 'failed', detail=str(exc))
        raise
    if run_key:
        update_schedule_run(user_id, kind, run_key, 'done', detail=f"msg={result.get('message_id')}")
    return result
