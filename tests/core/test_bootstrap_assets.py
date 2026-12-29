"""静态资源引导（bootstrap/assets）测试。

覆盖静态缓存头、Service Worker 路由、Vite manifest 解析，
以及启动时恢复图片优化任务的筛选逻辑。
"""

import json
import os

import pytest

from backend.bootstrap import assets


@pytest.fixture(autouse=True)
def _reset_vite_cache(monkeypatch):
    monkeypatch.setattr(assets, '_vite_manifest_cache', None)
    monkeypatch.setattr(assets, '_vite_manifest_mtime', 0)


class TestStaticCacheHeaders:

    def test_css_and_js_are_immutable(self, client):
        for path in ('/static/css/home.css', '/static/js/admin-backup-status.js'):
            response = client.get(path)

            assert response.status_code == 200
            assert 'immutable' in response.headers['Cache-Control']
            assert 'max-age=31536000' in response.headers['Cache-Control']

    def test_images_use_one_week_cache(self, client):
        response = client.get('/static/icons/icon-192.png')

        assert response.status_code == 200
        assert response.headers['Cache-Control'] == 'public, max-age=604800'

    def test_fonts_are_immutable(self, client, tmp_path, monkeypatch):
        # 字体缓存规则与具体构建产物无关：用临时静态目录构造一个字体文件，
        # 避免依赖 static/frontend 的 Vite 哈希文件名（未构建前端或升级依赖时会失效）。
        (tmp_path / 'test-font.woff2').write_bytes(b'wOF2')
        monkeypatch.setattr(client.application, 'static_folder', str(tmp_path))

        response = client.get('/static/test-font.woff2')

        assert response.status_code == 200
        assert 'immutable' in response.headers['Cache-Control']

    def test_non_static_path_has_no_override(self, client):
        response = client.get('/')

        assert 'immutable' not in response.headers.get('Cache-Control', '')

    def test_service_worker_is_not_cached(self, client):
        response = client.get('/sw.js')

        assert response.status_code == 200
        assert response.headers['Cache-Control'] == 'no-cache'
        assert 'javascript' in response.headers['Content-Type']


class TestViteAsset:

    def _write_manifest(self, tmp_path, monkeypatch, manifest):
        static_dir = tmp_path / 'static' / 'frontend' / '.vite'
        static_dir.mkdir(parents=True)
        (static_dir / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        monkeypatch.setattr(assets, 'BASE_DIR', tmp_path)

    def test_missing_manifest_returns_empty(self, tmp_path, monkeypatch):
        monkeypatch.setattr(assets, 'BASE_DIR', tmp_path)

        assert assets.vite_asset() == {'js': [], 'css': [], 'assets': []}

    def test_missing_entry_returns_empty(self, tmp_path, monkeypatch):
        self._write_manifest(tmp_path, monkeypatch, {})

        assert assets.vite_asset('src/main.tsx') == {'js': [], 'css': [], 'assets': []}

    def test_entry_files_are_prefixed(self, tmp_path, monkeypatch):
        self._write_manifest(tmp_path, monkeypatch, {
            'src/main.tsx': {
                'file': 'assets/main-abc.js',
                'css': ['assets/main-def.css'],
                'assets': ['assets/logo.svg'],
            },
        })

        result = assets.vite_asset('src/main.tsx')

        assert result['js'] == ['frontend/assets/main-abc.js']
        assert result['css'] == ['frontend/assets/main-def.css']
        assert result['assets'] == ['frontend/assets/logo.svg']

    def test_imports_are_flattened_and_deduped(self, tmp_path, monkeypatch):
        self._write_manifest(tmp_path, monkeypatch, {
            'src/main.tsx': {
                'file': 'assets/main.js',
                'imports': ['_runtime.js', '_runtime.js', '_vendor.js', '_missing.js'],
            },
            '_runtime.js': {'file': 'assets/main.js'},
            '_vendor.js': {'file': 'assets/vendor.js'},
        })

        result = assets.vite_asset('src/main.tsx')

        assert result['js'] == ['frontend/assets/main.js', 'frontend/assets/vendor.js']

    def test_manifest_is_cached_until_mtime_changes(self, tmp_path, monkeypatch):
        self._write_manifest(tmp_path, monkeypatch, {
            'src/main.tsx': {'file': 'assets/one.js'},
        })

        assert assets.vite_asset()['js'] == ['frontend/assets/one.js']

        manifest_path = tmp_path / 'static/frontend/.vite/manifest.json'
        # 显式推进 mtime，避免文件系统时间戳精度或同刻写入导致缓存未失效
        old_mtime = manifest_path.stat().st_mtime
        manifest_path.write_text(
            json.dumps({'src/main.tsx': {'file': 'assets/two.js'}}), encoding='utf-8'
        )
        os.utime(manifest_path, (old_mtime, old_mtime + 5))

        assert assets.vite_asset()['js'] == ['frontend/assets/two.js']

    def test_corrupted_manifest_returns_empty(self, tmp_path, monkeypatch):
        static_dir = tmp_path / 'static' / 'frontend' / '.vite'
        static_dir.mkdir(parents=True)
        (static_dir / 'manifest.json').write_text('{not json', encoding='utf-8')
        monkeypatch.setattr(assets, 'BASE_DIR', tmp_path)

        assert assets.vite_asset() == {'js': [], 'css': [], 'assets': []}


class TestStartupRequeue:
    """启动恢复：只把原图仍存在的任务重新入队。"""

    def _insert(self, original_path, status='pending', medium_path=None):
        from backend.models import get_db_context
        with get_db_context() as conn:
            conn.execute(
                '''INSERT INTO optimized_images (original_path, status, medium_path)
                   VALUES (?, ?, ?)''',
                (original_path, status, medium_path),
            )

    def test_only_existing_originals_are_requeued(self, client, temp_db, tmp_path, monkeypatch):
        from backend.tasks import image_optimization_task

        pending = tmp_path / 'pending.jpg'
        pending.write_bytes(b'x')
        completed_without_medium = tmp_path / 'incomplete.jpg'
        completed_without_medium.write_bytes(b'x')
        done = tmp_path / 'done.jpg'
        done.write_bytes(b'x')

        self._insert(str(pending), 'pending')
        self._insert('/nonexistent/old-machine.jpg', 'pending')
        self._insert(str(completed_without_medium), 'completed', None)
        self._insert(str(done), 'completed', '/static/uploads/optimized/done_medium.webp')

        queued = []
        monkeypatch.setattr(
            image_optimization_task,
            'queue_image_optimization',
            lambda path: queued.append(path),
        )

        client.application.auto_regenerate_assets()

        assert set(queued) == {str(pending), str(completed_without_medium)}

    def test_stuck_processing_record_is_requeued(self, client, temp_db, tmp_path, monkeypatch):
        """进程在优化中崩溃后，卡在 processing 的记录启动时应重新入队。"""
        from backend.tasks import image_optimization_task

        stuck = tmp_path / 'stuck.jpg'
        stuck.write_bytes(b'x')
        self._insert(str(stuck), 'processing')

        queued = []
        monkeypatch.setattr(
            image_optimization_task,
            'queue_image_optimization',
            lambda path: queued.append(path),
        )

        client.application.auto_regenerate_assets()

        assert queued == [str(stuck)]

    def test_requeue_failure_is_swallowed(self, client, temp_db, tmp_path, monkeypatch):
        from backend.tasks import image_optimization_task

        existing = tmp_path / 'boom.jpg'
        existing.write_bytes(b'x')
        self._insert(str(existing), 'pending')

        def _boom(path):
            raise RuntimeError('queue unavailable')

        monkeypatch.setattr(image_optimization_task, 'queue_image_optimization', _boom)

        client.application.auto_regenerate_assets()
