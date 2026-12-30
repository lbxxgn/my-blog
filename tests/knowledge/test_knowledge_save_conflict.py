"""P1-8 回归：知识库正式保存乐观版本校验与按设备草稿清理。"""
import threading

from backend.models import (
    create_kb_category,
    create_knowledge_doc,
    get_db_context,
    get_knowledge_doc,
    save_draft,
)


def _setup_doc(test_user, title='初始文档'):
    cat_id = create_kb_category('P1-8 并发测试目录')
    doc_id = create_knowledge_doc(
        title=title,
        content='# 初始正文',
        category_id=cat_id,
        author_id=test_user['id'],
        is_published=True,
    )
    doc = get_knowledge_doc(doc_id)
    return cat_id, doc_id, doc['updated_at']


def _session_login(client, user):
    with client.session_transaction() as sess:
        sess['user_id'] = user['id']
        sess['username'] = user['username']
        sess['role'] = user.get('role', 'author')


def _draft_tokens(user_id, doc_id):
    with get_db_context() as conn:
        rows = conn.execute(
            'SELECT device_token FROM drafts WHERE user_id = ? AND post_id = ? ORDER BY device_token',
            (user_id, doc_id),
        ).fetchall()
    return sorted(r['device_token'] for r in rows)


def test_save_cleans_only_own_device_draft_and_preserves_other_drafts(client, test_user, temp_db):
    cat_id, doc_id, base_ts = _setup_doc(test_user)
    uid = test_user['id']
    # 两个设备各自有自动保存草稿
    save_draft(uid, doc_id, 'A', '设备A的草稿', category_id=cat_id, device_token='device-A')
    save_draft(uid, doc_id, 'B', '设备B的草稿', category_id=cat_id, device_token='device-B')
    assert _draft_tokens(uid, doc_id) == ['device-A', 'device-B']

    _session_login(client, test_user)
    resp = client.post(f'/knowledge/doc/{doc_id}/edit', data={
        'title': '设备A正式保存',
        'content': '设备A的正式正文',
        'category_id': str(cat_id),
        'base_updated_at': base_ts,
        'device_token': 'device-A',
    }, headers={'Accept': 'application/json'})

    assert resp.status_code == 200, resp.get_data(as_text=True)
    body = resp.get_json()
    assert body['success'] is True and body.get('updated_at')

    # 只有设备 A 的草稿被清理，设备 B 的草稿完整保留（后续冲突检测仍有效）
    assert _draft_tokens(uid, doc_id) == ['device-B']


def test_stale_base_version_returns_409_and_does_not_overwrite(client, test_user, temp_db):
    cat_id, doc_id, base_ts = _setup_doc(test_user)
    _session_login(client, test_user)

    # 标签页 A 先正式保存成功
    r_a = client.post(f'/knowledge/doc/{doc_id}/edit', data={
        'title': 'A的标题',
        'content': 'A保存的正文',
        'category_id': str(cat_id),
        'base_updated_at': base_ts,
        'device_token': 'tab-A',
    }, headers={'Accept': 'application/json'})
    assert r_a.status_code == 200

    # 标签页 B 仍持旧 base_updated_at，直接点保存 -> 409，不覆盖 A
    r_b = client.post(f'/knowledge/doc/{doc_id}/edit', data={
        'title': 'B的旧版标题',
        'content': 'B试图覆盖的内容',
        'category_id': str(cat_id),
        'base_updated_at': base_ts,
        'device_token': 'tab-B',
    }, headers={'Accept': 'application/json'})

    assert r_b.status_code == 409
    body = r_b.get_json()
    assert body['success'] is False and body['conflict'] is True
    assert body['latest_doc']['content'] == 'A保存的正文'
    assert body['latest_doc']['title'] == 'A的标题'
    assert body['latest_doc']['updated_at']

    current = get_knowledge_doc(doc_id)
    assert current['content'] == 'A保存的正文'
    assert current['title'] == 'A的标题'


def test_conflict_force_overwrite_succeeds(client, test_user, temp_db):
    cat_id, doc_id, base_ts = _setup_doc(test_user)
    _session_login(client, test_user)

    r_a = client.post(f'/knowledge/doc/{doc_id}/edit', data={
        'title': 'A', 'content': 'A内容', 'category_id': str(cat_id),
        'base_updated_at': base_ts, 'device_token': 'tab-A',
    }, headers={'Accept': 'application/json'})
    assert r_a.status_code == 200

    r_force = client.post(f'/knowledge/doc/{doc_id}/edit', data={
        'title': 'B确认覆盖', 'content': 'B确认后的内容', 'category_id': str(cat_id),
        'base_updated_at': base_ts, 'device_token': 'tab-B', 'force': '1',
    }, headers={'Accept': 'application/json'})
    assert r_force.status_code == 200
    assert get_knowledge_doc(doc_id)['content'] == 'B确认后的内容'


def test_legacy_save_without_version_fields_still_works(client, test_user, temp_db):
    cat_id, doc_id, _ = _setup_doc(test_user)
    _session_login(client, test_user)
    save_draft(test_user['id'], doc_id, 'T', '旧草稿', category_id=cat_id, device_token='old-tab')

    resp = client.post(f'/knowledge/doc/{doc_id}/edit', data={
        'title': '普通表单保存', 'content': '普通正文', 'category_id': str(cat_id),
    }, headers={'X-Requested-With': 'XMLHttpRequest'})
    assert resp.status_code == 200
    assert resp.get_json()['success'] is True
    assert get_knowledge_doc(doc_id)['content'] == '普通正文'
    # 未提供 device_token 时保持旧的清理行为（单用户传统表单提交）
    assert _draft_tokens(test_user['id'], doc_id) == []


def test_concurrent_saves_with_same_base_exactly_one_wins(app_with_aliases, test_user, temp_db):
    """真实双线程同时提交同一 base_updated_at：CAS 保证恰好一个 200、另一个 409。"""
    cat_id, doc_id, base_ts = _setup_doc(test_user)
    barrier = threading.Barrier(2)
    results = []

    def worker(tag):
        c = app_with_aliases.test_client()
        with c.session_transaction() as sess:
            sess['user_id'] = test_user['id']
            sess['username'] = test_user['username']
            sess['role'] = test_user.get('role', 'author')
        barrier.wait(timeout=10)
        r = c.post(f'/knowledge/doc/{doc_id}/edit', data={
            'title': f'并发{tag}', 'content': f'并发内容{tag}', 'category_id': str(cat_id),
            'base_updated_at': base_ts, 'device_token': f'conc-{tag}',
        }, headers={'Accept': 'application/json'})
        results.append((tag, r.status_code, r.get_json()))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=20)

    statuses = sorted(r[1] for r in results)
    assert statuses == [200, 409], results
    winner = [r for r in results if r[1] == 200][0]
    assert get_knowledge_doc(doc_id)['content'] == f'并发内容{winner[0]}'
