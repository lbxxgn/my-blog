"""图片后台优化任务系统"""
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

from backend.config import UPLOAD_FOLDER
from backend.image_processor import generate_image_sizes
from backend.models import get_db_context

logger = logging.getLogger(__name__)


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
            return cls._instance

    def enqueue(self, image_path):
        """添加图片到优化队列"""
        self.queue.put(image_path)
        logger.info(f'图片已加入优化队列: {image_path}')

        if not self.processing:
            self._process_queue()

    def _process_queue(self):
        """处理队列中的图片"""
        if self.queue.empty():
            self.processing = False
            return

        self.processing = True
        image_path = self.queue.get()

        # 提交到线程池
        self.executor.submit(self._optimize_image, image_path)

        # 继续处理下一个
        self._process_queue()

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

            # generate_image_sizes 失败时会返回全 None；此时绝不能标记 completed，
            # 否则库记录为“完成”但文件缺失，文章页就会 404。
            if not any((thumbnail, medium, large)):
                self._update_status(image_path, 'failed', '未生成任何优化尺寸')
                logger.error(f'图片优化未产出任何尺寸: {image_path}')
                return

            # 计算文件大小（仅统计真实存在的文件）
            original_size = Path(image_path).stat().st_size
            optimized_size = sum(
                Path(p).stat().st_size for p in (thumbnail, medium, large)
                if p and Path(p).exists()
            )

            self._update_completion(
                image_path,
                thumbnail,
                medium,
                large,
                original_size,
                optimized_size
            )

            logger.info(f'图片优化完成: {image_path}')

        except Exception as e:
            logger.error(f'图片优化失败: {image_path}, 错误: {e}')
            self._update_status(image_path, 'failed', str(e))

    def _update_status(self, image_path, status, error=None):
        """更新优化状态"""
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE optimized_images
                SET status = ?, error_message = ?
                WHERE original_path = ?
            ''', (status, error, image_path))
            conn.commit()

    def _update_completion(self, original_path, thumbnail, medium, large,
                          original_size, optimized_size):
        """更新优化完成信息"""
        with get_db_context() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE optimized_images
                SET thumbnail_path = ?,
                    medium_path = ?,
                    large_path = ?,
                    original_size = ?,
                    optimized_size = ?,
                    status = 'completed',
                    completed_at = CURRENT_TIMESTAMP
                WHERE original_path = ?
            ''', (thumbnail, medium, large, original_size, optimized_size, original_path))
            conn.commit()

# 全局实例
optimization_queue = ImageOptimizationQueue()

def queue_image_optimization(image_path):
    """队列化图片优化任务（对外接口）"""
    optimization_queue.enqueue(image_path)
