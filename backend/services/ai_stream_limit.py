"""AI 流式（SSE）连接的进程内并发上限。

gunicorn gthread 同步 worker 在 SSE 流结束前会一直占用 1 个 HTTP 线程。如果不加限制，
大量慢模型流会占满全部 HTTP 线程，连带把首页、登录和 /healthz 一起拖慢。
这里用「全局上限 + 单用户上限」给普通请求留出固定的线程余量；超限请求直接快速返回 429。

通过环境变量调整（进程启动时读取默认值）：
- MAX_CONCURRENT_AI_STREAMS：全进程并发 AI 流上限（默认 16）
- MAX_CONCURRENT_AI_STREAMS_PER_USER：单用户并发 AI 流上限（默认 4）
"""
import os
import threading

__all__ = ['AIStreamLimiter', 'ai_stream_limiter']


def _positive_int_env(name, default):
    try:
        val = int(os.environ.get(name, ''))
        return val if val > 0 else default
    except (TypeError, ValueError):
        return default


class AIStreamLimiter:
    """线程安全的计数信号量（支持全局限额与单用户限额）。"""

    def __init__(self, max_total=None, max_per_user=None):
        self.max_total = (
            max_total if max_total is not None
            else _positive_int_env('MAX_CONCURRENT_AI_STREAMS', 16)
        )
        self.max_per_user = (
            max_per_user if max_per_user is not None
            else _positive_int_env('MAX_CONCURRENT_AI_STREAMS_PER_USER', 4)
        )
        self._lock = threading.Lock()
        self._total = 0
        self._per_user = {}

    def try_acquire(self, user_id) -> bool:
        with self._lock:
            if self.max_total > 0 and self._total >= self.max_total:
                return False
            current = self._per_user.get(user_id, 0)
            if self.max_per_user > 0 and current >= self.max_per_user:
                return False
            self._total += 1
            self._per_user[user_id] = current + 1
            return True

    def release(self, user_id) -> None:
        with self._lock:
            current = self._per_user.get(user_id, 0)
            if current <= 0:
                return  # 幂等保护：重复释放不应把计数减成负数
            if current == 1:
                self._per_user.pop(user_id, None)
            else:
                self._per_user[user_id] = current - 1
            self._total = max(0, self._total - 1)

    @property
    def active_count(self) -> int:
        with self._lock:
            return self._total


ai_stream_limiter = AIStreamLimiter()
