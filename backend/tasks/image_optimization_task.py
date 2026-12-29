"""图片后台优化任务系统"""
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Empty, Queue

from backend.config import UPLOAD_FOLDER
from backend.utils.image_processor import generate_image_sizes
from backend.models import get_db_context
from backend.utils.media_paths import to_storage_path

logger = logging.getLogger(__name__)


def _path_match_keys(image_path):
    """匹配 optimized_images.original_path 时的候选写法（相对路径 + 绝对路径）。

    新数据统一存相对 BASE_DIR 的路径；未迁移的旧数据可能还是绝对路径。
    """
    rel = to_storage_path(image_path)
    raw = str(image_path or '')
    keys = [rel]
    if raw and raw not in keys:
        keys.append(raw)
    return keys


def _worker_count():
    """图片优化线程数，可由 IMAGE_OPTIMIZATION_WORKERS 覆盖（默认 4）。"""
    try:
        value = int(os.environ.get('IMAGE_OPTIMIZATION_WORKERS', '4'))
    except ValueError:
        return 4
    return max(1, min(value, 16))

class ImageOptimizationQueue:
    """线程安全的图片优化队列"""
    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance.executor = ThreadPoolExecutor(max_workers=_worker_count())
                cls._instance.queue = Queue()
                cls._instance.processing = False
                cls._instance._state_lock = threading.Lock()
            return cls._instance

    def enqueue(self, image_path):
        """添加图片到优化队列"""
        self.queue.put(image_path)
        logger.info(f'图片已加入优化队列: {image_path}')
        self._ensure_draining()

    def _ensure_draining(self):
        """确保有且只有一个线程在 drain 队列（加锁避免 processing 标志竞态）。"""
        with self._state_lock:
            if self.processing:
                return
            self.processing = True
        self._drain_queue()

    def _drain_queue(self):
        """循环把队列中的图片提交到线程池，直到队列为空。"""
        try:
            while True:
                try:
                    image_path = self.queue.get_nowait()
                except Empty:
                    with self._state_lock:
                        # 收尾与 enqueue 的检查都用 _state_lock 串行化：
                        # 若此刻又有新任务入队则继续 drain，否则才真正结束。
                        if self.queue.empty():
                            self.processing = False
                            return
                    continue
                self.executor.submit(self._optimize_image, image_path)
        except Exception:
            with self._state_lock:
                self.processing = False
            raise

    def _optimize_image(self, image_path):
        """优化单张图片"""
        try:
            self._update_status(image_path, 'processing')

            uploads_dir = Path(UPLOAD_FOLDER)
            output_dir = uploads_dir / 'optimized'
            output_dir.mkdir(parents=True, exist_ok=True)

            result = generate_image_sizes(image_path, str(output_dir))

            thumbnail = result.get('thumbnail')
            medium = result.get('medium')
            large = result.get('large')
            feed = result.get('feed')

            # generate_image_sizes 失败时会返回全 None；此时绝不能标记 completed，
            # 否则库记录为“完成”但文件缺失，文章页就会 404。
            if not any((thumbnail, medium, large, feed)):
                self._update_status(image_path, 'failed', '未生成任何优化尺寸')
                logger.error(f'图片优化未产出任何尺寸: {image_path}')
                return

            # 计算文件大小（仅统计真实存在的文件）
            original_size = Path(image_path).stat().st_size
            optimized_size = sum(
                Path(p).stat().st_size for p in (thumbnail, medium, large, feed)
                if p and Path(p).exists()
            )

            # 入库统一存相对项目根目录的路径，避免项目目录迁移后全部失效
            self._update_completion(
                image_path,
                to_storage_path(thumbnail) if thumbnail else None,
                to_storage_path(medium) if medium else None,
                to_storage_path(large) if large else None,
                original_size,
                optimized_size,
                feed_path=to_storage_path(feed) if feed else None,
            )

            logger.info(f'图片优化完成: {image_path}')

        except Exception as e:
            logger.error(f'图片优化失败: {image_path}, 错误: {e}')
            self._update_status(image_path, 'failed', str(e))

    def _update_status(self, image_path, status, error=None):
        """更新优化状态"""
        keys = _path_match_keys(image_path)
        placeholders = ','.join('?' * len(keys))
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                UPDATE optimized_images
                SET status = ?, error_message = ?
                WHERE original_path IN ({placeholders})
            ''', (status, error, *keys))
            conn.commit()

    def _update_completion(self, original_path, thumbnail, medium, large,
                          original_size, optimized_size, feed_path=None):
        """更新优化完成信息"""
        keys = _path_match_keys(original_path)
        placeholders = ','.join('?' * len(keys))
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                UPDATE optimized_images
                SET thumbnail_path = ?,
                    medium_path = ?,
                    large_path = ?,
                    feed_path = ?,
                    original_size = ?,
                    optimized_size = ?,
                    status = 'completed',
                    completed_at = CURRENT_TIMESTAMP
                WHERE original_path IN ({placeholders})
            ''', (thumbnail, medium, large, feed_path, original_size, optimized_size, *keys))
            conn.commit()

# 全局实例
optimization_queue = ImageOptimizationQueue()

def queue_image_optimization(image_path):
    """队列化图片优化任务（对外接口）"""
    optimization_queue.enqueue(image_path)
