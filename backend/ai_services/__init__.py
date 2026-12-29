"""
AI 模型与推理适配包：Provider 客户端、模型工厂、Embedding、ASR 与提示词执行。

伴侣与卡片等领域的业务编排位于 backend/services/。
"""

from .tag_generator import TagGenerator
from backend.services.card_merger import AICardMerger

__all__ = ['TagGenerator', 'AICardMerger']
