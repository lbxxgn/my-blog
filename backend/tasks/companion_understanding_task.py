"""深度理解引擎的后台任务执行。"""


def process_observation_task(user_id, post_id):
    from backend.services.companion.understanding import process_observation_post
    from backend.services.companion.understanding import UnderstandingScopeError
    try:
        return process_observation_post(user_id, post_id)
    except UnderstandingScopeError:
        return {'success': True, 'skipped': True}


def process_consolidation_task(user_id):
    from backend.services.companion.understanding import consolidate_hypotheses
    from backend.services.companion.understanding import UnderstandingScopeError
    from backend.services.companion.profile import request_profile_update
    from backend.services.companion.profile import expedite_profile_task
    try:
        result = consolidate_hypotheses(user_id)
    except UnderstandingScopeError:
        return {'success': True, 'skipped': True}
    try:
        _profile, _requested = request_profile_update(user_id)
        expedite_profile_task(user_id)
    except Exception:
        pass
    return result


def process_backfill_batch_task(run_id, attempts=1, max_attempts=3):
    from backend.models import update_companion_understanding_run
    from backend.services.companion.understanding import process_backfill_batch
    try:
        return process_backfill_batch(run_id)
    except Exception as exc:
        updates = {'error': str(exc)[:500]}
        if attempts >= max_attempts:
            updates['status'] = 'failed'
        update_companion_understanding_run(run_id, updates)
        raise


def process_proactive_task(user_id):
    from backend.services.companion.living import run_proactive_check
    return run_proactive_check(user_id)
