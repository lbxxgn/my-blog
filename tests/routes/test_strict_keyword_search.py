"""修复移动端/网页关键词搜索混入不含关键词页面的问题（strict_keyword 模式）。"""

from backend.models import create_post


def _plain(html):
    return html.replace('<mark>', '').replace('</mark>', '')


def test_blog_search_excludes_vector_only_and_partial_bigram_noise(client, test_user, monkeypatch):
    uid = test_user['id']
    exact_id = create_post('高山植物绿绒蒿观察', '<p>在高原看到绿绒蒿开花。</p>', True, None, uid)
    create_post('绿绒配色手帐', '<p>今天调了一种绿色（不含完整关键词）。</p>', True, None, uid)
    noise_id = create_post('厨房烘焙日记', '<p>周末烤了面包和饼干。</p>', True, None, uid)
    # 噪声标题不含“绿绒”，单独确保也不会被任何检索召回进来
    with __import__('backend.models', fromlist=['get_db_context']).get_db_context() as conn:
        conn.execute('UPDATE posts SET title = ? WHERE id = ?', ('厨房烘焙日常记录', noise_id))

    import backend.services.agent.search as search_mod
    monkeypatch.setattr(search_mod, '_vector_search_refs',
                        lambda *a, **kw: [('post', noise_id)])

    # 直接测严格检索函数：只返回真实含关键词的
    strict_hits, _ = search_mod.search_page(uid, '绿绒蒿', scopes=['blog'], limit=20, strict_keyword=True)
    ids = [it['id'] for it in strict_hits]
    assert exact_id in ids
    assert noise_id not in ids

    # 网页 /search 默认关键词模式
    resp = client.get('/search?q=绿绒蒿')
    assert resp.status_code == 200
    html = _plain(resp.get_data(as_text=True))
    assert '高山植物绿绒蒿观察' in html
    assert '厨房烘焙日常记录' not in html
    assert '绿绒配色手帐' not in html  # 只含“绿绒”二字，不含关键词“绿绒蒿”


def test_unified_search_and_command_palette_strict_match(client, test_user, monkeypatch):
    uid = test_user['id']
    both_id = create_post('火星咖啡计划', '<p>在火星模拟基地喝咖啡的设想。</p>', True, None, uid)
    only_mars_id = create_post('火星移民畅想', '<p>讨论去火星生活的成本。</p>', True, None, uid)
    noise_id = create_post('办公室装修记录', '<p>换了新的窗帘与办公桌。</p>', True, None, uid)

    import backend.services.agent.search as search_mod
    monkeypatch.setattr(search_mod, '_vector_search_refs', lambda *a, **kw: [('post', noise_id)])

    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = test_user['username']
    resp = client.get('/api/search/all?q=火星咖啡')
    assert resp.status_code == 200
    ids = [p['id'] for p in resp.get_json()['posts']]
    assert ids == [both_id]

    # 多关键词分段查询：两个词都出现才命中
    resp2 = client.get('/api/search/all?q=火星 咖啡')
    ids2 = [p['id'] for p in resp2.get_json()['posts']]
    assert ids2 == [both_id]

    # 只输入“火星”时：含“火星”的两篇命中，装修记录即使向量相似也不混入
    resp3 = client.get('/api/search/all?q=火星')
    ids3 = {p['id'] for p in resp3.get_json()['posts']}
    assert ids3 == {both_id, only_mars_id}


def test_agent_search_records_keeps_semantic_recall_by_default(test_user, monkeypatch):
    uid = test_user['id']
    unrelated_id = create_post('完全不同主题的烘焙', '<p>戚风蛋糕配方。</p>', True, None, uid)
    import backend.services.agent.search as search_mod
    monkeypatch.setattr(search_mod, '_vector_search_refs', lambda *a, **kw: [('post', unrelated_id)])

    # 智能体检索默认仍是混合语义召回（strict_keyword 默认 False）
    recs = search_mod.search_records(uid, '火星旅行攻略', scopes=['blog'], limit=5)
    assert any(it['id'] == unrelated_id for it in recs)

    # strict_keyword=True 时不混入纯向量条目
    strict_recs = search_mod.search_records(uid, '火星旅行攻略', scopes=['blog'], limit=5, strict_keyword=True)
    assert all(it['id'] != unrelated_id for it in strict_recs)


def test_search_pagination_total_counts_only_real_matches(client, test_user):
    uid = test_user['id']
    for i in range(25):
        create_post(f'咖啡日记第{i}篇', '<p>今天手冲了一杯咖啡。</p>', True, None, uid)
    for i in range(5):
        create_post(f'无关茶文章{i}', '<p>今天泡了绿茶。</p>', True, None, uid)

    import re

    r1_resp = client.get('/search?q=咖啡&per_page=20&page=1')
    r2_resp = client.get('/search?q=咖啡&per_page=20&page=2')
    r3_resp = client.get('/search?q=咖啡&per_page=20&page=3')
    assert r1_resp.status_code == r2_resp.status_code == r3_resp.status_code == 200

    r1 = _plain(r1_resp.get_data(as_text=True))
    r2 = _plain(r2_resp.get_data(as_text=True))
    r3 = _plain(r3_resp.get_data(as_text=True))
    assert '共 25 篇' in r1 or '· 25 条结果' in r1

    # 同秒创建时间戳相同，排序打平时不能假定标题编号顺序；验证分页不变量：
    # 第 1 页 20 条、第 2 页剩余 5 条、两页不重复、合集恰好是全部命中、越界页为空。
    titles1 = set(re.findall(r'咖啡日记第\d+篇', r1))
    titles2 = set(re.findall(r'咖啡日记第\d+篇', r2))
    titles3 = set(re.findall(r'咖啡日记第\d+篇', r3))
    expected = {f'咖啡日记第{i}篇' for i in range(25)}
    assert len(titles1) == 20
    assert len(titles2) == 5
    assert titles1.isdisjoint(titles2)
    assert titles1 | titles2 == expected
    assert not titles3
    assert '无关茶文章' not in r1 and '无关茶文章' not in r2 and '无关茶文章' not in r3


def test_strict_keyword_exact_phrase_not_crowded_out_by_bigram_noise(client, test_user):
    from datetime import datetime, timedelta
    from backend.models.db import get_db_context

    uid = test_user['id']
    old_exact = create_post('绿绒蒿高原记录', '<p>雪线附近发现绿绒蒿。</p>', True, None, uid)
    old_str = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d %H:%M:%S')
    recent_str = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
    with get_db_context() as conn:
        conn.execute('UPDATE posts SET created_at = ? WHERE id = ?', (old_str, old_exact))
        for i in range(150):
            conn.execute(
                "INSERT INTO posts (title, content, is_published, author_id, post_type, type, access_level, created_at) "
                "VALUES (?, ?, 1, ?, 'blog', 'post', 'public', ?)",
                (f'绿绒配色方案{i}', f'<p>只含绿绒二字，不含完整词{i}。</p>', uid, recent_str),
            )

    from backend.services.agent.search import search_page
    ids = [it['id'] for it in search_page(
        uid, '绿绒蒿', scopes=['blog'], limit=20, strict_keyword=True
    )[0]]
    assert old_exact in ids
    for it_id in ids:
        assert it_id == old_exact


def test_strict_keyword_single_cjk_char_search(client, test_user):
    uid = test_user['id']
    cat_id = create_post('阳台上的猫', '<p>今天猫在晒太阳。</p>', True, None, uid)
    create_post('咖啡烘焙记录', '<p>手冲咖啡豆。</p>', True, None, uid)

    import backend.services.agent.search as search_mod
    items, total = search_mod.search_page(uid, '猫', scopes=['blog'], limit=20, strict_keyword=True)
    ids = {it['id'] for it in items}
    assert cat_id in ids
    assert total >= 1
    assert all('猫' in (it['title'] + (it.get('snippet') or '')) for it in items)


def test_mobile_my_posts_pagination_pages_and_has_more(client, test_user):
    uid = test_user['id']
    for i in range(23):
        create_post(f'分页文章{i:02d}', f'<p>第 {i} 篇内容</p>', True, None, uid)
    with client.session_transaction() as sess:
        sess['user_id'] = uid
        sess['username'] = test_user['username']

    p1 = client.get('/mobile/my-posts?tab=published&page=1').get_json()
    p2 = client.get('/mobile/my-posts?tab=published&page=2').get_json()
    p3 = client.get('/mobile/my-posts?tab=published&page=3').get_json()
    pneg = client.get('/mobile/my-posts?tab=published&page=-2').get_json()

    assert len(p1['posts']) == 10 and p1['has_more'] is True and p1['total'] >= 23
    assert len(p2['posts']) == 10 and p2['has_more'] is True
    assert p3['has_more'] is False
    ids_p12 = {p['id'] for p in p1['posts'] + p2['posts']}
    assert len(ids_p12) == 20  # 两页不重复
    assert len(pneg['posts']) == 10  # 负数页被夹到第 1 页而不是从末尾切片
