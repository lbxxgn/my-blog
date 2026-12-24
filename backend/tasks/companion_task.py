"""日常记录保存后的深度观察入队；保留旧任务兼容处理。"""

import logging

logger = logging.getLogger(__name__)


def enqueue_companion_analysis(post_id, user_id=None):
    try:
        from backend.models import get_db_context, get_companion_settings, build_companion_scope
        settings = get_companion_settings(user_id or 0) if user_id else None
        with get_db_context() as conn:
            row = conn.execute(
                'SELECT author_id FROM posts WHERE id = ?', (post_id,),
            ).fetchone()
        if not row:
            return None
        user_id = user_id or row['author_id']
        if not user_id or user_id != row['author_id']:
            return None
        settings = get_companion_settings(user_id)
        if not settings['enabled']:
            return None
        conditions, params = build_companion_scope(user_id, settings, longterm=True, prefix='p.')
        conditions.extend(['p.id = ?', 'p.author_id = ?'])
        params.extend([post_id, user_id])
        with get_db_context() as conn:
            allowed = conn.execute(
                f"SELECT 1 FROM posts p WHERE {' AND '.join(conditions)}", params,
            ).fetchone()
        if not allowed:
            return None
        from backend.services.task_queue import enqueue
        return enqueue(
            'companion_observe',
            {'user_id': user_id, 'post_id': post_id},
            dedupe_key=f'companion-observe:{user_id}:{post_id}',
        )
    except Exception as exc:
        logger.warning('伴侣深度观察任务入队失败: post=%s error=%s', post_id, exc)
        return None


def process_companion_analysis(user_id, post_id):
    """仅处理升级前已经入队的旧版提取任务；新自动任务走 companion_observe。"""
    from backend.services.companion import CompanionContentError, analyze_post
    try:
        return analyze_post(user_id, post_id)
    except CompanionContentError:
        return {'success': True, 'skipped': True, 'created': 0}
