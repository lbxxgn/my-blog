"""深度理解引擎的数据访问：只写新证据层，不覆盖原始文章和旧记忆。 - common"""

import json


OBSERVATION_KINDS = {
    'explicit_value', 'event', 'trigger', 'decision_reason', 'change', 'state',
}


SOURCE_CLASSES = {'self_reflection', 'life_event', 'opinion', 'mixed', 'technical', 'quote_repost', 'noise'}


ASSERTION_KINDS = {'statement', 'correction', 'boundary', 'state'}


ASSERTION_SOURCES = {'feedback', 'chat', 'post_chat', 'confirmed_memory', 'question', 'manual'}


HYPOTHESIS_STATUSES = {'candidate', 'supported', 'confirmed', 'contested', 'outdated', 'rejected'}


HYPOTHESIS_HORIZONS = {'long_term', 'stage', 'current'}


BASIS_KINDS = {'explicit', 'inferred'}


HYPOTHESIS_KINDS = {'pattern', 'loop', 'chapter'}


EVIDENCE_POLARITIES = {'support', 'counter', 'context', 'exception'}


LOOP_FIELDS = (
    'trigger', 'interpretation', 'impulse_action',
    'short_term_benefit', 'long_term_cost', 'protection_intent',
)


def _clean_loop(value):
    if isinstance(value, str):
        try:
            value = json.loads(value or '{}')
        except ValueError:
            value = {}
    if not isinstance(value, dict):
        return {}
    return {
        key: _clean(value.get(key), 240)
        for key in LOOP_FIELDS if _clean(value.get(key), 240)
    }


def _clean(value, max_length=2000):
    return ' '.join(str(value or '').split()).strip()[:max_length]
