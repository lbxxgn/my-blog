"""伴侣自进化记忆服务：记忆工具执行、混合召回上下文、显式记/忘、后台反思与反馈重写。"""

from backend.services.companion.memory.tools import CHAT_MEMORY_TOOL_SPECS as CHAT_MEMORY_TOOL_SPECS
from backend.services.companion.memory.tools import MEMORY_TOOL_SPECS as MEMORY_TOOL_SPECS
from backend.services.companion.memory.tools import _FORGET_PATTERNS as _FORGET_PATTERNS
from backend.services.companion.memory.tools import _REMEMBER_RE as _REMEMBER_RE
from backend.services.companion.memory.tools import _SECRET_SKIP_RE as _SECRET_SKIP_RE
from backend.services.companion.memory.tools import _find_near_duplicate as _find_near_duplicate
from backend.services.companion.memory.tools import _guess_explicit_category as _guess_explicit_category
from backend.services.companion.memory.tools import classify_memory_category as classify_memory_category
from backend.services.companion.memory.tools import _safe_list_active as _safe_list_active
from backend.services.companion.memory.tools import build_memory_tool_executor as build_memory_tool_executor
from backend.services.companion.memory.tools import execute_memory_tool as execute_memory_tool
from backend.services.companion.memory.tools import handle_explicit_memory_command as handle_explicit_memory_command
from backend.services.companion.memory.tools import handle_explicit_memory_command_is_pure_command as handle_explicit_memory_command_is_pure_command
from backend.services.companion.memory.tools import save_memory_with_vector as save_memory_with_vector
from backend.services.companion.memory.tools import save_style_lesson as save_style_lesson
from backend.services.companion.memory.retrieval import _embed_memory_text as _embed_memory_text
from backend.services.companion.memory.retrieval import _embed_with_model_name as _embed_with_model_name
from backend.services.companion.memory.retrieval import build_agent_memory_context as build_agent_memory_context
from backend.services.companion.memory.retrieval import recall_relevant_memories as recall_relevant_memories
from backend.services.companion.memory.reflection import _REFLECTION_OP_LIMIT as _REFLECTION_OP_LIMIT
from backend.services.companion.memory.reflection import process_memory_reflection as process_memory_reflection
from backend.services.companion.memory.reflection import run_memory_reflection_task as run_memory_reflection_task
from backend.services.companion.memory.reflection import schedule_memory_reflection as schedule_memory_reflection
from backend.services.companion.memory.feedback import _apply_chat_model_override as _apply_chat_model_override
from backend.services.companion.memory.feedback import _provider_for_user as _provider_for_user
from backend.services.companion.memory.feedback import _rewrite_reply_compat as _rewrite_reply_compat
from backend.services.companion.memory.feedback import submit_message_feedback as submit_message_feedback

__all__ = [
    'CHAT_MEMORY_TOOL_SPECS',
    'MEMORY_TOOL_SPECS',
    'build_agent_memory_context',
    'classify_memory_category',
    'build_memory_tool_executor',
    'execute_memory_tool',
    'handle_explicit_memory_command',
    'handle_explicit_memory_command_is_pure_command',
    'process_memory_reflection',
    'recall_relevant_memories',
    'run_memory_reflection_task',
    'save_memory_with_vector',
    'save_style_lesson',
    'schedule_memory_reflection',
    'submit_message_feedback',
]
