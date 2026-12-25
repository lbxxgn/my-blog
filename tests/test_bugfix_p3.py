"""P3 审计遗留问题的回归测试。

覆盖：
- 图片优化队列并发入队不丢任务（processing 标志加锁 + 循环 drain）
- 同秒多篇文章的游标分页不漏数据（created_at|id 复合游标）
- 已发布文章编辑时误填 publish_at 不再被静默下线
- 永久删除文章 / 删除标签 / 删除知识库文档时清理关联表与向量
- 媒体库删除原图时同步清理优化图文件与 optimized_images 记录
- 公开列表的私有文章计数/分页与匿名可见性一致
"""

import threading
from queue import Queue

import pytest


def _login(client, user):
    return client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


@pytest.fixture
def media_env(tmp_path, monkeypatch):
    """把媒体目录重定向到临时目录，避免污染真实 uploads。"""
    from backend.routes.admin import media as media_routes

    uploads = tmp_path / 'uploads'
    (uploads / 'images').mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(media_routes, 'UPLOAD_FOLDER', uploads)
    return uploads / 'images'


class TestImageQueueConcurrency:
    @staticmethod
    def _enqueue(q, path):
        # conftest 的 autouse fixture 会把 ImageOptimizationQueue.enqueue 置为空操作，
        # 这里直接复现 enqueue 的两步（入队 + 确保 drain），验证新的加锁 drain 逻辑。
        q.queue.put(path)
        q._ensure_draining()

    def test_enqueue_drains_all_items_and_resets_processing(self, monkeypatch):
        from backend.tasks.image_optimization_task import ImageOptimizationQueue

        q = ImageOptimizationQueue()
        submitted = []

        class StubExecutor:
            def submit(self, fn, path):
                submitted.append(path)

        monkeypatch.setattr(q, 'queue', Queue())
        monkeypatch.setattr(q, 'executor', StubExecutor())
        monkeypatch.setattr(q, 'processing', False)

        for i in range(30):
            self._enqueue(q, f'/tmp/p{i}.jpg')

        assert submitted == [f'/tmp/p{i}.jpg' for i in range(30)]
        assert q.processing is False

    def test_concurrent_enqueue_does_not_lose_items(self, monkeypatch):
        from backend.tasks.image_optimization_task import ImageOptimizationQueue

        q = ImageOptimizationQueue()
        submitted = []
        result_lock = threading.Lock()

        class StubExecutor:
            def submit(self, fn, path):
                with result_lock:
                    submitted.append(path)

        monkeypatch.setattr(q, 'queue', Queue())
        monkeypatch.setattr(q, 'executor', StubExecutor())
        monkeypatch.setattr(q, 'processing', False)

        paths = [f'/tmp/t{i}.jpg' for i in range(200)]
        barrier = threading.Barrier(8)

        def worker(chunk):
            barrier.wait()
            for path in chunk:
                self._enqueue(q, path)

        threads = [
            threading.Thread(target=worker, args=(paths[i::8],))
            for i in range(8)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(submitted) == len(paths)
        assert sorted(submitted) == sorted(paths)
        assert q.processing is False


class TestCursorPagination:
    def test_same_second_posts_are_not_skipped(self, temp_db, test_user):
        from backend.models import create_post, get_all_posts_cursor, get_db_context

        ids = [
            create_post(f'Cursor {i}', f'body {i}', True, None, test_user['id'])
            for i in range(5)
        ]
        with get_db_context() as conn:
            conn.execute("UPDATE posts SET created_at = '2026-12-25 10:00:00'")

        page1 = get_all_posts_cursor(per_page=2)
        assert page1['has_more'] is True
        assert '|' in page1['next_cursor']

        page2 = get_all_posts_cursor(cursor_time=page1['next_cursor'], per_page=2)
        page3 = get_all_posts_cursor(cursor_time=page2['next_cursor'], per_page=2)

        seen = [p['id'] for p in page1['posts'] + page2['posts'] + page3['posts']]
        assert seen == sorted(ids, reverse=True)
        assert page2['has_more'] is True
        assert page3['has_more'] is False

    def test_legacy_timestamp_cursor_is_still_supported(self, temp_db, test_user):
        from backend.models import create_post, get_all_posts_cursor, get_db_context

        create_post('Old one', 'body', True, None, test_user['id'])
        with get_db_context() as conn:
            conn.execute("UPDATE posts SET created_at = '2026-12-20 08:00:00'")

        result = get_all_posts_cursor(cursor_time='2026-12-25 00:00:00', per_page=10)

        assert len(result['posts']) == 1
        assert result['has_more'] is False


class TestEditPublishedPostKeepsPublished:
    def test_publish_at_is_ignored_for_already_published_post(self, client, temp_db, test_admin_user):
        from backend.models import create_post, get_post_by_id

        post_id = create_post('Published post', 'old body', True, None, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.post(
            f'/admin/edit/{post_id}',
            data={
                'title': 'Published post',
                'content': '<p>new body</p>',
                'content_format': 'html',
                'publish_at': '2030-01-01T12:00',
            },
            follow_redirects=True,
        )

        assert response.status_code == 200
        post = get_post_by_id(post_id)
        assert post['is_published'] == 1
        assert post['publish_at'] is None
        assert '已忽略填写的定时发布时间' in response.get_data(as_text=True)


class TestPurgeRelationCleanup:
    def _seed(self, post_id, user_id, other_post_id):
        from backend.models import create_tag, set_post_tags, get_db_context

        create_tag('cleanup-tag')
        set_post_tags(post_id, ['cleanup-tag'])
        with get_db_context() as conn:
            conn.execute(
                "INSERT INTO comments (post_id, author_name, content) VALUES (?, 'x', 'c')",
                (post_id,),
            )
            conn.execute(
                "INSERT INTO post_revisions (post_id, title, content) VALUES (?, 't', 'c')",
                (post_id,),
            )
            conn.execute(
                "INSERT INTO ai_tag_history (post_id, user_id) VALUES (?, ?)",
                (post_id, user_id),
            )
            conn.execute(
                "INSERT INTO drafts (user_id, post_id, title, content) VALUES (?, ?, 'd', 'x')",
                (user_id, post_id),
            )
            conn.execute(
                "INSERT INTO companion_post_analysis (user_id, post_id, content_hash) "
                "VALUES (?, ?, 'h')",
                (user_id, post_id),
            )
            conn.execute(
                "INSERT INTO embeddings (source_type, source_id, vector) VALUES ('post', ?, ?)",
                (post_id, b'1234'),
            )
            conn.execute(
                "INSERT OR IGNORE INTO note_links (source_post_id, target_post_id) VALUES (?, ?)",
                (post_id, other_post_id),
            )

    def test_soft_delete_clears_embedding_and_purge_cleans_relations(self, temp_db, test_user):
        from backend.models import (
            create_post, get_db_context, soft_delete_post, purge_deleted_post,
        )

        post_id = create_post('To purge', 'body', True, None, test_user['id'])
        other_id = create_post('Other post', 'body', True, None, test_user['id'])
        self._seed(post_id, test_user['id'], other_id)

        assert soft_delete_post(post_id) is True
        with get_db_context() as conn:
            assert conn.execute(
                'SELECT COUNT(*) AS c FROM embeddings WHERE source_id = ?', (post_id,)
            ).fetchone()['c'] == 0

        assert purge_deleted_post(post_id) is True
        with get_db_context() as conn:
            checks = [
                ('post_tags', 'post_id'),
                ('comments', 'post_id'),
                ('post_revisions', 'post_id'),
                ('ai_tag_history', 'post_id'),
                ('drafts', 'post_id'),
                ('companion_post_analysis', 'post_id'),
                ('note_links', 'source_post_id'),
                ('note_links', 'target_post_id'),
                ('posts', 'id'),
            ]
            for table, column in checks:
                count = conn.execute(
                    f'SELECT COUNT(*) AS c FROM {table} WHERE {column} = ?', (post_id,)
                ).fetchone()['c']
                assert count == 0, f'{table}.{column} 仍有残留'

    def test_delete_tag_clears_post_tags(self, temp_db, test_user):
        from backend.models import (
            create_post, create_tag, set_post_tags, delete_tag, get_db_context,
        )

        post_id = create_post('Tagged post', 'body', True, None, test_user['id'])
        tag_id = create_tag('orphan-tag')
        set_post_tags(post_id, ['orphan-tag'])

        delete_tag(tag_id)

        with get_db_context() as conn:
            count = conn.execute(
                'SELECT COUNT(*) AS c FROM post_tags WHERE tag_id = ?', (tag_id,)
            ).fetchone()['c']
        assert count == 0

    def test_delete_knowledge_doc_cleans_revisions_and_comments(self, temp_db, test_user):
        from backend.models import (
            create_kb_category, create_knowledge_doc, delete_knowledge_doc, get_db_context,
        )

        cat_id = create_kb_category('Cleanup KB', space='knowledge')
        doc_id = create_knowledge_doc(
            'KB doc', '# body', cat_id, author_id=test_user['id']
        )
        with get_db_context() as conn:
            conn.execute(
                "INSERT INTO comments (post_id, author_name, content) VALUES (?, 'x', 'c')",
                (doc_id,),
            )
            conn.execute(
                "INSERT INTO post_revisions (post_id, title, content) VALUES (?, 't', 'c')",
                (doc_id,),
            )

        assert delete_knowledge_doc(doc_id) is True
        with get_db_context() as conn:
            for table in ('comments', 'post_revisions', 'post_tags'):
                count = conn.execute(
                    f'SELECT COUNT(*) AS c FROM {table} WHERE post_id = ?', (doc_id,)
                ).fetchone()['c']
                assert count == 0, f'{table} 仍有残留'


class TestMediaDeleteCleansOptimized:
    def test_delete_removes_optimized_files_and_records(
        self, client, test_admin_user, media_env, temp_db
    ):
        from backend.models import get_db_context

        target = media_env / 'pic.jpg'
        target.write_bytes(b'jpeg')
        optimized_dir = media_env.parent / 'optimized'
        optimized_dir.mkdir()
        thumb = optimized_dir / 'pic_thumb.webp'
        medium = optimized_dir / 'pic_medium.webp'
        thumb.write_bytes(b'webp')
        medium.write_bytes(b'webp')
        with get_db_context() as conn:
            conn.execute(
                'INSERT INTO optimized_images '
                '(original_path, thumbnail_path, medium_path, status) '
                "VALUES (?, ?, ?, 'completed')",
                (str(target), str(thumb), str(medium)),
            )

        _login(client, test_admin_user)
        response = client.post('/admin/media/library/delete', json={'name': 'pic.jpg'})

        assert response.get_json()['success'] is True
        assert not target.exists()
        assert not thumb.exists()
        assert not medium.exists()
        with get_db_context() as conn:
            count = conn.execute('SELECT COUNT(*) AS c FROM optimized_images').fetchone()['c']
        assert count == 0


class TestPrivatePostListingCounts:
    def test_anonymous_total_excludes_private(self, temp_db, test_user):
        from backend.models import create_post, get_all_posts

        create_post('Public post', 'body', True, None, test_user['id'], access_level='public')
        private_id = create_post(
            'Private post', 'secret', True, None, test_user['id'], access_level='private'
        )

        anonymous = get_all_posts(include_drafts=False, per_page=1)
        assert anonymous['total'] == 1
        assert all(p['id'] != private_id for p in anonymous['posts'])

        as_author = get_all_posts(
            include_drafts=False, per_page=10,
            viewer_user_id=test_user['id'], viewer_role='author',
        )
        assert as_author['total'] == 2

        as_admin = get_all_posts(include_drafts=False, per_page=10, viewer_role='admin')
        assert as_admin['total'] == 2

    def test_anonymous_archive_hides_private_post(self, client, temp_db, test_user):
        from backend.models import create_post

        create_post('Public archive post', 'body', True, None, test_user['id'])
        create_post(
            'Secret archive post', 'body', True, None, test_user['id'],
            access_level='private',
        )

        body = client.get('/archive').get_data(as_text=True)

        assert 'Public archive post' in body
        assert 'Secret archive post' not in body