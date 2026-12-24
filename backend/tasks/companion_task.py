"""日常记录保存后的伴侣记忆提取任务。"""

import logging

logger = logging.getLogger(__name__)


def enqueue_companion_analysis(post_id, user_id=None):
    try:
        from backend.models import get_db_context, get_companion_settings
        with get_db_context() as conn:
            row = conn.execute(
                '''
                SELECT author_id, post_type, type, access_level, is_published, deleted_at
                FROM posts WHERE id = ?
                ''',
                (post_id,),
            ).fetchone()
        if not row or row['post_type'] != 'blog' or row['type'] not in ('post', 'note'):
            return None
        if row['deleted_at'] is not None:
            return None
        user_id = user_id or row['author_id']
        if not user_id or user_id != row['author_id']:
            return None
        settings = get_companion_settings(user_id)
        if not settings['enabled']:
            return None
        if row['access_level'] != 'public' and not settings['include_private']:
            return None
        if not row['is_published'] and not settings['include_unpublished']:
            return None
        from backend.services.task_queue import enqueue
        return enqueue(
            'companion_extract',
            {'user_id': user_id, 'post_id': post_id},
            dedupe_key=f'companion:{user_id}:{post_id}',
        )
    except Exception as exc:
        logger.warning('伴侣记忆任务入队失败: post=%s error=%s', post_id, exc)
        return None


def process_companion_analysis(user_id, post_id):
    from backend.services.companion import CompanionContentError, analyze_post
    try:
        result = analyze_post(user_id, post_id)
    except CompanionContentError:
        return {'success': True, 'skipped': True, 'created': 0}

    if not result.get('skipped'):
        try:
            from backend.models import request_companion_profile
            from backend.services.task_queue import enqueue
            _profile, requested = request_companion_profile(user_id)
            if requested:
                enqueue(
                    'companion_profile',
                    {'user_id': user_id},
                    dedupe_key=f'companion-profile:{user_id}',
                    delay_seconds=60,
                )
        except Exception as exc:
            logger.warning('伴侣画像更新任务入队失败: user=%s error=%s', user_id, exc)
    return result
