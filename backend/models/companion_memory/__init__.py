"""伴侣自进化 Agentic 记忆：结构化长期记忆、混合召回、变更审计快照、时序替代与回滚。

早期基于文章观察的 ``companion_memories`` 已在迁移 028 清理；正式断言仍由 ``companion_user_assertions`` 保存：
- 本模块存储聊天中形成的事实、近况事件、关系共同记忆、相处经验（style）以及用户主动记/忘的内容；
- 跨会话共享（不按单个 conversation_id 隔离），通过词法 + 向量（可选）+ 重要度/效用混合排序召回；
- 用户主动忘掉的内容写入 ``forget`` 日志作为“墓碑”，后台自动反思/整理不得再把它加回来；
- 状态被新事实取代时走非破坏性时序替代（``status='superseded'`` + ``superseded_by``），保留历史可追溯；
- 所有修改/归档/合并/批次整理都在日志里记录完整 ``before`` 快照（``snapshot_json``），支持单条或整批一键撤销。
"""

from ..db import get_db_context as get_db_context

from .common import (
    AGENT_MEMORY_CATEGORIES as AGENT_MEMORY_CATEGORIES,
    AGENT_MEMORY_CATEGORY_LABELS as AGENT_MEMORY_CATEGORY_LABELS,
    AGENT_MEMORY_SOURCES as AGENT_MEMORY_SOURCES,
    _PUBLIC_COLUMNS as _PUBLIC_COLUMNS,
    _age_days as _age_days,
    _bigrams as _bigrams,
    _clamp_salience as _clamp_salience,
    _clean as _clean,
    _cosine as _cosine,
    _fetch_full as _fetch_full,
    _lexical_overlap as _lexical_overlap,
    _log_change as _log_change,
    _now_sql as _now_sql,
    _pack_vector as _pack_vector,
    _parse_related as _parse_related,
    _row_to_dict as _row_to_dict,
    _set_state_conn as _set_state_conn,
    _unpack_vector as _unpack_vector,
    add_memory_audit_entry as add_memory_audit_entry,
    get_memory_state as get_memory_state,
    is_user_forgotten as is_user_forgotten,
    list_user_forget_tombstones as list_user_forget_tombstones,
    set_memory_state as set_memory_state,
)
from .crud import (
    add_agent_memory as add_agent_memory,
    add_agent_memory_note as add_agent_memory_note,
    archive_agent_memory as archive_agent_memory,
    find_forget_matches as find_forget_matches,
    find_near_duplicate_memory as find_near_duplicate_memory,
    get_agent_memory as get_agent_memory,
    list_agent_memories as list_agent_memories,
    merge_agent_memory_evidence as merge_agent_memory_evidence,
    supersede_agent_memory as supersede_agent_memory,
    touch_agent_memories_used as touch_agent_memories_used,
    update_agent_memory as update_agent_memory,
)
from .style import (
    adjust_style_counters as adjust_style_counters,
    list_style_examples as list_style_examples,
    list_style_rules as list_style_rules,
)
from .recall import (
    add_related_links as add_related_links,
    recall_agent_memories as recall_agent_memories,
)
from .rollback import (
    _apply_snapshot_to_conn as _apply_snapshot_to_conn,
    _public_log_row as _public_log_row,
    _restore_row_fields as _restore_row_fields,
    _rollback_batch_in_conn as _rollback_batch_in_conn,
    list_agent_memory_logs as list_agent_memory_logs,
    rollback_agent_memory_log as rollback_agent_memory_log,
    rollback_memory_batch as rollback_memory_batch,
)
from .feedback import (
    set_companion_message_feedback as set_companion_message_feedback,
    update_companion_message_reply as update_companion_message_reply,
)

__all__ = [
    'AGENT_MEMORY_CATEGORIES',
    'AGENT_MEMORY_CATEGORY_LABELS',
    'add_agent_memory',
    'update_agent_memory',
    'archive_agent_memory',
    'supersede_agent_memory',
    'merge_agent_memory_evidence',
    'find_near_duplicate_memory',
    'adjust_style_counters',
    'list_style_rules',
    'add_related_links',
    'rollback_agent_memory_log',
    'rollback_memory_batch',
    'get_memory_state',
    'set_memory_state',
    'add_memory_audit_entry',
    'get_agent_memory',
    'list_agent_memories',
    'list_agent_memory_logs',
    'list_user_forget_tombstones',
    'is_user_forgotten',
    'recall_agent_memories',
    'touch_agent_memories_used',
    'list_style_examples',
    'find_forget_matches',
    'set_companion_message_feedback',
    'update_companion_message_reply',
    'add_agent_memory_note',
]
