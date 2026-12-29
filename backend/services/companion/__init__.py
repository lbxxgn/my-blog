"""伴侣领域服务包：对话编排、各子域服务与模型侧提示词/LLM 调用。

包级别 re-export `conversation.py` 的接口，兼容旧的 `from backend.services.companion import ...` 写法；
新代码也可从 `backend.services.companion.conversation` 或对应子模块显式导入。
"""

from .conversation import CompanionContentError as CompanionContentError
from .conversation import _prepare_post as _prepare_post
from .conversation import _record_usage as _record_usage
from .conversation import _scope_conditions as _scope_conditions
from .conversation import _source_payload as _source_payload
from .conversation import chat_about_post as chat_about_post
from .conversation import chat_general as chat_general
from .conversation import conversation_payload as conversation_payload
from .conversation import find_related_records as find_related_records
from .conversation import general_conversation_payload as general_conversation_payload
from .conversation import get_companion_post as get_companion_post
from .conversation import get_owned_conversation as get_owned_conversation
from .conversation import list_companion_posts as list_companion_posts

__all__ = ['CompanionContentError', '_prepare_post', '_record_usage', '_scope_conditions', '_source_payload', 'chat_about_post', 'chat_general', 'conversation_payload', 'find_related_records', 'general_conversation_payload', 'get_companion_post', 'get_owned_conversation', 'list_companion_posts']
