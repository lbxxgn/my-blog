"""浏览器扩展采集直接进知识库默认分类的契约测试（替代旧卡片 API）。"""
import importlib
import sqlite3

import pytest

from backend.models import generate_api_key, get_category_by_name, get_post_by_id, get_post_tags
from backend.models.knowledge import (
    EXTENSION_CATEGORY_NAME,
)

pytestmark = pytest.mark.integration


def _key(user_id):
    return {'X-API-Key': generate_api_key(user_id)}


class TestExtensionCaptureToKnowledgeBase:

    def test_default_capture_lands_in_kb_default_category(self, client, test_user):
        headers = _key(test_user['id'])
        r = client.post('/knowledge_base/api/plugin/submit', json={
            'title': '一篇关于架构的文章',
            'content': '第一段外部摘录。\n\n第二段外部摘录。',
            'source_url': 'https://example.com/post/123#section-2',
            'tags': ['架构', '收藏'],
            'remark': '这段观点值得引用',
        }, headers=headers)
        assert r.status_code == 200
        body = r.get_json()
        assert body['success'] is True
        assert body['type'] == 'knowledge' and body['content_kind'] == 'knowledge'
        assert body['created'] is True and body['merged'] is False
        assert body['category_name'] == EXTENSION_CATEGORY_NAME
        assert body['url'] == f"/knowledge/doc/{body['doc_id']}"

        doc = get_post_by_id(body['doc_id'])
        assert doc['post_type'] == 'knowledge' and doc['type'] == 'post'
        assert doc['content_kind'] == 'knowledge'
        assert doc['is_published'] == 1
        assert doc['content_format'] == 'markdown'
        assert doc['source_url'] == 'https://example.com/post/123'  # 去掉 #锚点
        assert 'Source:' not in doc['content']  # 不再拼 Source 首段
        assert '**我的备注**：这段观点值得引用' in doc['content']

        # tags 写入正式标签体系
        assert {t['name'] for t in get_post_tags(doc['id'])} == {'架构', '收藏'}

        # 分类属于知识库空间且侧栏树能列出该文档
        from backend.models.knowledge import get_knowledge_docs_for_tree
        tree_docs = get_knowledge_docs_for_tree(viewer_id=test_user['id'], viewer_role='author')
        assert doc['category_id'] in tree_docs
        assert any(d['id'] == doc['id'] for d in tree_docs[doc['category_id']])

        # 知识库文档页可正常打开且显示原文链接，/post/<id> 302 归一
        page = client.get(body['url'])
        assert page.status_code == 302  # 未登录跳登录
        client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})
        r_post = client.get(f"/post/{doc['id']}")
        assert r_post.status_code == 302 and f"/knowledge/doc/{doc['id']}" in r_post.headers['Location']
        r_doc = client.get(body['url'])
        assert r_doc.status_code == 200
        assert 'https://example.com/post/123' in r_doc.get_data(as_text=True)

    def test_same_url_merges_across_hashes_and_follows_moved_doc(self, client, test_user, temp_db):
        headers = _key(test_user['id'])
        r1 = client.post('/knowledge_base/api/plugin/submit', json={
            'title': '长文网页', 'content': '第一段划词内容，长度足够识别。',
            'source_url': 'https://example.com/article#part1', 'tags': ['A'],
        }, headers=headers).get_json()
        doc_id = r1['doc_id']

        # 同 URL 不同锚点 + 新增标签 -> 追加到同一篇
        r2 = client.post('/knowledge_base/api/plugin/submit', json={
            'title': '长文网页（不同标题也不新建）', 'content': '第二段完全不同的划词内容。',
            'source_url': 'https://example.com/article/#part2', 'tags': ['B'],
        }, headers=headers).get_json()
        assert r2['created'] is False and r2['merged'] is True and r2['doc_id'] == doc_id
        doc = get_post_by_id(doc_id)
        assert doc['title'] == '长文网页'  # 不覆盖原标题
        assert '第一段划词内容' in doc['content'] and '第二段完全不同的划词内容' in doc['content']
        assert {t['name'] for t in get_post_tags(doc_id)} == {'A', 'B'}

        # 重复相同选段幂等，不重复追加
        r3 = client.post('/knowledge_base/api/plugin/submit', json={
            'title': '长文网页', 'content': '第二段完全不同的划词内容。',
            'source_url': 'https://example.com/article#again',
        }, headers=headers).get_json()
        assert r3['merged'] is False and r3['created'] is False
        assert get_post_by_id(doc_id)['content'].count('第二段完全不同的划词内容') == 1

        # 用户手动把文档移到另一个知识库目录后，再采集同 URL 仍追加到移动后的文档
        from backend.models.knowledge import create_kb_category
        from backend.models.db import get_db_context as conn_ctx
        target_cat = create_kb_category('已归档技术资料', space='knowledge')
        with conn_ctx() as conn:
            conn.execute('UPDATE posts SET category_id = ? WHERE id = ?', (target_cat, doc_id))
            conn.commit()
        r4 = client.post('/knowledge_base/api/plugin/submit', json={
            'title': '长文网页', 'content': '移动归档后的第三段新摘录。',
            'source_url': 'https://example.com/article',
        }, headers=headers).get_json()
        assert r4['doc_id'] == doc_id and r4['merged'] is True
        assert r4['category_id'] == target_cat  # 不拉回默认目录
        assert get_post_by_id(doc_id)['category_id'] == target_cat

    def test_legacy_create_as_post_param_ignored_safely_and_recent_contract(self, client, test_user):
        headers = _key(test_user['id'])
        r = client.post('/api/plugin/submit', json={
            'title': '旧参数兼容测试', 'content': '即使传了 create_as_post=true 也只进知识库。',
            'source_url': 'https://blog.example.com/p/9', 'create_as_post': True,
        }, headers=headers)
        assert r.status_code == 200
        body = r.get_json()
        assert body['type'] == 'knowledge' and 'deprecated' in body
        doc = get_post_by_id(body['doc_id'])
        assert doc['post_type'] == 'knowledge' and doc['type'] == 'post'

        recent = client.get('/api/plugin/recent?limit=5', headers=headers).get_json()
        assert recent['success'] is True
        assert recent['items'] == recent['cards']
        assert any(it['id'] == body['doc_id'] for it in recent['items'])
        item = next(it for it in recent['items'] if it['id'] == body['doc_id'])
        assert item['url'] == f"/knowledge/doc/{body['doc_id']}"

    def test_other_kb_category_must_be_knowledge_space(self, client, test_user):
        headers = _key(test_user['id'])
        r = client.post('/knowledge_base/api/plugin/submit', json={
            'content': '测试内容', 'category_id': 999999,
        }, headers=headers)
        assert r.status_code == 400

    def test_retired_card_and_annotation_endpoints_return_404(self, client, test_user):
        client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})
        headers = _key(test_user['id'])
        assert client.get('/knowledge_base/api/cards').status_code == 404
        assert client.post('/api/cards', json={'content': 'x'}).status_code == 404
        assert client.post('/knowledge_base/api/cards/merge', json={}).status_code == 404
        assert client.post('/api/plugin/sync-annotations', json={'url': 'https://x.com', 'annotations': [{'text': 'a'}]}, headers=headers).status_code == 404
        assert client.get('/api/plugin/annotations?url=https://x.com', headers=headers).status_code == 404
        assert client.post('/api/card/1/convert-to-post').status_code == 404

    def test_legacy_quick_note_post_redirects_to_notes_not_kb(self, client, test_user):
        client.post('/login', data={'username': test_user['username'], 'password': test_user['password']})
        r = client.post('/knowledge_base/quick-note', json={'title': '', 'content': '旧入口写一条随记测试内容'})
        assert r.status_code == 200
        body = r.get_json()
        assert body['success'] is True and body['type'] == 'note'
        doc = get_post_by_id(body['post_id'])
        assert doc['type'] == 'note' and doc['post_type'] == 'blog' and doc['access_level'] == 'private'
        # 不再自动建「快速记事」分类
        assert get_category_by_name('快速记事') is None


def test_extension_category_avoids_blog_same_name_and_survives_rename(temp_db, monkeypatch):
    from backend.models.knowledge import EXTENSION_CATEGORY_SLUG, get_or_create_extension_category
    monkeypatch.setattr('backend.config.DATABASE_URL', f'sqlite:///{temp_db}')
    import backend.config as config
    importlib.reload(config)
    monkeypatch.setattr(config, 'DATABASE_URL', f'sqlite:///{temp_db}')

    from backend.models.categories import create_category
    # 清掉迁移预建的同名分类，模拟老库博客空间先占了同名分类的场景
    conn = sqlite3.connect(temp_db)
    conn.execute("DELETE FROM categories WHERE slug = ?", (EXTENSION_CATEGORY_SLUG,))
    conn.execute("DELETE FROM site_settings WHERE key = 'kb_extension_category_id'")
    conn.commit()
    conn.close()

    blog_cat_id = create_category(EXTENSION_CATEGORY_NAME)
    assert blog_cat_id is not None

    cat = get_or_create_extension_category()
    assert cat['space'] == 'knowledge'
    assert cat['id'] != blog_cat_id
    assert cat['slug'] == EXTENSION_CATEGORY_SLUG

    # 改名后仍按 slug 找回同一分类
    conn = sqlite3.connect(temp_db)
    conn.execute("UPDATE categories SET name = '我改名的收藏夹' WHERE id = ?", (cat['id'],))
    conn.commit()
    conn.close()

    again = get_or_create_extension_category()
    assert again['id'] == cat['id'] and again['name'] == '我改名的收藏夹'
