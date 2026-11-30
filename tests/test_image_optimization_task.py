"""图片优化后台任务（image_optimization_task）的同步单元测试。

直接调用 ``_optimize_image``，覆盖成功、无产出、异常三条路径，
避免依赖线程池与真实 static/uploads。
"""

import pytest
from PIL import Image

from backend.tasks import image_optimization_task
from backend.tasks.image_optimization_task import ImageOptimizationQueue


@pytest.fixture
def task_env(tmp_path, monkeypatch, temp_db):
    """上传目录与数据库都指向临时位置。"""
    uploads = tmp_path / 'uploads'
    images = uploads / 'images'
    images.mkdir(parents=True)
    (uploads / 'optimized').mkdir()
    monkeypatch.setattr(image_optimization_task, 'UPLOAD_FOLDER', uploads)
    return images


def _jpeg(path, size=(1600, 1000)):
    Image.new('RGB', size, (30, 120, 200)).save(path, format='JPEG')
    return path


def _insert_record(original_path):
    from backend.models import get_db_context
    with get_db_context() as conn:
        conn.execute(
            'INSERT INTO optimized_images (original_path, status) VALUES (?, ?)',
            (str(original_path), 'pending'),
        )


def _record(original_path):
    from backend.models import get_db_context
    with get_db_context() as conn:
        row = conn.execute(
            'SELECT * FROM optimized_images WHERE original_path = ?', (str(original_path),)
        ).fetchone()
    return dict(row) if row else None


class TestOptimizeImage:

    def test_success_marks_completed_and_fills_paths(self, task_env):
        image = _jpeg(task_env / '20260101-120000-abcd1234.jpg')
        _insert_record(image)

        ImageOptimizationQueue()._optimize_image(str(image))

        row = _record(image)
        assert row['status'] == 'completed'
        assert row['error_message'] is None
        assert row['completed_at'] is not None
        for column in ('thumbnail_path', 'medium_path', 'large_path'):
            assert row[column]
            assert row[column].endswith('.webp')
        assert row['original_size'] == image.stat().st_size
        assert row['optimized_size'] > 0

    def test_generated_files_land_in_configured_upload_dir(self, task_env):
        image = _jpeg(task_env / '20260101-120000-beef5678.jpg')
        _insert_record(image)

        ImageOptimizationQueue()._optimize_image(str(image))

        row = _record(image)
        optimized_dir = task_env.parent / 'optimized'
        for column in ('thumbnail_path', 'medium_path', 'large_path'):
            assert row[column].startswith(str(optimized_dir))
            assert (task_env.parent / 'optimized').exists()

    def test_corrupted_image_marks_failed_instead_of_completed(self, task_env):
        image = task_env / 'broken.jpg'
        image.write_bytes(b'not an image')
        _insert_record(image)

        ImageOptimizationQueue()._optimize_image(str(image))

        row = _record(image)
        assert row['status'] == 'failed'
        assert row['error_message']
        assert row['medium_path'] is None

    def test_missing_original_marks_failed(self, task_env):
        image = task_env / 'gone.jpg'
        _insert_record(image)

        ImageOptimizationQueue()._optimize_image(str(image))

        row = _record(image)
        assert row['status'] == 'failed'
        assert row['error_message']

    def test_unknown_record_does_not_raise(self, task_env):
        image = _jpeg(task_env / '20260101-120000-9999aaaa.jpg')

        ImageOptimizationQueue()._optimize_image(str(image))


class TestQueueInterface:

    def test_queue_image_optimization_delegates_to_singleton(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            image_optimization_task.optimization_queue,
            'enqueue',
            lambda path: calls.append(path),
        )

        image_optimization_task.queue_image_optimization('/tmp/some.jpg')

        assert calls == ['/tmp/some.jpg']
