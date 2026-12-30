"""
AI 模型与推理适配包：Provider 客户端、模型工厂、Embedding、ASR 与提示词执行。

伴侣等领域的业务编排位于 backend/services/。
"""

from .tag_generator import TagGenerator

__all__ = ['TagGenerator']
