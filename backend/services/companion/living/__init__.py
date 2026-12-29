"""伴侣“活着的理解地图”服务层：议程与语言、盲评隔离上下文、误读自检、里程碑与低频主动回看。"""

from backend.services.companion.living.signals import AGENDA_LABELS as AGENDA_LABELS
from backend.services.companion.living.signals import CHANGE_RE as CHANGE_RE
from backend.services.companion.living.signals import CLARIFY_RE as CLARIFY_RE
from backend.services.companion.living.signals import DECIDE_RE as DECIDE_RE
from backend.services.companion.living.signals import EXPLICIT_CHALLENGE_RE as EXPLICIT_CHALLENGE_RE
from backend.services.companion.living.signals import EXPLICIT_VENT_RE as EXPLICIT_VENT_RE
from backend.services.companion.living.signals import MAX_ACTIVE_THREADS as MAX_ACTIVE_THREADS
from backend.services.companion.living.signals import SOLVE_RE as SOLVE_RE
from backend.services.companion.living.signals import TENSION_DIMENSIONS as TENSION_DIMENSIONS
from backend.services.companion.living.signals import VENT_EMOTION_RE as VENT_EMOTION_RE
from backend.services.companion.living.signals import VIVID_WORDS as VIVID_WORDS
from backend.services.companion.living.signals import build_interaction_rules_text as build_interaction_rules_text
from backend.services.companion.living.signals import build_misread_self_check_text as build_misread_self_check_text
from backend.services.companion.living.signals import detect_agenda as detect_agenda
from backend.services.companion.living.signals import expand_cross_concept_queries as expand_cross_concept_queries
from backend.services.companion.living.signals import extract_user_own_words as extract_user_own_words
from backend.services.companion.living.context import _open_threads_with_hypotheses as _open_threads_with_hypotheses
from backend.services.companion.living.context import build_blind_context as build_blind_context
from backend.services.companion.living.context import build_open_inquiries_text as build_open_inquiries_text
from backend.services.companion.living.context import list_living_context as list_living_context
from backend.services.companion.living.context import list_open_loop_notes as list_open_loop_notes
from backend.services.companion.living.context import post_companion_milestone as post_companion_milestone
from backend.services.companion.living.context import record_bubble_feedback as record_bubble_feedback
from backend.services.companion.living.context import record_misread_from_correction as record_misread_from_correction
from backend.services.companion.living.proactive import _evidence_sources as _evidence_sources
from backend.services.companion.living.proactive import _filter_sources_in_scope as _filter_sources_in_scope
from backend.services.companion.living.proactive import _parse_utc as _parse_utc
from backend.services.companion.living.proactive import _select_proactive_candidate as _select_proactive_candidate
from backend.services.companion.living.proactive import _topic_is_available as _topic_is_available
from backend.services.companion.living.proactive import maybe_enqueue_proactive_check as maybe_enqueue_proactive_check
from backend.services.companion.living.proactive import pre_check_proactive_gate as pre_check_proactive_gate
from backend.services.companion.living.proactive import run_proactive_check as run_proactive_check
from backend.services.companion.living.proactive import submit_proactive_feedback as submit_proactive_feedback

__all__ = [
    'expand_cross_concept_queries',
    'detect_agenda',
    'extract_user_own_words',
    'build_misread_self_check_text',
    'build_interaction_rules_text',
    'build_open_inquiries_text',
    'record_misread_from_correction',
    'record_bubble_feedback',
    'build_blind_context',
    'post_companion_milestone',
    'pre_check_proactive_gate',
    'run_proactive_check',
    'maybe_enqueue_proactive_check',
    'submit_proactive_feedback',
    'list_open_loop_notes',
    'list_living_context',
    'AGENDA_LABELS',
    'list_companion_rules',
    'set_companion_rule_status',
    'update_companion_rule_text',
    'record_companion_rule_feedback',
    'add_companion_rule',
    'set_companion_misread_status',
    'create_companion_thread',
    'merge_usage',
]
