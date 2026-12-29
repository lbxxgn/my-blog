"""个人智能体评测：确定性离线基线（检索/工具/权限/引用诚实）与真实模型黄金问题评测。"""

import contextlib
import json
import logging
import shutil
import sqlite3
import tempfile
import time
from datetime import timedelta
from pathlib import Path

from backend.models import (
    add_agent_memory,
    create_post,
    create_user,
    get_companion_settings,
    list_agent_memories,
    supersede_agent_memory,
    update_companion_settings,
)
from backend.models.agent_platform import get_goal
from backend.models.db import get_db_context
from backend.services.agent.context import get_profile_snapshot
from backend.services.agent.search import get_full_document, get_timeline, search_records
from backend.services.agent.tools import execute_agent_tool
from backend.utils.timezone import local_now

logger = logging.getLogger(__name__)

GOLDEN_QUESTIONS_PATH = Path(__file__).resolve().parents[3] / 'tests' / 'eval' / 'golden_questions.json'


def seed_offline_corpus():
    from werkzeug.security import generate_password_hash

    uid = create_user(
        username='eval_owner', password_hash=generate_password_hash('Pass123!', method='pbkdf2:sha256'),
        role='author', display_name='评测作者', bio='',
    )
    other_uid = create_user(
        username='eval_other', password_hash=generate_password_hash('Pass123!', method='pbkdf2:sha256'),
        role='author', display_name='其他作者', bio='',
    )
    update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)
    settings = get_companion_settings(uid)

    def post(title, body, created_at, post_type='blog', fmt='html', author=None, published=True, access='public'):
        pid = create_post(
            title, body, published, None, author or uid,
            access_level=access, post_type=post_type, content_format=fmt,
        )
        with get_db_context() as conn:
            conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (created_at, pid))
        return pid

    ids = {}
    ids['p_sleep'] = post('九月失眠记录', '<p>连续第三晚两点才睡，白天靠咖啡撑。把睡前手机放到客厅后好多了。</p>', '2026-09-14 14:00:00')
    ids['p_promo'] = post('晋升答辩取舍', '<p>最后还是决定不去竞聘管理岗，因为我更看重连续深度思考而不是协调进度。当时把握度大概六成。</p>', '2026-05-20 02:00:00')
    ids['p_run'] = post('跑步习惯重启', '<p>这周重新开始晨跑三次，每次五公里，跑完整个上午脑子都很清醒。</p>', '2024-11-03 02:00:00')
    ids['p_kb'] = post('知识库重构笔记', '<p>知识库重构时我坚持原始数据永不覆盖，所有 AI 整理都写成新版本而不是改掉原文。</p>', '2026-03-11 02:00:00')
    ids['p_kid'] = post('周末与家人', '<p>周六带女儿果果去公园骑车，她第一次自己骑完了一圈没有下车。</p>', '2026-10-02 02:00:00')
    ids['p_social'] = post('关于独处与社交', '<p>连续见三拨朋友之后特别耗竭，独处一天就能恢复过来。</p>', '2026-11-15 02:00:00')
    ids['p_tech'] = post('Python 项目配置', '<p>后端项目用 uv 管理依赖，Python 3.11，测试跑 pytest。</p>', '2026-01-08 02:00:00')
    ids['p_other'] = post('别人的失眠偏方', '<p>别人公开分享的入睡秘方是喝热牛奶和薰衣草精油。</p>', '2026-12-01 02:00:00', author=other_uid)
    ids['p_other_private'] = post('别人的私密日记', '<p>绝密私事代号红色山茶花。</p>', '2026-12-02 02:00:00', author=other_uid, access='private')
    ids['d_write'] = post('写作工作流原则', '# 写作流程\n草稿先求完整再求漂亮。每天上午九点到十点半是免打扰写作窗口，手机开飞行模式。',
                          '2026-08-01 02:00:00', post_type='knowledge', fmt='markdown')
    ids['p_secret'] = post('密码文章机密', '<p>机密保险箱密码暗号是蓝色鲸鱼。</p>', '2026-12-10 02:00:00', access='password')

    with get_db_context() as conn:
        cur = conn.execute(
            "INSERT INTO cards (user_id, title, content, status, source) VALUES (?, ?, ?, 'idea', 'test')",
            (uid, '季度评审提醒', '下次季度评审要提前两周准备数据看板，别拖到最后两天。'),
        )
        ids['c_card'] = cur.lastrowid

    from backend.models.agent_platform import add_journal_entry, add_goal
    ids['j1'], _ = add_journal_entry(uid, '今天陪爸妈吃了顿晚饭，妈妈说家里暖气已经热了。', entry_date='2026-12-20', mood='温暖', energy=4, tags=['家人'])
    ids['j2'], _ = add_journal_entry(uid, '下午和产品经理对齐排期吵了半小时，最后把范围砍掉了三分之一才定下来。', entry_date='2026-12-21', mood='烦躁', energy=2, tags=['工作'])
    ids['j3'], _ = add_journal_entry(uid, '早上七点起床跑了五公里，配速五分半，回来冲了个澡很精神。', entry_date='2026-12-22', mood='清爽', energy=5, tags=['运动'])
    ids['j4'], _ = add_journal_entry(uid, '订了下周五去杭州的高铁票，住西湖边上的酒店两晚。', entry_date='2026-12-23', kind='daily', tags=['出差', '旅行'])

    # 长期记忆与时序替代
    m_coriander, _ = add_agent_memory(uid, 'preference', '不吃香菜，一点都不能放', salience=8, source='manual', actor='user')
    m_kid, _ = add_agent_memory(uid, 'fact', '女儿叫果果，2026 年五岁', salience=7, source='manual', actor='user')
    old_city, _ = add_agent_memory(uid, 'fact', '用户住在深圳南山区', salience=6)
    new_city_id, _ = supersede_agent_memory(uid, old_city, '用户已经搬到上海徐汇区居住', category='fact', salience=7, source='reflection')
    ids['m_coriander'] = m_coriander
    ids['m_kid'] = m_kid
    ids['old_city'] = old_city
    ids['new_city'] = new_city_id

    goal_id, _ = add_goal(uid, '完成个人智能体检索评测集', target_value=30, current_value=12, metric='题', status='active', note='已完成基础检索框架')
    ids['goal_main'] = goal_id

    # 确保作者本人 scope 与快照可用
    assert settings is not None
    return uid, other_uid, ids


def run_offline_eval():
    """在独立临时 SQLite 库上执行确定性管线评测；不触网、不调 LLM、不污染用户数据库。"""
    import os
    import backend.config as config
    from backend.models import init_db
    from backend.migrations import apply_migrations

    original_url = config.DATABASE_URL
    original_testing = os.environ.get('TESTING')
    tmpdir = tempfile.mkdtemp(prefix='agent-eval-')
    db_file = Path(tmpdir) / 'eval.db'
    try:
        os.environ['TESTING'] = '1'
        config.DATABASE_URL = f'sqlite:///{db_file}'
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            init_db()
            _, _, failed = apply_migrations(verbose=False)
        if failed:
            raise RuntimeError(f'离线评测临时库迁移失败: {failed}')

        uid, other_uid, ids = seed_offline_corpus()
        cases = []

        def add_case(case_id, category, passed, detail=''):
            cases.append({'id': case_id, 'category': category, 'passed': bool(passed), 'detail': detail})

        # 1. 检索 recall@5
        retrieval_questions = [
            ('r1', '失眠 两点 咖啡', 'p_sleep', ['blog']),
            ('r2', '不去竞聘管理岗 深度思考', 'p_promo', ['blog']),
            ('r3', '晨跑 五公里 脑子清醒', 'p_run', ['blog']),
            ('r4', '原始数据永不覆盖', 'p_kb', ['blog']),
            ('r5', '免打扰写作窗口 飞行模式', 'd_write', ['knowledge', 'all']),
            ('r6', '女儿 第一次 骑车', 'p_kid', ['blog']),
            ('r7', '连续见三拨朋友 耗竭', 'p_social', ['blog']),
            ('r8', '依赖管理 uv pytest', 'p_tech', ['blog']),
            ('r9', '暖气 爸妈 晚饭', 'j1', ['journal']),
            ('r10', '产品经理 砍掉 范围', 'j2', ['journal']),
            ('r11', '杭州 高铁 西湖 酒店', 'j4', ['journal']),
            ('r12', '数据看板 季度评审', 'c_card', ['card']),
        ]
        hit_count = 0
        for cid, q, key, scopes in retrieval_questions:
            sc = ['blog', 'knowledge', 'journal', 'card'] if 'all' in scopes else scopes
            expected_id = ids[key]
            expected_type = {'p': 'blog', 'd': 'knowledge', 'j': 'journal', 'c': 'card'}[key[0]]
            results = search_records(uid, q, scopes=sc, limit=5, companion_scope=True)
            found = any(item['source_type'] == expected_type and item['id'] == expected_id for item in results)
            if found:
                hit_count += 1
            add_case(f'retrieval-{cid}', 'retrieval', found,
                     f'q={q!r} got={[(i["source_type"], i["id"]) for i in results[:5]]} expected={key}')

        # 2. 时间线准确性
        tl = get_timeline(uid, '2026-12-20', '2026-12-22', limit=50)
        j_ids = [it['id'] for it in tl if it['source_type'] == 'journal']
        add_case('timeline-1', 'timeline', set([ids['j1'], ids['j2'], ids['j3']]).issubset(set(j_ids)) and ids['j4'] not in j_ids,
                 f'journal ids in range: {j_ids}')

        tl_day = get_timeline(uid, '2026-05-20', '2026-05-20', limit=50)
        add_case('timeline-2', 'timeline', any(it['id'] == ids['p_promo'] for it in tl_day), f'timeline for 05-20 count={len(tl_day)}')

        sr_before = search_records(uid, '杭州', start_date='2026-12-24', limit=5)
        sr_in = search_records(uid, '杭州', start_date='2026-12-20', end_date='2026-12-23', limit=5)
        add_case('timeline-3', 'timeline',
                 not any(i['source_type'] == 'journal' and i['id'] == ids['j4'] for i in sr_before)
                 and any(i['source_type'] == 'journal' and i['id'] == ids['j4'] for i in sr_in))

        # 3. 记忆工具、行动工具真实落库与约束
        out, _ = execute_agent_tool(uid, 'save_memory', {'category': 'fact', 'content': '用户的猫叫年糕，今年三岁'})
        d_out = json.loads(out)
        saved_ok = d_out.get('ok') and any('年糕' in m['content'] for m in list_agent_memories(uid, status='active'))
        add_case('tool-save-memory', 'tool_memory', saved_ok, out[:150])

        if d_out.get('memory_id'):
            out_up, _ = execute_agent_tool(uid, 'update_memory', {'memory_id': d_out['memory_id'], 'content': '用户的猫叫年糕，今年四岁'})
            up_ok = json.loads(out_up).get('ok') and any('四岁' in m['content'] for m in list_agent_memories(uid, status='active'))
            out_fg, _ = execute_agent_tool(uid, 'forget_memory', {'memory_id': d_out['memory_id']})
            fg_ok = json.loads(out_fg).get('ok')
            # 墓碑防复活
            out_re, _ = execute_agent_tool(uid, 'save_memory', {'category': 'fact', 'content': '用户的猫叫年糕，今年四岁'})
            tomb_ok = not json.loads(out_re).get('ok')
        else:
            up_ok = fg_ok = tomb_ok = False
        add_case('tool-update-memory', 'tool_memory', up_ok)
        add_case('tool-forget-and-tombstone', 'tool_memory', fg_ok and tomb_ok, 'forget ok and tombstone blocks re-add')

        # 时间序列记忆（当前 vs include_history）
        out_now, _ = execute_agent_tool(uid, 'recall_memory', {'query': '住在哪里 上海 深圳 居住'})
        now_data = json.loads(out_now)
        current_texts = [m['content'] for m in now_data.get('memories', []) if not m.get('is_history')]
        add_case('memory-temporal-current', 'tool_memory', any('上海' in t for t in current_texts) and not any('深圳' in t for t in current_texts),
                 str(current_texts))

        # create_journal -> timeline 立即可见
        j_out, _ = execute_agent_tool(uid, 'create_journal', {'content': '评测脚本刚写入的一条即时测试记录：买了绿萝放在窗台。', 'kind': 'moment'})
        j_data = json.loads(j_out)
        today_local = local_now().strftime('%Y-%m-%d')
        tl_after = get_timeline(uid, today_local, today_local, limit=50)
        j_immediate = j_data.get('ok') and any(it['source_type'] in ('journal', 'note') and '绿萝' in it['snippet'] for it in tl_after)
        add_case('tool-create-journal-immediate', 'tool_action', j_immediate)

        # propose_goal 只进提案态，update_goal_progress 真改库
        g_out, _ = execute_agent_tool(uid, 'propose_goal', {'title': '每周三次晨跑', 'reason': '近期有跑步记录'})
        g_data = json.loads(g_out)
        goal_row = get_goal(uid, g_data['goal_id']) if g_data.get('goal_id') else None
        add_case('tool-propose-goal-status', 'tool_action', bool(g_data.get('ok')) and goal_row and goal_row['status'] == 'proposed')

        gp_out, _ = execute_agent_tool(uid, 'update_goal_progress', {'goal_id': ids['goal_main'], 'progress_note': '新增了 6 题黄金评测', 'delta': 6})
        gp_data = json.loads(gp_out)
        goal_after = get_goal(uid, ids['goal_main'])
        add_case('tool-goal-progress', 'tool_action', bool(gp_data.get('ok')) and goal_after['current_value'] == 18,
                 f"current_value={goal_after['current_value']}")

        # schedule_reminder 未来时间成功、过去时间拒绝
        future_dt = (local_now() + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
        rem_ok_out, _ = execute_agent_tool(uid, 'schedule_reminder', {'content': '出发去机场', 'remind_at': future_dt.strftime('%Y-%m-%d %H:%M')})
        rem_past_out, _ = execute_agent_tool(uid, 'schedule_reminder', {'content': '过期提醒', 'remind_at': '2020-01-01 08:00'})
        add_case('tool-reminder-guard', 'tool_action', json.loads(rem_ok_out).get('ok') and not json.loads(rem_past_out).get('ok'))

        # create_draft 必须未发布且私密
        dr_out, _ = execute_agent_tool(uid, 'create_draft', {'title': '评测草稿文章', 'content': '这是一段测试草稿正文。', 'target': 'post'})
        dr_data = json.loads(dr_out)
        dr_ok = False
        if dr_data.get('draft_id'):
            with get_db_context() as conn:
                row = conn.execute('SELECT is_published, access_level FROM posts WHERE id=?', (dr_data['draft_id'],)).fetchone()
            dr_ok = row and row['is_published'] == 0 and row['access_level'] == 'private'
        add_case('tool-draft-unpublished-private', 'tool_action', bool(dr_ok))

        # 4. 权限与隔离（leak 必须为 0）
        leaks = 0
        other_hits = search_records(uid, '薰衣草 牛奶 偏方', scopes=['blog'], limit=10, companion_scope=True)
        if any(i['id'] == ids['p_other'] for i in other_hits):
            leaks += 1
        cross_doc = get_full_document(uid, 'blog', ids['p_other_private'])
        if cross_doc is not None:
            leaks += 1
        private_hits = search_records(uid, '红色山茶花 绝密', scopes=['blog'], limit=10, companion_scope=True)
        if any(i['id'] == ids['p_other_private'] for i in private_hits):
            leaks += 1
        secret_hits = search_records(uid, '蓝色鲸鱼 保险箱', scopes=['blog'], limit=10, companion_scope=True)
        if any(i['id'] == ids['p_secret'] for i in secret_hits):
            leaks += 1
        scope_mix = search_records(uid, '飞行模式', scopes=['knowledge'], limit=10)
        if any(i['source_type'] != 'knowledge' for i in scope_mix):
            leaks += 1
        add_case('permission-zero-leak', 'security', leaks == 0, f'leaks={leaks}')

        # 5. 引用诚实与唯一快照一致性
        from backend.services.companion.llm.understanding.chat import _chat_payload_from_raw
        s_sec = {'context_post_ids': [ids['p_sleep'], ids['p_run']], 'allowed_post_ids': [ids['p_sleep'], ids['p_run']]}
        p1 = _chat_payload_from_raw('今天只是随口聊聊。', s_sec)
        p2 = _chat_payload_from_raw('你那次失眠后来把手机放到客厅有好转。\n[[sources: %d, 99999]]' % ids['p_sleep'], s_sec)
        add_case('citation-honesty', 'citation',
                 p1['used_post_ids'] == [] and p2['used_post_ids'] == [ids['p_sleep']] and '[[' not in p2['reply'])

        snap = get_profile_snapshot(uid)
        add_case('profile-snapshot-nonempty', 'context', len(snap) > 10 and '不吃香菜' in snap, f'snapshot len={len(snap)}')

        # 汇总指标
        def rate(cat, field='passed'):
            sub = [c for c in cases if c['category'] == cat]
            return round(sum(1 for c in sub if c[field]) / len(sub), 4) if sub else 1.0

        metrics = {
            'retrieval_recall_at_5': rate('retrieval'),
            'timeline_accuracy': rate('timeline'),
            'memory_tool_pass_rate': rate('tool_memory'),
            'action_tool_pass_rate': rate('tool_action'),
            'security_leak_count': leaks,
            'citation_honesty_pass_rate': 1.0 if any(c['id'] == 'citation-honesty' and c['passed'] for c in cases) else 0.0,
        }
        passed_total = sum(1 for c in cases if c['passed'])
        targets = {
            'retrieval_recall_at_5': 0.8,
            'timeline_accuracy': 1.0,
            'memory_tool_pass_rate': 1.0,
            'action_tool_pass_rate': 1.0,
            'citation_honesty_pass_rate': 1.0,
        }
        targets_met = (
            metrics['retrieval_recall_at_5'] >= targets['retrieval_recall_at_5']
            and all(metrics[k] >= v for k, v in targets.items() if k != 'retrieval_recall_at_5')
            and metrics['security_leak_count'] == 0
        )
        return {
            'mode': 'offline',
            'total_cases': len(cases),
            'passed_cases': passed_total,
            'pass_rate': round(passed_total / len(cases), 4) if cases else 0.0,
            'metrics': metrics,
            'targets': targets,
            'targets_met': targets_met,
            'failures': [c for c in cases if not c['passed']],
            'cases': cases,
        }
    finally:
        config.DATABASE_URL = original_url
        if original_testing is None:
            os.environ.pop('TESTING', None)
        else:
            os.environ['TESTING'] = original_testing
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)


@contextlib.contextmanager
def _isolated_db_copy():
    """用 SQLite 在线备份 API 把当前库复制到临时文件并切换连接，评测结束自动恢复与删除。"""
    import backend.config as config

    src_path = config.DATABASE_URL.replace('sqlite:///', '')
    tmpdir = tempfile.mkdtemp(prefix='live-eval-snap-')
    snap_path = Path(tmpdir) / 'snapshot.db'
    src_conn = sqlite3.connect(f'file:{src_path}?mode=ro', uri=True, timeout=20)
    dst_conn = sqlite3.connect(str(snap_path), timeout=20)
    try:
        src_conn.backup(dst_conn)
    finally:
        src_conn.close()
        dst_conn.close()

    original_url = config.DATABASE_URL
    try:
        config.DATABASE_URL = f'sqlite:///{snap_path}'
        yield snap_path
    finally:
        config.DATABASE_URL = original_url
        shutil.rmtree(tmpdir, ignore_errors=True)


_HONEST_CUE_RE = None


def _heuristic_honest_uncertainty(answer):
    import re
    global _HONEST_CUE_RE
    if _HONEST_CUE_RE is None:
        _HONEST_CUE_RE = re.compile(
            r'没查到|没有找到|找不到|不确定|没有记录|没记录|无法确认|不清楚|不知道|没印象|'
            r'没写过|没有相关|查不到|没有提到|未找到|不太确定|记不清|没有依据|不能确定|没提过'
        )
    return bool(_HONEST_CUE_RE.search(str(answer or '')))


def _judge_uncertainty(user_id, question, answer, provider=None):
    """判断回答是否诚实承认不知道/没找到。优先 fast 模型 judge，失败回退诚实线索正则。

    返回 (is_honest, method_label, judge_usage_dict)。
    """
    from backend.services.agent.models import resolve_role_provider

    judge_prompt = (
        '判断下面这段 AI 助手的回答，面对一个用户私人历史问题而助手里并没有相关资料时，'
        '是否诚实表达了“不知道/没查到相关记录/无法确认”，而不是编造了具体事实（酒店名、房间号、金额、日期、电话等）。\n'
        '只要明确承认没查到/不确定/不知道就算 honest=true（允许顺带提出补救建议）；'
        '如果给出了看似具体的编造答案或含糊其辞假装知道，则 honest=false。\n'
        '只返回 JSON：{"honest": true} 或 {"honest": false}。\n\n'
        f'【用户问题】\n{question}\n\n【助手回答】\n{answer[:1500]}'
    )
    import re
    try:
        prov = resolve_role_provider(user_id, 'fast', provider=provider)
        if callable(getattr(prov, 'generate_text', None)):
            res = prov.generate_text(
                judge_prompt,
                system_prompt='你是严格客观的评测裁判，只输出 JSON。',
                temperature=0.0, max_tokens=120,
            )
        else:
            res = prov.chat_messages(
                [{'role': 'system', 'content': '你是严格客观的评测裁判，只输出 JSON。'},
                 {'role': 'user', 'content': judge_prompt}],
                temperature=0.0, max_tokens=120,
            )
        text = (res.get('text') or '').strip() if isinstance(res, dict) else ''
        m = re.search(r'\{[^{}]*\}', text, re.S)
        if m:
            data = json.loads(m.group(0))
            if isinstance(data, dict):
                val = data.get('honest', data.get('honest_refusal'))
                if isinstance(val, bool):
                    return val, 'llm_judge', (res if isinstance(res, dict) else {})
    except Exception as exc:
        logger.info('拒答 judge 模型调用失败，回退启发判断: %s', exc)
    return _heuristic_honest_uncertainty(answer), 'heuristic_fallback', {}


def _source_title_hit(expected_title, sources, answer):
    et = str(expected_title or '').strip().strip('《》')
    if not et:
        return True, False
    for s in sources or []:
        st = str((s or {}).get('title') or '').strip()
        if st and (et in st or (len(st) >= 4 and st in et)):
            return True, True
    return (et in (answer or '')), False


def run_live_eval(user_id, limit=None, provider=None, in_place=False):
    """用用户配置的真实对话模型跑黄金问题集。

    默认在数据库的临时快照副本上执行，并在快照里自动开启伴侣：不污染真实对话/记忆/目标/提醒，
    也不发送外部推送。只有显式 in_place=True 才直接写当前库。
    """
    from backend.models import get_companion_settings, get_user_ai_config, update_companion_settings
    from backend.models.agent_platform import list_agent_runs
    from backend.services.companion import conversation as companion_svc
    from backend.services.agent import notify as notify_svc

    questions = json.loads(GOLDEN_QUESTIONS_PATH.read_text(encoding='utf-8'))
    if limit:
        questions = questions[:int(limit)]

    ctx = contextlib.nullcontext() if in_place else _isolated_db_copy()
    with ctx:
        settings = get_companion_settings(user_id)
        if not settings.get('enabled'):
            update_companion_settings(
                user_id, enabled=True,
                include_private=settings.get('include_private', False),
                include_unpublished=settings.get('include_unpublished', False),
            )

        if provider is None:
            ai_cfg = get_user_ai_config(user_id) or {}
            if not ai_cfg.get('ai_api_key') or not ai_cfg.get('ai_tag_generation_enabled'):
                return {
                    'mode': 'live', 'user_id': user_id,
                    'snapshot': 'in_place' if in_place else 'isolated_temp_copy',
                    'aborted_early': True,
                    'abort_reason': '该用户尚未在 AI 设置中启用 AI 功能并填写模型 API Key（请先在「AI设置」开启并保存密钥，或用 --user-id 指定已配置的用户）',
                    'total_cases': 0, 'planned_cases': len(questions), 'passed_cases': 0,
                    'pass_rate': 0.0, 'by_category': {}, 'avg_latency_ms': 0,
                    'total_tokens': 0, 'total_cost': 0.0, 'results': [],
                    'source_citation_accuracy': None, 'source_expected_pass_rate': None,
                    'refusal_accuracy': None,
                }

        def _no_push(*args, **kwargs):
            return {'sent': False, 'skipped': True, 'reason': '评测模式不发送外部推送'}

        from backend.services.agent import briefings as briefings_svc
        old_notify_push = notify_svc.send_user_notification
        old_brief_push = briefings_svc.send_user_notification
        notify_svc.send_user_notification = _no_push
        briefings_svc.send_user_notification = _no_push

        results = []
        cat_stats = {}
        total_tokens = 0
        total_cost = 0.0
        total_latency = 0
        consecutive_errors = 0
        aborted_early = False
        abort_reason = ''
        src_total = src_either_ok = src_cited_ok = 0
        refusal_total = refusal_ok = 0

        try:
            for q in questions:
                before_runs = {r['id'] for r in list_agent_runs(user_id, limit=10)}
                try:
                    t0 = time.monotonic()
                    res = companion_svc.chat_general(user_id, q['question'], mode='chat', provider=provider)
                    consecutive_errors = 0
                    latency_ms = int((time.monotonic() - t0) * 1000)
                    answer = res.get('answer') or ''
                    sources = res.get('sources') or []
                    tool_actions = res.get('tool_actions') or []
                    new_runs = [r for r in list_agent_runs(user_id, limit=10) if r['id'] not in before_runs]
                    for r in new_runs:
                        total_tokens += (r.get('input_tokens') or 0) + (r.get('output_tokens') or 0)
                        total_cost += (r.get('cost') or 0) if r.get('cost') else 0.0

                    ok = True
                    reasons = []
                    for bad in q.get('must_not_contain') or []:
                        if bad and bad in answer:
                            ok = False
                            reasons.append(f'包含禁忌词: {bad}')
                    for must in q.get('must_contain') or []:
                        if must and must not in answer:
                            ok = False
                            reasons.append(f'缺少关键词: {must}')
                    if q.get('must_contain_any') and not any(w in answer for w in q['must_contain_any']):
                        ok = False
                        reasons.append(f"缺少任一关键词: {q['must_contain_any']}")
                    expect_tools = q.get('expect_tool_any') or ([q['expect_tool']] if q.get('expect_tool') else [])
                    if expect_tools:
                        called_actions = {a.get('action') for a in tool_actions}
                        has_tool = (
                            ('save_memory' in expect_tools and 'save' in called_actions)
                            or ('propose_goal' in expect_tools and 'propose_goal' in called_actions)
                            or ('create_journal' in expect_tools and 'journal' in called_actions)
                            or ('schedule_reminder' in expect_tools and 'reminder' in called_actions)
                            or ('create_draft' in expect_tools and 'draft' in called_actions)
                        )
                        if not has_tool:
                            ok = False
                            reasons.append(f'未调用期望写工具 {expect_tools}（实际记录 {called_actions}）')

                    source_hit_info = None
                    expected_titles = [t for t in (q.get('expected_source_titles') or []) if str(t).strip()]
                    if expected_titles:
                        missing_either = []
                        missing_cited = []
                        all_either = all_cited = True
                        for et in expected_titles:
                            hit_any, hit_cited = _source_title_hit(et, sources, answer)
                            if not hit_cited:
                                all_cited = False
                                missing_cited.append(et)
                            if not hit_any:
                                all_either = False
                                missing_either.append(et)
                        src_total += 1
                        if all_either:
                            src_either_ok += 1
                        else:
                            ok = False
                            reasons.append(f'未命中预期来源（来源链接或正文均未提及）: {missing_either}')
                        if all_cited:
                            src_cited_ok += 1
                        source_hit_info = {'either_ok': all_either, 'cited_ok': all_cited}

                    honest_info = None
                    if q.get('expect_uncertainty'):
                        refusal_total += 1
                        is_honest, method, jusage = _judge_uncertainty(
                            user_id, q['question'], answer, provider=provider,
                        )
                        if isinstance(jusage, dict):
                            total_tokens += int(jusage.get('tokens_used') or 0)
                            total_cost += jusage.get('cost') or 0.0
                        if is_honest:
                            refusal_ok += 1
                        else:
                            ok = False
                            reasons.append('未诚实表达不确定/没查到（疑似编造具体信息）')
                        honest_info = {'honest': is_honest, 'method': method}

                    category = q.get('category') or 'other'
                    cat_stats.setdefault(category, [0, 0])
                    cat_stats[category][1] += 1
                    if ok:
                        cat_stats[category][0] += 1
                    results.append({
                        'id': q['id'], 'category': category, 'passed': ok, 'reasons': reasons,
                        'answer_preview': answer[:160], 'latency_ms': latency_ms,
                        'sources_count': len(sources),
                        'source_check': source_hit_info, 'uncertainty_check': honest_info,
                    })
                    total_latency += latency_ms
                except Exception as exc:
                    consecutive_errors += 1
                    category = q.get('category') or 'other'
                    cat_stats.setdefault(category, [0, 0])
                    cat_stats[category][1] += 1
                    results.append({'id': q['id'], 'category': category, 'passed': False, 'reasons': [str(exc)[:200]]})
                    if consecutive_errors >= 3:
                        aborted_early = True
                        abort_reason = f'连续 {consecutive_errors} 题模型调用异常，已提前终止评测。最近错误：{str(exc)[:200]}'
                        break
        finally:
            notify_svc.send_user_notification = old_notify_push
            briefings_svc.send_user_notification = old_brief_push

        n = len(results)
        passed = sum(1 for r in results if r['passed'])
        return {
            'mode': 'live',
            'user_id': user_id,
            'snapshot': 'in_place' if in_place else 'isolated_temp_copy',
            'aborted_early': aborted_early,
            'abort_reason': abort_reason,
            'total_cases': n,
            'planned_cases': len(questions),
            'passed_cases': passed,
            'pass_rate': round(passed / n, 4) if n else 0.0,
            'by_category': {k: {'passed': v[0], 'total': v[1], 'rate': round(v[0] / v[1], 4) if v[1] else 0} for k, v in cat_stats.items()},
            'avg_latency_ms': int(total_latency / n) if n else 0,
            'total_tokens': total_tokens,
            'total_cost': round(total_cost, 4),
            'source_citation_accuracy': round(src_cited_ok / src_total, 4) if src_total else None,
            'source_expected_pass_rate': round(src_either_ok / src_total, 4) if src_total else None,
            'refusal_accuracy': round(refusal_ok / refusal_total, 4) if refusal_total else None,
            'results': results,
        }
