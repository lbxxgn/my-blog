"""连接复用（线程内池）与统计缓存、快速正文提取的性能回归测试。

这些行为直接影响全站每页延迟：
- ``get_db_connection`` 线程内复用：语义与一次性连接一致（未提交事务在 close 后丢弃）；
- 嵌套 ``get_db_context`` 拿一次性连接，内层提交不受外层回滚影响；
- ``reset_pooled_connections``（备份恢复替换数据库文件后）使旧连接被丢弃；
- 标签/分类统计缓存的命中与写路径失效；
- 搜索页正文纯文本提取的快速路径与 HTMLParser 兜底语义一致。
"""

import sqlite3

import pytest

from backend.models.db import (
    _PooledConnection,
    get_db_connection,
    get_db_context,
    reset_pooled_connections,
)


@pytest.fixture()
def pool_db(tmp_path):
    """返回一个已建 posts/tags 表的临时数据库路径（模拟最小 schema）。"""
    db_file = tmp_path / 'pool_test.db'
    conn = sqlite3.connect(str(db_file))
    conn.executescript('''
        CREATE TABLE posts (id INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT UNIQUE);
    ''')
    conn.commit()
    conn.close()
    return str(db_file)


class TestThreadLocalConnectionReuse:
    def test_same_thread_reuses_underlying_connection(self, pool_db, monkeypatch):
        monkeypatch.setenv('TESTING', '1')
        c1 = get_db_connection(pool_db)
        c2 = get_db_connection(pool_db)
        assert isinstance(c1, _PooledConnection)
        assert c1._conn is c2._conn
        c1.close()
        c2.close()

    def test_uncommitted_writes_discarded_on_close(self, pool_db, monkeypatch):
        monkeypatch.setenv('TESTING', '1')
        c1 = get_db_connection(pool_db)
        c1.execute("INSERT INTO tags (name) VALUES ('未提交')")
        c1.close()

        c2 = get_db_connection(pool_db)
        names = {r['name'] for r in c2.execute('SELECT name FROM tags').fetchall()}
        c2.close()
        assert '未提交' not in names

    def test_committed_writes_visible_across_reuse(self, pool_db, monkeypatch):
        monkeypatch.setenv('TESTING', '1')
        with get_db_context(pool_db) as conn:
            conn.execute("INSERT INTO tags (name) VALUES ('已提交')")
        c2 = get_db_connection(pool_db)
        names = {r['name'] for r in c2.execute('SELECT name FROM tags').fetchall()}
        c2.close()
        assert '已提交' in names

    def test_nested_context_keeps_inner_commit_on_outer_rollback(self, pool_db, monkeypatch):
        monkeypatch.setenv('TESTING', '1')
        with pytest.raises(RuntimeError):
            with get_db_context(pool_db) as outer:
                outer.execute('SELECT COUNT(*) FROM tags').fetchone()
                with get_db_context(pool_db) as inner:
                    inner.execute("INSERT INTO tags (name) VALUES ('内层') ")
                raise RuntimeError('外层回滚')

        with get_db_context(pool_db) as conn:
            names = {r['name'] for r in conn.execute('SELECT name FROM tags').fetchall()}
        assert '内层' in names

    def test_reset_pooled_connections_discards_old_connections(self, pool_db, monkeypatch, tmp_path):
        monkeypatch.setenv('TESTING', '1')
        c1 = get_db_connection(pool_db)
        c1.execute("INSERT INTO tags (name) VALUES ('epoch前')")
        c1.commit()
        old_conn = c1._conn

        reset_pooled_connections()

        c2 = get_db_connection(pool_db)
        assert c2._conn is not old_conn
        names = {r['name'] for r in c2.execute('SELECT name FROM tags').fetchall()}
        c2.close()
        assert 'epoch前' in names
        # 旧连接被真正关闭
        with pytest.raises(sqlite3.ProgrammingError):
            old_conn.execute('SELECT 1')


class TestListingCache:
    def test_tag_cache_hit_and_invalidation(self, temp_db, monkeypatch):
        monkeypatch.setenv('MODEL_CACHE_IN_TESTS', '1')
        monkeypatch.setenv('MODEL_CACHE_TTL', '60')
        from backend.models import create_tag, get_all_tags
        from backend.models.db import get_db_context
        from backend.utils.model_cache import clear_model_caches

        clear_model_caches()
        try:
            first = get_all_tags()
            assert first == []

            # 绕过模型直接写库：缓存仍在 TTL 内命中，不会读到新数据
            with get_db_context() as conn:
                conn.execute("INSERT INTO tags (name) VALUES ('绕过缓存的标签')")
            second = get_all_tags()
            assert second == first

            # 模型写路径主动失效：新标签立即可见
            create_tag('走模型的标签')
            names = {t['name'] for t in get_all_tags()}
            assert '绕过缓存的标签' in names
            assert '走模型的标签' in names
        finally:
            clear_model_caches()

    def test_category_cache_invalidation_on_update(self, temp_db, monkeypatch, test_user):
        monkeypatch.setenv('MODEL_CACHE_IN_TESTS', '1')
        monkeypatch.setenv('MODEL_CACHE_TTL', '60')
        from backend.models import create_category, get_all_categories, update_category
        from backend.utils.model_cache import clear_model_caches

        clear_model_caches()
        try:
            cat_id = create_category('缓存分类')
            before = get_all_categories()
            assert before[0]['name'] == '缓存分类'

            # 绕过模型的直写不会刷新缓存
            from backend.models.db import get_db_context
            with get_db_context() as conn:
                conn.execute('UPDATE categories SET name = ? WHERE id = ?', ('直改名称', cat_id))
            assert get_all_categories()[0]['name'] == '缓存分类'

            update_category(cat_id, '模型改名')
            assert get_all_categories()[0]['name'] == '模型改名'
        finally:
            clear_model_caches()

    def test_post_write_invalidates_listing_caches(self, temp_db, monkeypatch, test_user):
        monkeypatch.setenv('MODEL_CACHE_IN_TESTS', '1')
        monkeypatch.setenv('MODEL_CACHE_TTL', '60')
        from backend.models import create_post, create_tag, get_all_tags, set_post_tags
        from backend.utils.model_cache import clear_model_caches

        clear_model_caches()
        try:
            tag_id = create_tag('统计标签')
            assert get_all_tags()[0]['post_count'] == 0

            post_id = create_post('缓存统计文章', '<p>正文</p>', True, None, test_user['id'])
            set_post_tags(post_id, ['统计标签'])

            counts = {t['name']: t['post_count'] for t in get_all_tags()}
            assert counts.get('统计标签') == 1
            assert tag_id
        finally:
            clear_model_caches()

    def test_cache_disabled_by_default_in_tests(self, temp_db):
        from backend.models import get_all_tags
        from backend.models.db import get_db_context
        from backend.utils.model_cache import cache_stats

        before = cache_stats()
        assert get_all_tags() == []
        with get_db_context() as conn:
            conn.execute("INSERT INTO tags (name) VALUES ('直写标签')")
        assert {t['name'] for t in get_all_tags()} == {'直写标签'}
        assert cache_stats() == before


class TestFastAuthorText:
    def test_fast_path_matches_html_parser_semantics(self):
        from backend.services.agent.search import _author_plain, _fast_author_text
        from backend.services.companion.understanding.evidence import _AuthorHTMLParser
        from backend.utils.text import strip_html_tags

        def reference(content):
            parser = _AuthorHTMLParser()
            parser.feed(content or '')
            author, _ = parser.texts()
            return author or strip_html_tags(content or '')

        samples = [
            '',
            '纯文本段落，没有标签',
            '<p>第一段</p><p>第二段</p>',
            '<p>正文 <strong>加粗</strong> 尾</p>',
            '<p title="a > b">属性测试</p>',
            '<p>前文</p><blockquote>引用内容</blockquote><p>后文</p>',
            '<div>开头<blockquote>引用<blockquote>嵌套引用</blockquote></blockquote>结尾</div>',
            '<p>代码前</p><pre><code>const a = 1 &lt; 2;</code></pre><p>代码后</p>',
            '<p>行内 <code>inline()</code> 代码</p>',
            '<script>alert(1)</script><p>正文</p>',
            '<p>&nbsp;&nbsp;甲</p><p>&#x4E59;&copy;</p>',
            '<ul><li>一项</li><li>二项</li></ul>',
        ]
        for content in samples:
            assert _author_plain({'content': content}) == reference(content), content
            if content:
                assert _fast_author_text(content) is not None or '<' not in content

    def test_unbalanced_or_commented_markup_falls_back_to_parser(self):
        from backend.services.agent.search import _author_plain, _fast_author_text
        from backend.services.companion.understanding.evidence import _AuthorHTMLParser
        from backend.utils.text import strip_html_tags

        for content in ('<blockquote>未闭合', '<!-- 注释 --><p>x</p>'):
            assert _fast_author_text(content) is None
            parser = _AuthorHTMLParser()
            parser.feed(content)
            author, _ = parser.texts()
            assert _author_plain({'content': content}) == (author or strip_html_tags(content))


class TestMediaReferenceCounting:
    def test_counts_referenced_posts_per_image(self, temp_db, test_user):
        from backend.models import create_post
        from backend.models.db import get_db_context
        from backend.routes.admin.media import _count_image_references

        create_post('图一', '<p><img src="/static/uploads/images/a.png"></p>', True, None, test_user['id'])
        create_post('图一二', '<p><img src="/static/uploads/images/a.png"><img src="/static/uploads/images/b.png"></p>', True, None, test_user['id'])
        create_post('相对路径', '<p><img src="uploads/images/c.png"></p>', True, None, test_user['id'])

        with get_db_context() as conn:
            counts = _count_image_references(conn, ['a.png', 'b.png', 'c.png', 'unused.png'])

        assert counts == {'a.png': 2, 'b.png': 1, 'c.png': 1, 'unused.png': 0}

    def test_deleted_posts_not_counted(self, temp_db, test_user):
        from backend.models import create_post, delete_post
        from backend.models.db import get_db_context
        from backend.routes.admin.media import _count_image_references

        post_id = create_post('将被删除', '<p><img src="/static/uploads/images/gone.png"></p>', True, None, test_user['id'])
        delete_post(post_id)

        with get_db_context() as conn:
            counts = _count_image_references(conn, ['gone.png'])
        assert counts == {'gone.png': 0}
