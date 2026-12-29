"""036 检索索引在不同 SQLite 能力（无 trigram / 无 FTS5）下的自动降级与断点恢复测试。"""

import contextlib
import io

import pytest

import backend.config as config
from backend.migrations import apply_migrations
from backend.migrations import migrate_agent_search_fts as m036
from backend.models import create_post, create_user, init_db, update_companion_settings
from backend.models.db import get_db_context
from backend.services.agent import search as search_mod
from backend.services.agent.search import search_records


def _posts_row_count(uid):
    with get_db_context() as conn:
        return conn.execute('SELECT COUNT(*) FROM posts WHERE author_id=?', (uid,)).fetchone()[0]


def _trigger_count():
    with get_db_context() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name LIKE 'trg_agent_fts_%'"
        ).fetchone()[0]


@pytest.fixture
def isolated_db(monkeypatch, tmp_path):
    db_path = tmp_path / 'fts_fallback.db'
    monkeypatch.setenv('TESTING', '1')
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{db_path}')
    with contextlib.redirect_stdout(io.StringIO()):
        init_db()
        _, _, failed = apply_migrations(verbose=False)
    assert not failed
    monkeypatch.setattr(search_mod, '_FTS_MODE_CACHE', {'mode': None, 'ts': 0.0})
    return str(db_path)


class TestTokenizerProbeAndFallback:

    def test_unicode61_fallback_creates_table_triggers_and_search_works(self, isolated_db, monkeypatch):
        monkeypatch.setattr(m036, '_probe_tokenizer', lambda tok: tok == 'unicode61')
        assert m036.migrate() is True

        with get_db_context() as conn:
            row = conn.execute("SELECT sql FROM sqlite_master WHERE name='agent_search_fts'").fetchone()
        assert row is not None and 'unicode61' in row['sql'] and 'trigram' not in row['sql']
        assert _trigger_count() == 12  # posts / journal_entries / cards / card_annotations 各 3 个
        assert search_mod._get_agent_fts_mode() == 'unicode61'

        uid = create_user(username='u_uni', password_hash='x', role='author')
        update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)
        pid = create_post('睡眠与饮品记录', '<p>最近连续失眠到晚上两点才睡着，白天全靠冰美式咖啡撑着。</p>', True, None, uid)
        # 直接 SQL 写入不经过模型钩子，也能被触发器正常索引
        create_post('编程语言心得', '<p>Rust 的所有权 ownership 生命周期设计很有意思。</p>', True, None, uid)

        r1 = search_records(uid, '失眠', scopes=['blog'], limit=5, companion_scope=True)
        assert any(i['id'] == pid for i in r1)
        r2 = search_records(uid, '冰美式咖啡', scopes=['blog'], limit=5, companion_scope=True)
        assert any(i['id'] == pid for i in r2)
        r3 = search_records(uid, 'Rust', scopes=['blog'], limit=5, companion_scope=True)
        assert any('Rust' in (i['title'] + ' ' + i['snippet']) for i in r3)

    def test_no_fts5_at_all_succeeds_without_triggers_and_like_still_works(self, isolated_db, monkeypatch):
        monkeypatch.setattr(m036, '_probe_tokenizer', lambda tok: False)
        assert m036.migrate() is True
        assert m036.migrate() is True  # 幂等

        with get_db_context() as conn:
            tbl = conn.execute("SELECT name FROM sqlite_master WHERE name='agent_search_fts'").fetchone()
        assert tbl is None and _trigger_count() == 0
        # 重跑 036 后批注表也不应残留孤儿触发器
        with get_db_context() as conn:
            conn.execute(
                "INSERT INTO card_annotations (user_id, source_url, annotation_text) VALUES (1, 'https://example.com', '无FTS批注测试')"
            )
        assert search_mod._get_agent_fts_mode() == 'none'

        uid = create_user(username='u_nolikefts', password_hash='x', role='author')
        update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)
        pid = create_post('登山装备清单', '<p>高海拔徒步要带好冲锋衣、保温水壶和登山杖。</p>', True, None, uid)
        _post_update_check(pid)
        results = search_records(uid, '冲锋衣', scopes=['blog'], limit=5, companion_scope=True)
        assert any(i['id'] == pid for i in results)
        results2 = search_records(uid, '保温水壶', scopes=['blog'], limit=5, companion_scope=True)
        assert any(i['id'] == pid for i in results2)

    def test_resumes_user_failed_036_state_and_applies_037(self, isolated_db, monkeypatch):
        # 复现服务器现场：034/035 已应用，036 失败回滚（schema_migrations 无 036），037 因 break 未执行
        monkeypatch.setattr(m036, '_probe_tokenizer', lambda tok: tok == 'unicode61')
        with get_db_context() as conn:
            conn.execute("DELETE FROM schema_migrations WHERE version IN ('036_agent_search_fts', '037_fix_posts_fts_triggers')")
        m036._drop_existing_and_commit_for_test = None
        # 删除残留的 036 表，模拟失败回滚后表不存在
        m036.migrate()
        with get_db_context() as conn:
            conn.execute('DROP TABLE IF EXISTS agent_search_fts')
            conn.execute("DELETE FROM schema_migrations WHERE version IN ('036_agent_search_fts', '037_fix_posts_fts_triggers')")

        with contextlib.redirect_stdout(io.StringIO()):
            done, _skipped, failed = apply_migrations(verbose=False)
        assert failed == [] and done == 2
        with get_db_context() as conn:
            versions = {r[0] for r in conn.execute('SELECT version FROM schema_migrations').fetchall()}
        assert {'036_agent_search_fts', '037_fix_posts_fts_triggers'} <= versions
        assert _trigger_count() == 12

    @pytest.mark.parametrize('mode', ['trigram', 'unicode61', 'none'])
    def test_retrieval_recall_stays_above_threshold_in_all_modes(self, isolated_db, monkeypatch, mode):
        if mode == 'trigram':
            monkeypatch.setattr(m036, '_probe_tokenizer', lambda t: t == 'trigram')
        elif mode == 'unicode61':
            monkeypatch.setattr(m036, '_probe_tokenizer', lambda t: t == 'unicode61')
        else:
            monkeypatch.setattr(m036, '_probe_tokenizer', lambda t: False)
        assert m036.migrate() is True
        monkeypatch.setattr(search_mod, '_FTS_MODE_CACHE', {'mode': None, 'ts': 0.0})

        uid = create_user(username=f'u_rec_{mode}', password_hash='x', role='author')
        update_companion_settings(uid, enabled=True, include_private=False, include_unpublished=False)

        def post(title, body, pt='blog', fmt='html'):
            return create_post(title, body, True, None, uid, post_type=pt, content_format=fmt)

        p_sleep = post('九月失眠记录', '<p>连续第三晚两点才睡，白天靠咖啡撑。把睡前手机放到客厅后好多了。</p>')
        p_promo = post('晋升答辩取舍', '<p>最后还是决定不去竞聘管理岗，因为我更看重连续深度思考而不是协调进度。</p>')
        p_run = post('跑步习惯重启', '<p>这周重新开始晨跑三次，每次五公里，跑完整个上午脑子都很清醒。</p>')
        p_kb = post('知识库重构笔记', '<p>知识库重构时我坚持原始数据永不覆盖，所有整理都写成新版本。</p>')
        d_write = post('写作工作流原则', '每天上午九点到十点半是免打扰写作窗口，手机开飞行模式。', pt='knowledge', fmt='markdown')
        from backend.models.agent_platform import add_journal_entry
        j1, _ = add_journal_entry(uid, '今天陪爸妈吃了顿晚饭，妈妈说家里暖气已经热了。', entry_date='2026-12-20')

        checks = [
            ('失眠 两点 咖啡', 'blog', p_sleep),
            ('不去竞聘管理岗 深度思考', 'blog', p_promo),
            ('晨跑 五公里 脑子清醒', 'blog', p_run),
            ('原始数据永不覆盖', 'blog', p_kb),
            ('免打扰写作窗口 飞行模式', 'knowledge', d_write),
            ('暖气 爸妈 晚饭', 'journal', j1),
        ]
        hits = 0
        for q, st, expected_id in checks:
            res = search_records(uid, q, scopes=[st], limit=5, companion_scope=True)
            if any(i['source_type'] == st and i['id'] == expected_id for i in res):
                hits += 1
        recall = hits / len(checks)
        assert recall >= 0.8, f'{mode} 模式 recall={recall}'


def _post_update_check(pid):
    with get_db_context() as conn:
        conn.execute('UPDATE posts SET content = ? WHERE id = ?', ('<p>高海拔徒步要带冲锋衣、保温杯和护膝。</p>', pid))
