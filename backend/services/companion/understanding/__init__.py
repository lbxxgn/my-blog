"""从作者原文建立证据观察与反证假设，并据此组装对话和画像上下文。"""

from backend.services.companion.understanding.evidence import SOURCE_WEIGHTS as SOURCE_WEIGHTS
from backend.services.companion.understanding.evidence import STOP_BIGRAMS as STOP_BIGRAMS
from backend.services.companion.understanding.evidence import UnderstandingScopeError as UnderstandingScopeError
from backend.services.companion.understanding.evidence import _AuthorHTMLParser as _AuthorHTMLParser
from backend.services.companion.understanding.evidence import _clean_paragraphs as _clean_paragraphs
from backend.services.companion.understanding.evidence import _eligible_post_rows as _eligible_post_rows
from backend.services.companion.understanding.evidence import _is_suppressed as _is_suppressed
from backend.services.companion.understanding.evidence import _lexical_score as _lexical_score
from backend.services.companion.understanding.evidence import _norm as _norm
from backend.services.companion.understanding.evidence import _obs_weight as _obs_weight
from backend.services.companion.understanding.evidence import _observed_date as _observed_date
from backend.services.companion.understanding.evidence import _query_raw_post as _query_raw_post
from backend.services.companion.understanding.evidence import _record_hash as _record_hash
from backend.services.companion.understanding.evidence import _row_to_record as _row_to_record
from backend.services.companion.understanding.evidence import _similar_text as _similar_text
from backend.services.companion.understanding.evidence import _snippet_around as _snippet_around
from backend.services.companion.understanding.evidence import _split_chunks as _split_chunks
from backend.services.companion.understanding.evidence import _terms as _terms
from backend.services.companion.understanding.evidence import get_longterm_post as get_longterm_post
from backend.services.companion.understanding.evidence import retrieve_evidence_candidates as retrieve_evidence_candidates
from backend.services.companion.understanding.observation import _backfill_rows_all as _backfill_rows_all
from backend.services.companion.understanding.observation import _count_backfill_candidates_exact as _count_backfill_candidates_exact
from backend.services.companion.understanding.observation import backfill_candidates_page as backfill_candidates_page
from backend.services.companion.understanding.observation import process_backfill_batch as process_backfill_batch
from backend.services.companion.understanding.observation import process_observation_post as process_observation_post
from backend.services.companion.understanding.observation import schedule_consolidation as schedule_consolidation
from backend.services.companion.understanding.observation import start_backfill_run as start_backfill_run
from backend.services.companion.understanding.observation import understanding_status_payload as understanding_status_payload
from backend.services.companion.understanding.hypothesis import apply_hypothesis_feedback as apply_hypothesis_feedback
from backend.services.companion.understanding.hypothesis import consolidate_hypotheses as consolidate_hypotheses
from backend.services.companion.understanding.hypothesis import submit_hypothesis_correction_to_queue as submit_hypothesis_correction_to_queue
from backend.services.companion.understanding.deep_chat import CORRECTION_RE as CORRECTION_RE
from backend.services.companion.understanding.deep_chat import DECISION_CUE_RE as DECISION_CUE_RE
from backend.services.companion.understanding.deep_chat import PAST_CUE_RE as PAST_CUE_RE
from backend.services.companion.understanding.deep_chat import _decision_context_text as _decision_context_text
from backend.services.companion.understanding.deep_chat import _prepare_conversation_summary as _prepare_conversation_summary
from backend.services.companion.understanding.deep_chat import _record_deep_usage as _record_deep_usage
from backend.services.companion.understanding.deep_chat import _source_from_evidence as _source_from_evidence
from backend.services.companion.understanding.deep_chat import build_assertion_and_hypothesis_context as build_assertion_and_hypothesis_context
from backend.services.companion.understanding.deep_chat import build_deep_chat_sections as build_deep_chat_sections
from backend.services.companion.understanding.deep_chat import extract_chat_correction as extract_chat_correction
from backend.services.companion.understanding.deep_chat import record_chat_correction as record_chat_correction
from backend.services.companion.understanding.deep_chat import run_deep_chat as run_deep_chat

__all__ = [
    'CORRECTION_RE',
    'DECISION_CUE_RE',
    'PAST_CUE_RE',
    'SOURCE_WEIGHTS',
    'STOP_BIGRAMS',
    'UnderstandingScopeError',
    'apply_hypothesis_feedback',
    'backfill_candidates_page',
    'build_assertion_and_hypothesis_context',
    'build_deep_chat_sections',
    'consolidate_hypotheses',
    'extract_chat_correction',
    'get_longterm_post',
    'process_backfill_batch',
    'process_observation_post',
    'record_chat_correction',
    'retrieve_evidence_candidates',
    'run_deep_chat',
    'schedule_consolidation',
    'start_backfill_run',
    'submit_hypothesis_correction_to_queue',
    'understanding_status_payload',
]
