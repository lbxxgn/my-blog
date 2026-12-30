'\n每周 AI 回顾服务\n\n汇总用户近 7 天（本地时区）的写作活动（文章 / 日常随记 / 知识库），\n调用该用户配置的 chat provider 生成中文每周回顾（Markdown），\n并沉淀为知识库「每周回顾」分类下的文档（同周幂等：已存在则跳过或更新）。\n\n被三处复用：\n- routes/review.py 的「立即生成本周回顾」（review_weekly 持久化队列任务）\n- 任务队列服务中的 run_weekly_review\n- app.py 的 `flask weekly-review` CLI（crontab）\n- tests/routes/test_review.py\n'

import logging
import threading
import re
from datetime import datetime, timedelta

from backend.logger import log_error
from backend.models import (
    get_db_context, get_user_ai_config,
    create_kb_category, create_knowledge_doc, update_knowledge_doc,
)
from backend.utils.timezone import LOCAL_OFFSET, local_now

logger = logging.getLogger(__name__)

REVIEW_CATEGORY_NAME = '每周回顾'
REVIEW_TAG = '每周回顾'


def _local_date(utc_datetime_str):
    """UTC 时间字符串 -> 本地日期 'YYYY-MM-DD'"""
    try:
        dt = datetime.strptime(str(utc_datetime_str)[:19], '%Y-%m-%d %H:%M:%S')
        return (dt + LOCAL_OFFSET).strftime('%Y-%m-%d')
    except (ValueError, TypeError):
        return str(utc_datetime_str or '')[:10]


def current_week_label(now_local=None):
    """当前（本地）ISO 周标签，如 '2026-W39'"""
    now_local = now_local or local_now()
    iso_year, iso_week, _ = now_local.isocalendar()
    return f'{iso_year}-W{iso_week:02d}'


def weekly_review_title(now_local=None):
    return f'每周回顾 {current_week_label(now_local)}'


# =============================================================================
# 统计汇总
# =============================================================================

def collect_weekly_stats(user_id, now_local=None):
    """汇总近 7 天新增的文章 / 日常随记 / 知识库文档（含扩展采集）以及当前草稿积压。"""
    from backend.models import get_lifecycle_status

    now_local = now_local or local_now()
    today = now_local.date()
    week_start_date = today - timedelta(days=6)
    week_start_utc = datetime.combine(week_start_date, datetime.min.time()) - LOCAL_OFFSET
    week_start_str = week_start_utc.strftime('%Y-%m-%d %H:%M:%S')

    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT id, title, post_type, type, is_published, publish_at, access_level, source_url, created_at
            FROM posts
            WHERE author_id = ? AND created_at >= ? AND deleted_at IS NULL
            ORDER BY created_at DESC
        """, (user_id, week_start_str))
        new_posts = []
        for r in cursor.fetchall():
            d = dict(r)
            d['status'] = get_lifecycle_status(d)
            if d.get('post_type') == 'knowledge':
                d['kind_label'] = '知识库'
            elif d.get('type') == 'note':
                d['kind_label'] = '日常随记'
            else:
                d['kind_label'] = '文章'
            new_posts.append(d)

        draft_backlog = cursor.execute("""
            SELECT COUNT(*) AS cnt FROM posts
            WHERE author_id = ? AND post_type = 'blog' AND is_published = 0
              AND publish_at IS NULL AND deleted_at IS NULL
        """, (user_id,)).fetchone()['cnt']

        new_captures = cursor.execute("""
            SELECT COUNT(*) AS cnt FROM posts
            WHERE author_id = ? AND post_type = 'knowledge' AND created_at >= ?
              AND deleted_at IS NULL AND source_url IS NOT NULL AND source_url != ''
        """, (user_id, week_start_str)).fetchone()['cnt']

    return {
        'week_label': current_week_label(now_local),
        'week_start': week_start_date.isoformat(),
        'week_end': today.isoformat(),
        'new_posts': new_posts,
        'draft_backlog': int(draft_backlog or 0),
        'new_captures': int(new_captures or 0),
    }


def _stats_summary(stats):
    notes = [p for p in stats['new_posts'] if p.get('kind_label') == '日常随记']
    articles = [p for p in stats['new_posts'] if p.get('kind_label') == '文章']
    docs = [p for p in stats['new_posts'] if p.get('kind_label') == '知识库']
    return {
        'new_posts': len(stats['new_posts']),
        'new_articles': len(articles),
        'new_notes': len(notes),
        'new_knowledge': len(docs),
        'draft_backlog': stats['draft_backlog'],
        'new_captures': stats['new_captures'],
    }


def _status_text(p):
    if p.get('status') == 'draft':
        return '草稿'
    if p.get('status') == 'scheduled':
        return '定时'
    if p.get('kind_label') == '日常随记':
        return '已记下'
    return '已收录' if p.get('kind_label') == '知识库' else '已发布'


def build_stats_review_markdown(stats):
    """纯统计数据回顾（AI 未配置或调用失败时的降级内容）"""
    summary = _stats_summary(stats)
    lines = [
        f"> 统计区间：{stats['week_start']} ~ {stats['week_end']}（未启用 AI，自动统计生成）",
        '',
        '## 本周概览',
        '',
        f"- 新增内容 {summary['new_posts']} 条：文章 {summary['new_articles']} 篇、日常随记 {summary['new_notes']} 条、知识库 {summary['new_knowledge']} 篇",
        f"- 其中来自浏览器扩展采集的外部资料 {summary['new_captures']} 条",
        f"- 当前未写完的草稿共 {summary['draft_backlog']} 条",
        '',
        '## 内容亮点回顾',
        '',
    ]
    if stats['new_posts']:
        for p in stats['new_posts'][:20]:
            lines.append(
                f"- 《{p['title']}》（{p['kind_label']} · {_status_text(p)}，{_local_date(p['created_at'])}）"
            )
    else:
        lines.append('本周没有新增内容。')
    lines.append('')

    lines += ['## 草稿提醒', '']
    if summary['draft_backlog']:
        lines.append(f"- 还有 {summary['draft_backlog']} 条草稿未完成，挑最想写的一条收尾发布吧。")
    else:
        lines.append('- 没有积压草稿，清爽开新的一周。')
    lines.append('')

    lines += ['## 下周建议', '']
    if summary['new_notes']:
        lines.append('- 本周的日常随记里如果有反复出现的主题，可以挑一条「转为文章」写成完整作品。')
    if summary['new_captures']:
        lines.append('- 本周采集了不少外部资料，去知识库「资料卡片（外部收藏素材）」目录里翻翻，把有价值的整理成自己的文档。')
    if not summary['new_notes'] and not summary['new_captures']:
        lines.append('- 保持自己的节奏，随手记录或写一篇长文都可以。')
    lines.append('')
    return '\n'.join(lines)


def build_ai_prompt(stats):
    """组装给 LLM 的每周回顾 prompt"""
    summary = _stats_summary(stats)
    if stats['new_posts']:
        posts_text = '\n'.join(
            f"- 《{p['title']}》（{p['kind_label']} · {_status_text(p)}，{_local_date(p['created_at'])}）"
            for p in stats['new_posts'][:30])
    else:
        posts_text = '（无）'

    return f"""请根据以下数据，为作者写一份中文每周回顾（{stats['week_label']}，{stats['week_start']} ~ {stats['week_end']}）。

【本周数据】
- 新增文章 {summary['new_articles']} 篇、日常随记 {summary['new_notes']} 条、知识库文档 {summary['new_knowledge']} 篇
- 其中扩展采集的外部资料 {summary['new_captures']} 条
- 当前未写完的草稿积压 {summary['draft_backlog']} 条
{posts_text}

【输出要求】
1. Markdown 格式，包含且仅包含这四个二级小节：## 本周概览、## 内容亮点回顾、## 草稿提醒、## 下周建议
2. 「本周概览」用几句话自然概括本周的写作与记录状态，不要罗列干巴巴的数字
3. 「内容亮点回顾」挑 2-4 条本周新增内容，说出它们之间可能的关联或值得回味的点；引用具体标题
4. 「草稿提醒」针对未写完的草稿给一句诚恳的提醒（没有草稿就给予肯定）
5. 「下周建议」给 1-3 条具体可执行的建议（例如把某条随记转为文章，或整理某类采集资料）
6. 语气像一个了解作者的老朋友，温暖但不空洞；全文 300-600 字
7. 直接输出 Markdown 正文，不要用代码围栏包裹，不要输出一级标题，不要任何解释性文字
"""


def _create_user_provider(user_id):
    """按用户 AI 配置创建 chat provider；未启用/未配置密钥时返回 None"""
    ai_config = get_user_ai_config(user_id)
    if not ai_config or not ai_config.get('ai_tag_generation_enabled'):
        return None
    if not ai_config.get('ai_api_key'):
        return None
    from backend.ai_services import TagGenerator
    return TagGenerator.create_provider(
        ai_config.get('ai_provider', 'dashscope'),
        ai_config['ai_api_key'],
        ai_config.get('ai_model'),
        base_url=ai_config.get('ai_base_url'),
    )


# =============================================================================
# 知识库文档落库
# =============================================================================

def _get_or_create_review_category():
    """获取（不存在则创建）space='knowledge' 的「每周回顾」分类，返回分类 ID"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id FROM categories WHERE name = ? AND space = 'knowledge'",
            (REVIEW_CATEGORY_NAME,))
        row = cursor.fetchone()
    if row:
        return row['id']

    category_id = create_kb_category(
        REVIEW_CATEGORY_NAME, parent_id=None, space='knowledge',
        icon='🗓️', description='自动生成的每周回顾')
    if category_id is None:
        # categories.name 全局唯一：名称被其他空间占用时复用同名分类
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT id FROM categories WHERE name = ?', (REVIEW_CATEGORY_NAME,))
            row = cursor.fetchone()
        category_id = row['id'] if row else None
        logger.warning('「每周回顾」分类名被其他空间占用，复用分类 id=%s', category_id)
    return category_id


def _find_review_doc(user_id, title):
    """按作者 + 标题查找每周回顾文档（同周幂等判断）"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT posts.id, posts.title FROM posts
            JOIN categories ON posts.category_id = categories.id
            WHERE posts.post_type = 'knowledge' AND posts.author_id = ?
              AND posts.title = ?
              AND categories.name = ? AND categories.space = 'knowledge'
            ORDER BY posts.id DESC LIMIT 1
        ''', (user_id, title, REVIEW_CATEGORY_NAME))
        row = cursor.fetchone()
        return dict(row) if row else None


def find_current_week_review(user_id, now_local=None):
    """查找当前用户本周的回顾文档，不存在返回 None"""
    return _find_review_doc(user_id, weekly_review_title(now_local))


def get_weekly_reviews(user_id, limit=20):
    """当前用户的历史每周回顾文档列表（新到旧）"""
    with get_db_context() as conn:
        cursor = conn.cursor()
        cursor.execute('''
            SELECT posts.id, posts.title, posts.created_at
            FROM posts
            JOIN categories ON posts.category_id = categories.id
            WHERE posts.post_type = 'knowledge' AND posts.author_id = ?
              AND categories.name = ? AND categories.space = 'knowledge'
            ORDER BY posts.created_at DESC, posts.id DESC
            LIMIT ?
        ''', (user_id, REVIEW_CATEGORY_NAME, limit))
        reviews = [dict(r) for r in cursor.fetchall()]

        for row in reviews:
            row['url'] = f"/knowledge/doc/{row['id']}"
            try:
                dt = datetime.strptime(str(row['created_at'])[:19], '%Y-%m-%d %H:%M:%S')
                row['created_local'] = (dt + LOCAL_OFFSET).strftime('%Y-%m-%d %H:%M')
            except (ValueError, TypeError):
                row['created_local'] = str(row.get('created_at') or '')[:16]
        return reviews


def generate_weekly_review(user_id, llm_provider=None, force=False, now_local=None):
    """
    生成指定用户的本周回顾并落库为知识库文档（同周幂等）

    Args:
        user_id: 目标用户
        llm_provider: 可选，直接指定 LLM provider（需有 generate_text 方法）；
                      None 时按用户 AI 配置自动创建，未配置则降级为纯统计版
        force: 本周文档已存在时是否重新生成（更新内容）
        now_local: 可选，覆盖「当前本地时间」（测试用）

    Returns:
        dict: success/doc_id/title/url，及 exists/created/updated/ai_used/summary
    """
    now_local = now_local or local_now()
    title = weekly_review_title(now_local)
    stats = collect_weekly_stats(user_id, now_local=now_local)

    category_id = _get_or_create_review_category()
    if not category_id:
        return {'success': False, 'error': '无法创建「每周回顾」分类'}

    existing = _find_review_doc(user_id, title)
    if existing and not force:
        return {
            'success': True, 'exists': True,
            'doc_id': existing['id'], 'title': title,
            'url': f"/knowledge/doc/{existing['id']}",
        }

    content = None
    ai_used = False
    provider = llm_provider if llm_provider is not None else _create_user_provider(user_id)
    if provider is not None:
        try:
            result = provider.generate_text(
                build_ai_prompt(stats),
                system_prompt='你是一位熟悉作者写作习惯的中文编辑，擅长把一周的碎片记录整理成有温度的回顾。',
                temperature=0.7,
                max_tokens=2000,
            )
            content = (result.get('text') or '') if isinstance(result, dict) else str(result or '')
            content = content.strip()
            # 去掉模型可能残留的代码围栏
            if content.startswith('```'):
                content = re.sub(r'^```[a-zA-Z]*\s*', '', content)
                content = re.sub(r'\s*```$', '', content)
            ai_used = bool(content)
        except Exception as e:
            logger.warning('每周回顾 AI 生成失败，降级为统计版: %s', e)
            content = None

    if not content:
        content = build_stats_review_markdown(stats)

    if existing:
        update_knowledge_doc(existing['id'], title, content, category_id, True,
                             tag_names=[REVIEW_TAG])
        doc_id, created, updated = existing['id'], False, True
    else:
        doc_id = create_knowledge_doc(
            title, content, category_id,
            tag_names=[REVIEW_TAG], is_published=True, author_id=user_id)
        created, updated = True, False

    logger.info('每周回顾已%s: user=%s title=%s doc_id=%s ai=%s',
                '更新' if updated else '生成', user_id, title, doc_id, ai_used)

    return {
        'success': True,
        'doc_id': doc_id,
        'title': title,
        'url': f'/knowledge/doc/{doc_id}',
        'created': created,
        'updated': updated,
        'ai_used': ai_used,
        'summary': _stats_summary(stats),
    }


# =============================================================================
# 每周回顾任务状态与队列执行入口（从 routes/review.py 迁出）
# =============================================================================

_weekly_tasks = {}
_weekly_tasks_lock = threading.Lock()

def set_weekly_task(user_id, **fields):
    with _weekly_tasks_lock:
        state = _weekly_tasks.setdefault(user_id, {'status': 'idle'})
        state.update(fields)


def get_weekly_task(user_id):
    with _weekly_tasks_lock:
        return dict(_weekly_tasks.get(user_id, {'status': 'idle'}))


def run_weekly_review(app, user_id):
    """后台线程：生成每周回顾并回写任务状态"""
    with app.app_context():
        try:
            result = generate_weekly_review(user_id)
            if result.get('success'):
                set_weekly_task(user_id, status='done',
                                 doc_id=result.get('doc_id'),
                                 url=result.get('url'),
                                 ai_used=result.get('ai_used', False))
            else:
                set_weekly_task(user_id, status='error',
                                 error=result.get('error', '生成失败'))
        except Exception as e:
            logger.error('每周回顾生成失败: %s', e)
            log_error(e, context='每周回顾生成失败', user_id=user_id)
            set_weekly_task(user_id, status='error', error='生成失败，请稍后重试')

