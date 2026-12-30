"""分类与标签管理的后台路由测试。"""

from backend.models import (
    create_category,
    create_post,
    create_tag,
    get_all_tags,
    get_category_by_id,
    get_post_by_id,
    get_post_tags,
    get_tag_by_id,
    set_post_tags,
)


def _login(client, user):
    client.post('/login', data={
        'username': user['username'],
        'password': user['password'],
    })


class TestCategoryRoutes:
    """分类创建、重命名、合并与删除。"""

    def test_list_renders_categories(self, client, test_admin_user, temp_db):
        create_category('Rendered Cat')
        _login(client, test_admin_user)

        page = client.get('/admin/categories').get_data(as_text=True)

        assert 'Rendered Cat' in page

    def test_create_category(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)

        response = client.post('/admin/categories/new', data={'name': 'Fresh Cat'})

        assert response.status_code == 302
        from backend.models import get_category_by_name
        assert get_category_by_name('Fresh Cat') is not None

    def test_create_category_without_name_does_not_write(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)

        from backend.models import get_all_categories
        before = len(get_all_categories())
        response = client.post('/admin/categories/new', data={'name': '  '})

        assert response.status_code == 302
        assert len(get_all_categories()) == before

    def test_create_duplicate_category_via_xhr_returns_400(self, client, test_admin_user, temp_db):
        create_category('Duplicate')
        _login(client, test_admin_user)

        response = client.post(
            '/admin/categories/new',
            data={'name': 'Duplicate'},
            headers={'X-Requested-With': 'XMLHttpRequest'},
        )

        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_create_category_via_xhr_returns_json(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)

        response = client.post(
            '/admin/categories/new',
            data={'name': 'Ajax Cat'},
            headers={'X-Requested-With': 'XMLHttpRequest'},
        )

        body = response.get_json()
        assert response.status_code == 200
        assert body['success'] is True
        assert body['name'] == 'Ajax Cat'

    def test_rename_category(self, client, test_admin_user, temp_db):
        category_id = create_category('Before')
        _login(client, test_admin_user)

        client.post(f'/admin/categories/{category_id}/rename', data={'name': 'After'})

        assert get_category_by_id(category_id)['name'] == 'After'

    def test_rename_to_existing_name_keeps_original(self, client, test_admin_user, temp_db):
        source = create_category('Source')
        create_category('Taken')
        _login(client, test_admin_user)

        client.post(f'/admin/categories/{source}/rename', data={'name': 'Taken'})

        assert get_category_by_id(source)['name'] == 'Source'

    def test_rename_with_blank_name_keeps_original(self, client, test_admin_user, temp_db):
        category_id = create_category('Keep Me')
        _login(client, test_admin_user)

        client.post(f'/admin/categories/{category_id}/rename', data={'name': '   '})

        assert get_category_by_id(category_id)['name'] == 'Keep Me'

    def test_merge_category_moves_posts_and_deletes_source(self, client, test_admin_user, temp_db):
        source = create_category('Merge Source')
        target = create_category('Merge Target')
        post_id = create_post('Movable', 'body', True, source, test_admin_user['id'])
        _login(client, test_admin_user)

        client.post(f'/admin/categories/{source}/merge', data={'target_id': target})

        assert get_post_by_id(post_id)['category_id'] == target
        assert get_category_by_id(source) is None

    def test_merge_into_itself_keeps_category(self, client, test_admin_user, temp_db):
        category_id = create_category('Self Merge')
        _login(client, test_admin_user)

        client.post(f'/admin/categories/{category_id}/merge', data={'target_id': category_id})

        assert get_category_by_id(category_id) is not None

    def test_merge_without_target_is_noop(self, client, test_admin_user, temp_db):
        category_id = create_category('No Target')
        _login(client, test_admin_user)

        client.post(f'/admin/categories/{category_id}/merge', data={})

        assert get_category_by_id(category_id) is not None

    def test_delete_category_unassigns_posts(self, client, test_admin_user, temp_db):
        category_id = create_category('Doomed')
        post_id = create_post('Orphan', 'body', True, category_id, test_admin_user['id'])
        _login(client, test_admin_user)

        client.post(f'/admin/categories/{category_id}/delete')

        assert get_category_by_id(category_id) is None
        assert get_post_by_id(post_id)['category_id'] is None

    def test_author_cannot_manage_categories(self, client, test_user, temp_db):
        category_id = create_category('Protected')
        _login(client, test_user)

        response = client.post(f'/admin/categories/{category_id}/rename', data={'name': 'Hacked'})

        assert response.status_code == 302
        assert get_category_by_id(category_id)['name'] == 'Protected'

    def test_anonymous_is_redirected_to_login(self, client, temp_db):
        response = client.get('/admin/categories')

        assert response.status_code == 302
        assert '/login' in response.headers['Location']


class TestTagRoutes:
    """标签创建、重命名、合并与删除。"""

    def test_list_renders_tags(self, client, test_admin_user, temp_db):
        create_tag('rendered-tag')
        _login(client, test_admin_user)

        page = client.get('/admin/tags').get_data(as_text=True)

        assert 'rendered-tag' in page

    def test_create_tag(self, client, test_admin_user, temp_db):
        _login(client, test_admin_user)

        client.post('/admin/tags/new', data={'name': 'python'})

        assert {tag['name'] for tag in get_all_tags()} >= {'python'}

    def test_create_duplicate_tag_via_xhr_returns_400(self, client, test_admin_user, temp_db):
        create_tag('dup')
        _login(client, test_admin_user)

        response = client.post(
            '/admin/tags/new',
            data={'name': 'dup'},
            headers={'X-Requested-With': 'XMLHttpRequest'},
        )

        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_rename_tag(self, client, test_admin_user, temp_db):
        tag_id = create_tag('old-name')
        _login(client, test_admin_user)

        client.post(f'/admin/tags/{tag_id}/rename', data={'name': 'new-name'})

        assert get_tag_by_id(tag_id)['name'] == 'new-name'

    def test_rename_tag_to_existing_name_keeps_original(self, client, test_admin_user, temp_db):
        source = create_tag('source-tag')
        create_tag('taken-tag')
        _login(client, test_admin_user)

        client.post(f'/admin/tags/{source}/rename', data={'name': 'taken-tag'})

        assert get_tag_by_id(source)['name'] == 'source-tag'

    def test_merge_tag_moves_associations(self, client, test_admin_user, temp_db):
        source = create_tag('merge-source')
        target = create_tag('merge-target')
        post_id = create_post('Tagged', 'body', True, None, test_admin_user['id'])
        set_post_tags(post_id, ['merge-source'])
        _login(client, test_admin_user)

        client.post(f'/admin/tags/{source}/merge', data={'target_id': target})

        assert get_tag_by_id(source) is None
        assert {tag['name'] for tag in get_post_tags(post_id)} == {'merge-target'}

    def test_merge_tag_into_itself_keeps_tag(self, client, test_admin_user, temp_db):
        tag_id = create_tag('self-tag')
        _login(client, test_admin_user)

        client.post(f'/admin/tags/{tag_id}/merge', data={'target_id': tag_id})

        assert get_tag_by_id(tag_id) is not None

    def test_delete_tag(self, client, test_admin_user, temp_db):
        tag_id = create_tag('delete-me')
        _login(client, test_admin_user)

        client.post(f'/admin/tags/{tag_id}/delete')

        assert get_tag_by_id(tag_id) is None

    def test_author_cannot_manage_tags(self, client, test_user, temp_db):
        tag_id = create_tag('protected-tag')
        _login(client, test_user)

        response = client.post(f'/admin/tags/{tag_id}/delete')

        assert response.status_code == 302
        assert get_tag_by_id(tag_id) is not None
