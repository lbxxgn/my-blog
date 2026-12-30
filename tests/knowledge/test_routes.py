"""知识库浏览与管理路由测试。

覆盖目录树、文档详情/搜索、目录增删改、文档创建/编辑/转博客/删除、
批量移动与拖拽排序的权限和边界。
"""

from backend.models import (
    create_kb_category,
    create_knowledge_doc,
    get_category_by_id,
    get_knowledge_doc,
    get_post_tags,
)


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


def _category(name, parent_id=None):
    return create_kb_category(name, parent_id=parent_id)


def _doc(category_id, author_id, title='Doc', published=True, content='# 内容\n\n正文'):
    return create_knowledge_doc(
        title=title,
        content=content,
        category_id=category_id,
        author_id=author_id,
        is_published=published,
    )


class TestBrowsing:

    def test_index_requires_login(self, client):
        response = client.get('/knowledge/')

        assert response.status_code == 302
        assert '/login' in response.headers['Location']

    def test_index_renders_recent_docs(self, client, test_admin_user, temp_db):
        category_id = _category('Index Cat')
        _doc(category_id, test_admin_user['id'], title='Recent Knowledge Doc')
        _login(client, test_admin_user)

        page = client.get('/knowledge/').get_data(as_text=True)

        assert 'Recent Knowledge Doc' in page

    def test_category_page_renders_documents(self, client, test_admin_user, temp_db):
        category_id = _category('Visible Cat')
        _doc(category_id, test_admin_user['id'], title='Categorized Doc')
        _login(client, test_admin_user)

        page = client.get(f'/knowledge/category/{category_id}').get_data(as_text=True)

        assert 'Categorized Doc' in page

    def test_blog_category_is_not_visible_in_knowledge(self, client, test_admin_user, temp_db):
        from backend.models import create_category
        blog_category = create_category('Blog Only Cat')
        _login(client, test_admin_user)

        response = client.get(f'/knowledge/category/{blog_category}')

        assert response.status_code == 404

    def test_unknown_category_returns_404(self, client, test_admin_user):
        _login(client, test_admin_user)

        assert client.get('/knowledge/category/99999').status_code == 404

    def test_published_doc_is_rendered(self, client, test_admin_user, temp_db):
        category_id = _category('Doc Cat')
        doc_id = _doc(category_id, test_admin_user['id'], title='Rendered Doc')
        _login(client, test_admin_user)

        page = client.get(f'/knowledge/doc/{doc_id}').get_data(as_text=True)

        assert 'Rendered Doc' in page

    def test_other_authors_draft_is_hidden(self, client, test_user, test_admin_user, temp_db):
        category_id = _category('Draft Cat')
        doc_id = _doc(category_id, test_admin_user['id'], published=False)
        _login(client, test_user)

        assert client.get(f'/knowledge/doc/{doc_id}').status_code == 404

    def test_owner_can_see_own_draft(self, client, test_user, temp_db):
        category_id = _category('Own Draft Cat')
        doc_id = _doc(category_id, test_user['id'], title='My Draft', published=False)
        _login(client, test_user)

        page = client.get(f'/knowledge/doc/{doc_id}').get_data(as_text=True)

        assert 'My Draft' in page

    def test_missing_doc_returns_404(self, client, test_admin_user):
        _login(client, test_admin_user)

        assert client.get('/knowledge/doc/99999').status_code == 404

    def test_search_without_query_renders_empty_state(self, client, test_admin_user):
        _login(client, test_admin_user)

        response = client.get('/knowledge/search')

        assert response.status_code == 200

    def test_search_highlights_matches(self, client, test_admin_user, temp_db):
        category_id = _category('Search Cat')
        _doc(category_id, test_admin_user['id'],
             title='Searchable', content='这里有一个独特的检索词 needleword 在正文里')
        _login(client, test_admin_user)

        page = client.get('/knowledge/search?q=needleword').get_data(as_text=True)

        assert 'needleword' in page

    def test_doc_page_back_link_restores_previous_listing(self, client, test_admin_user, temp_db):
        category_id = _category('Back Cat')
        doc_id = _doc(category_id, test_admin_user['id'], title='Back Link Doc')
        _login(client, test_admin_user)

        client.get('/knowledge/search?q=Back&category_id=%d&status=draft' % category_id)
        page = client.get(f'/knowledge/doc/{doc_id}').get_data(as_text=True)

        assert '返回列表' in page
        assert 'q=Back' in page
        assert 'category_id=%d' % category_id in page or 'category_id=' + str(category_id) in page

    def test_doc_page_ignores_external_back_param(self, client, test_admin_user, temp_db):
        category_id = _category('Back Cat 2')
        doc_id = _doc(category_id, test_admin_user['id'], title='Back Param Doc')
        _login(client, test_admin_user)

        page = client.get(f'/knowledge/doc/{doc_id}?back=https://evil.example/x').get_data(as_text=True)

        assert 'evil.example' not in page

    def test_all_documents_supports_uncategorized_scope(self, client, test_admin_user, temp_db):
        category_id = _category('Scoped Cat')
        _doc(category_id, test_admin_user['id'], title='Scoped Doc')
        _login(client, test_admin_user)

        response = client.get('/knowledge/documents?scope=uncategorized&per_page=999')

        assert response.status_code == 200


class TestCategoryManagement:

    def test_manager_can_create_category(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)

        response = client.post('/knowledge/category/new', data={'name': 'New KB Cat'})

        body = response.get_json()
        assert response.status_code == 200
        assert body['success'] is True
        assert get_category_by_id(body['id'])['name'] == 'New KB Cat'

    def test_create_with_parent(self, client, test_admin_user, temp_db):
        parent = _category('Parent Cat')
        _login(client, test_admin_user)

        body = client.post('/knowledge/category/new', data={
            'name': 'Child Cat', 'parent_id': parent,
        }).get_json()

        assert get_category_by_id(body['id'])['parent_id'] == parent

    def test_create_without_name_returns_400(self, client, test_admin_user):
        _login(client, test_admin_user)

        response = client.post('/knowledge/category/new', data={'name': '   '})

        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_duplicate_category_returns_400(self, client, test_admin_user, temp_db):
        _category('Dup KB Cat')
        _login(client, test_admin_user)

        response = client.post('/knowledge/category/new', data={'name': 'Dup KB Cat'})

        assert response.status_code == 400

    def test_author_cannot_create_category(self, client, test_user, temp_db):
        _login(client, test_user)

        response = client.post('/knowledge/category/new', data={'name': 'Nope'})

        assert response.status_code == 403

    def test_delete_empty_category(self, client, test_admin_user, temp_db):
        category_id = _category('Empty Cat')
        _login(client, test_admin_user)

        response = client.post(f'/knowledge/category/{category_id}/delete',
                               headers={'X-Requested-With': 'XMLHttpRequest'})

        assert response.get_json()['success'] is True
        assert get_category_by_id(category_id) is None

    def test_delete_category_with_docs_requires_target(self, client, test_admin_user, temp_db):
        category_id = _category('Busy Cat')
        _doc(category_id, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.post(f'/knowledge/category/{category_id}/delete')

        assert response.status_code == 302
        assert get_category_by_id(category_id) is not None

    def test_delete_category_rejects_invalid_target(self, client, test_admin_user, temp_db):
        category_id = _category('Invalid Target Cat')
        _doc(category_id, test_admin_user['id'])
        _login(client, test_admin_user)

        client.post(f'/knowledge/category/{category_id}/delete',
                    data={'target_category_id': 'not-a-number'})

        assert get_category_by_id(category_id) is not None

    def test_delete_category_moves_docs_to_target(self, client, test_admin_user, temp_db):
        source = _category('Move Source Cat')
        target = _category('Move Target Cat')
        doc_id = _doc(source, test_admin_user['id'])
        _login(client, test_admin_user)

        client.post(f'/knowledge/category/{source}/delete',
                    data={'target_category_id': target})

        assert get_category_by_id(source) is None
        assert get_knowledge_doc(doc_id)['category_id'] == target

    def test_delete_category_moves_docs_to_orphan(self, client, test_admin_user, temp_db):
        source = _category('Orphan Source Cat')
        doc_id = _doc(source, test_admin_user['id'])
        _login(client, test_admin_user)

        client.post(f'/knowledge/category/{source}/delete',
                    data={'target_category_id': '__orphan__'})

        assert get_knowledge_doc(doc_id)['category_id'] is None

    def test_author_cannot_delete_category(self, client, test_user, temp_db):
        category_id = _category('Protected Cat')
        _login(client, test_user)

        response = client.post(f'/knowledge/category/{category_id}/delete')

        assert response.status_code == 403
        assert get_category_by_id(category_id) is not None

    def test_rename_category_json(self, client, test_admin_user, temp_db):
        category_id = _category('Before Rename')
        _login(client, test_admin_user)

        body = client.post(f'/knowledge/category/{category_id}/rename',
                           data={'name': 'After Rename'},
                           headers={'X-Requested-With': 'XMLHttpRequest'}).get_json()

        assert body == {'success': True, 'name': 'After Rename'}
        assert get_category_by_id(category_id)['name'] == 'After Rename'

    def test_rename_without_name_returns_400(self, client, test_admin_user, temp_db):
        category_id = _category('Keep Name')
        _login(client, test_admin_user)

        response = client.post(f'/knowledge/category/{category_id}/rename', data={'name': ' '})

        assert response.status_code == 400
        assert get_category_by_id(category_id)['name'] == 'Keep Name'

    def test_rename_to_existing_name_returns_400(self, client, test_admin_user, temp_db):
        source = _category('Rename Source')
        _category('Rename Taken')
        _login(client, test_admin_user)

        response = client.post(f'/knowledge/category/{source}/rename', data={'name': 'Rename Taken'})

        assert response.status_code == 400
        assert get_category_by_id(source)['name'] == 'Rename Source'

    def test_author_cannot_rename_category(self, client, test_user, temp_db):
        category_id = _category('No Rename Cat')
        _login(client, test_user)

        response = client.post(f'/knowledge/category/{category_id}/rename', data={'name': 'Hacked'})

        assert response.status_code == 403


class TestDocumentManagement:

    def test_new_doc_json_creates_with_tags(self, client, test_admin_user, temp_db):
        category_id = _category('New Doc Cat')
        _login(client, test_admin_user)

        body = client.post('/knowledge/doc/new', data={
            'title': 'Created Doc',
            'content': 'hello',
            'category_id': category_id,
            'tags': 'alpha，beta,gamma',
        }, headers={'X-Requested-With': 'XMLHttpRequest'}).get_json()

        assert body['success'] is True
        doc = get_knowledge_doc(body['doc_id'])
        assert doc['title'] == 'Created Doc'
        assert {tag['name'] for tag in get_post_tags(body['doc_id'])} == {'alpha', 'beta', 'gamma'}

    def test_new_doc_without_title_returns_400_json(self, client, test_admin_user, temp_db):
        category_id = _category('Invalid Doc Cat')
        _login(client, test_admin_user)

        response = client.post('/knowledge/doc/new', data={
            'title': ' ', 'category_id': category_id,
        }, headers={'X-Requested-With': 'XMLHttpRequest'})

        assert response.status_code == 400

    def test_new_doc_without_title_renders_form(self, client, test_admin_user):
        _login(client, test_admin_user)

        response = client.post('/knowledge/doc/new', data={'title': '', 'category_id': ''})

        # 目前模板不回显 error，只重新渲染编辑器；此处锁定行为，避免回归成 500
        assert response.status_code == 200
        assert 'kb-editor-root' in response.get_data(as_text=True)

    def test_new_doc_form_renders(self, client, test_admin_user, temp_db):
        category_id = _category('Form Cat')
        _login(client, test_admin_user)

        response = client.get(f'/knowledge/doc/new?cat={category_id}')

        assert response.status_code == 200

    def test_new_doc_redirects_without_xhr(self, client, test_admin_user, temp_db):
        category_id = _category('Redirect Cat')
        _login(client, test_admin_user)

        response = client.post('/knowledge/doc/new', data={
            'title': 'Plain Doc', 'content': 'body', 'category_id': category_id,
        })

        assert response.status_code == 302
        assert '/knowledge/doc/' in response.headers['Location']

    def test_owner_can_update_doc(self, client, test_admin_user, temp_db):
        category_id = _category('Edit Cat')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_admin_user)

        body = client.post(f'/knowledge/doc/{doc_id}/edit', data={
            'title': 'Updated Title',
            'content': 'updated body',
            'category_id': category_id,
        }, headers={'X-Requested-With': 'XMLHttpRequest'}).get_json()

        assert body['success'] is True
        assert get_knowledge_doc(doc_id)['title'] == 'Updated Title'

    def test_update_without_title_returns_400_json(self, client, test_admin_user, temp_db):
        category_id = _category('Edit Invalid Cat')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.post(f'/knowledge/doc/{doc_id}/edit', data={
            'title': '', 'category_id': category_id,
        }, headers={'X-Requested-With': 'XMLHttpRequest'})

        assert response.status_code == 400

    def test_edit_form_renders_for_owner(self, client, test_user, temp_db):
        category_id = _category('Edit Form Cat')
        doc_id = _doc(category_id, test_user['id'], published=False)
        _login(client, test_user)

        assert client.get(f'/knowledge/doc/{doc_id}/edit').status_code == 200

    def test_other_author_cannot_edit(self, client, test_user, test_admin_user, temp_db):
        category_id = _category('Foreign Edit Cat')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_user)

        response = client.post(f'/knowledge/doc/{doc_id}/edit', data={
            'title': 'Hijack', 'category_id': category_id,
        })

        assert response.status_code == 403
        assert get_knowledge_doc(doc_id)['title'] == 'Doc'

    def test_missing_doc_edit_returns_404(self, client, test_admin_user):
        _login(client, test_admin_user)

        assert client.get('/knowledge/doc/99999/edit').status_code == 404

    def test_doc_to_blog_creates_draft_with_tags(self, client, test_admin_user, temp_db):
        from backend.models import set_post_tags
        category_id = _category('Convert Cat')
        doc_id = _doc(category_id, test_admin_user['id'], title='Convert Me')
        set_post_tags(doc_id, ['from-doc'])
        _login(client, test_admin_user)

        response = client.post(f'/knowledge/doc/{doc_id}/to-blog')

        assert response.status_code == 302
        assert '/admin/edit/' in response.headers['Location']
        from backend.models import get_blog_post_by_source_doc_id
        post = get_blog_post_by_source_doc_id(doc_id)
        assert post is not None
        assert post['post_type'] == 'blog'
        assert {tag['name'] for tag in get_post_tags(post['id'])} == {'from-doc'}

    def test_doc_to_blog_reuses_existing_draft(self, client, test_admin_user, temp_db):
        category_id = _category('Reconvert Cat')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_admin_user)

        first = client.post(f'/knowledge/doc/{doc_id}/to-blog')
        second = client.post(f'/knowledge/doc/{doc_id}/to-blog')

        from backend.models import get_blog_post_by_source_doc_id
        assert get_blog_post_by_source_doc_id(doc_id) is not None
        assert first.headers['Location'] == second.headers['Location']

    def test_other_author_cannot_convert_doc(self, client, test_user, test_admin_user, temp_db):
        category_id = _category('Foreign Convert Cat')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_user)

        assert client.post(f'/knowledge/doc/{doc_id}/to-blog').status_code == 403

    def test_delete_doc_soft_deletes(self, client, test_user, temp_db):
        category_id = _category('Delete Doc Cat')
        doc_id = _doc(category_id, test_user['id'])
        _login(client, test_user)

        response = client.post(f'/knowledge/doc/{doc_id}/delete')

        assert response.status_code == 302
        assert get_knowledge_doc(doc_id) is None

    def test_other_author_cannot_delete_doc(self, client, test_user, test_admin_user, temp_db):
        category_id = _category('Foreign Delete Cat')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_user)

        assert client.post(f'/knowledge/doc/{doc_id}/delete').status_code == 403
        assert get_knowledge_doc(doc_id) is not None

    def test_delete_missing_doc_returns_404(self, client, test_admin_user):
        _login(client, test_admin_user)

        assert client.post('/knowledge/doc/99999/delete').status_code == 404


class TestOrderingAndMoving:

    def test_author_can_reorder_own_doc(self, client, test_user, temp_db):
        category_id = _category('Order Cat')
        doc_id = _doc(category_id, test_user['id'])
        _login(client, test_user)

        response = client.post('/knowledge/reorder', json={
            'type': 'doc', 'id': doc_id, 'parent_id': category_id, 'sort_order': 5,
        })

        assert response.get_json()['success'] is True
        assert get_knowledge_doc(doc_id)['sort_order'] == 5

    def test_author_cannot_reorder_others_doc(self, client, test_user, test_admin_user, temp_db):
        category_id = _category('Foreign Order Cat')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_user)

        response = client.post('/knowledge/reorder', json={'type': 'doc', 'id': doc_id})

        assert response.status_code == 403

    def test_unknown_item_type_returns_400(self, client, test_admin_user):
        _login(client, test_admin_user)

        response = client.post('/knowledge/reorder', json={'type': 'mystery', 'id': 1})

        assert response.status_code == 400

    def test_invalid_id_returns_400(self, client, test_admin_user):
        _login(client, test_admin_user)

        response = client.post('/knowledge/reorder', json={'type': 'doc', 'id': 'abc'})

        assert response.status_code == 400

    def test_batch_move_accepts_comma_separated_ids(self, client, test_admin_user, temp_db):
        source = _category('Batch Source')
        target = _category('Batch Target')
        first = _doc(source, test_admin_user['id'])
        second = _doc(source, test_admin_user['id'])
        _login(client, test_admin_user)

        body = client.post('/knowledge/docs/move', json={
            'doc_ids': f'{first}, {second}',
            'category_id': target,
        }).get_json()

        assert body == {'success': True, 'moved': 2}
        assert get_knowledge_doc(first)['category_id'] == target
        assert get_knowledge_doc(second)['category_id'] == target

    def test_batch_move_skips_foreign_docs_and_bad_ids(self, client, test_user, test_admin_user, temp_db):
        source = _category('Batch Foreign Source')
        target = _category('Batch Foreign Target')
        own = _doc(source, test_user['id'])
        foreign = _doc(source, test_admin_user['id'])
        _login(client, test_user)

        body = client.post('/knowledge/docs/move', json={
            'doc_ids': [own, foreign, 'not-an-id'],
            'category_id': target,
        }).get_json()

        assert body == {'success': True, 'moved': 1}
        assert get_knowledge_doc(own)['category_id'] == target
        assert get_knowledge_doc(foreign)['category_id'] == source

    def test_batch_move_without_target_returns_400(self, client, test_admin_user, temp_db):
        category_id = _category('Batch No Target')
        doc_id = _doc(category_id, test_admin_user['id'])
        _login(client, test_admin_user)

        response = client.post('/knowledge/docs/move', json={'doc_ids': [doc_id]})

        assert response.status_code == 400

    def test_batch_move_with_no_effective_docs_returns_false(self, client, test_admin_user, temp_db):
        target = _category('Batch Empty Target')
        _login(client, test_admin_user)

        body = client.post('/knowledge/docs/move', json={
            'doc_ids': [999999], 'category_id': target,
        }).get_json()

        assert body == {'success': False, 'moved': 0}
