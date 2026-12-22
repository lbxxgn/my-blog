"""原图 → 优化图 URL 查找的回归测试。

重点覆盖 ``optimized_images.original_path`` 的精确匹配语义：
记录里存的绝对路径与当前部署根目录不一致时（换机器、搬目录），
查找会静默失败并回退原图。
"""

import pytest

from backend.routes import blog as blog_routes


@pytest.fixture
def project(tmp_path, monkeypatch):
    """把项目根目录重定向到临时目录，避免读写真实 static/uploads。"""
    images = tmp_path / 'static' / 'uploads' / 'images'
    optimized = tmp_path / 'static' / 'uploads' / 'optimized'
    images.mkdir(parents=True)
    optimized.mkdir(parents=True)
    monkeypatch.setattr(blog_routes, 'BASE_DIR', tmp_path)
    return tmp_path


def _insert_image_record(original_path, status='completed', **paths):
    from backend.models import get_db_context

    columns = ['original_path', 'status', *paths.keys()]
    values = [original_path, status, *paths.values()]
    placeholders = ', '.join('?' for _ in columns)
    with get_db_context() as conn:
        conn.execute(
            f'INSERT INTO optimized_images ({", ".join(columns)}) VALUES ({placeholders})',
            values,
        )


def _touch(project, relative):
    path = project / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'fake-image')
    return path


class TestOptimizedLookup:
    """命中记录且文件存在时返回优化图。"""

    def test_returns_requested_size(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        media = _touch(project, 'static/uploads/optimized/hash123_medium.webp')
        _insert_image_record(
            str(project / 'static/uploads/images/photo.jpg'),
            medium_path=str(media),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'medium'
        )

        assert result == '/static/uploads/optimized/hash123_medium.webp'

    def test_falls_back_when_requested_size_file_is_missing(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        large = _touch(project, 'static/uploads/optimized/hash123_large.webp')
        _insert_image_record(
            str(project / 'static/uploads/images/photo.jpg'),
            medium_path=str(project / 'static/uploads/optimized/hash123_medium.webp'),
            large_path=str(large),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'medium'
        )

        assert result == '/static/uploads/optimized/hash123_large.webp'

    def test_feed_size_maps_to_medium(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        medium = _touch(project, 'static/uploads/optimized/hash123_medium.webp')
        _insert_image_record(
            str(project / 'static/uploads/images/photo.jpg'),
            medium_path=str(medium),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'feed'
        )

        assert result == '/static/uploads/optimized/hash123_medium.webp'

    def test_feed_size_prefers_feed_path(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        medium = _touch(project, 'static/uploads/optimized/hash123_medium.webp')
        feed = _touch(project, 'static/uploads/optimized/hash123_feed.webp')
        _insert_image_record(
            str(project / 'static/uploads/images/photo.jpg'),
            medium_path=str(medium),
            feed_path=str(feed),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'feed'
        )

        assert result == '/static/uploads/optimized/hash123_feed.webp'


class TestOriginalPathMismatch:
    """original_path 规范化：相对路径与旧绝对路径（含旧项目目录）都能命中。"""

    def test_legacy_absolute_path_from_another_machine_is_matched_via_suffix(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        _touch(project, 'static/uploads/optimized/hash123_medium.webp')
        _insert_image_record(
            '/Users/someone-else/simple-blog/static/uploads/images/photo.jpg',
            medium_path=str(project / 'static/uploads/optimized/hash123_medium.webp'),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'medium'
        )

        assert result == '/static/uploads/optimized/hash123_medium.webp'

    def test_relative_original_path_is_matched(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        _touch(project, 'static/uploads/optimized/hash123_medium.webp')
        _insert_image_record(
            'static/uploads/images/photo.jpg',
            medium_path='static/uploads/optimized/hash123_medium.webp',
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'medium'
        )

        assert result == '/static/uploads/optimized/hash123_medium.webp'

    def test_pending_record_is_ignored(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        medium = _touch(project, 'static/uploads/optimized/hash123_medium.webp')
        _insert_image_record(
            str(project / 'static/uploads/images/photo.jpg'),
            status='pending',
            medium_path=str(medium),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'medium'
        )

        assert result == '/static/uploads/images/photo.jpg'

    def test_record_pointing_outside_project_root_is_rejected(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        outside = project.parent / 'outside.webp'
        outside.write_bytes(b'x')
        _insert_image_record(
            str(project / 'static/uploads/images/photo.jpg'),
            medium_path=str(outside),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'medium'
        )

        assert result == '/static/uploads/images/photo.jpg'


class TestPassThrough:
    """不需要查库的路径直接原样返回。"""

    @pytest.mark.parametrize('url', [
        'https://cdn.example.com/a.jpg',
        '/static/icons/logo.png',
        '/static/uploads/optimized/abcdef1_medium.webp',
    ])
    def test_untracked_paths_are_returned_unchanged(self, project, temp_db, url):
        assert blog_routes.get_optimized_image_url(url) == url

    def test_invalid_size_falls_back_to_medium(self, project, temp_db):
        _touch(project, 'static/uploads/images/photo.jpg')
        medium = _touch(project, 'static/uploads/optimized/hash123_medium.webp')
        _insert_image_record(
            str(project / 'static/uploads/images/photo.jpg'),
            medium_path=str(medium),
        )

        result = blog_routes.get_optimized_image_url(
            '/static/uploads/images/photo.jpg', 'bogus; DROP TABLE posts'
        )

        assert result == '/static/uploads/optimized/hash123_medium.webp'
