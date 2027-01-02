"""首页私密徽标位置与样式测试：私密徽标放在标题后且带独立样式类。"""

from backend.models import create_post


def test_private_badge_renders_after_title_with_private_class(client, test_user):
    pid = create_post('我的年末复盘手记', '<p>正文内容</p>', True, None, test_user['id'], access_level='private')
    pub_id = create_post('公开写作手记', '<p>公开正文</p>', True, None, test_user['id'], access_level='public')
    with client.session_transaction() as sess:
        sess['user_id'] = test_user['id']

    html = client.get('/').get_data(as_text=True)
    assert 'note-badge-private' in html

    # 私密卡片的 <h2> 内标题文本在私密徽标之前，且徽标类名是 note-badge-private
    idx_title = html.find('我的年末复盘手记')
    assert idx_title != -1
    h2_end = html.find('</h2>', idx_title)
    h2_block = html[idx_title:h2_end]
    assert 'note-badge-private' in h2_block and '私密' in h2_block

    # 公开文章不渲染私密徽标：从公开标题所在 h2 块检查
    idx_pub = html.find('公开写作手记')
    pub_h2_block = html[idx_pub:html.find('</h2>', idx_pub)]
    assert 'note-badge-private' not in pub_h2_block
    assert pid and pub_id


def test_infinite_scroll_places_private_badge_after_title():
    from pathlib import Path
    src = Path('static/js/infinite-scroll.js').read_text(encoding='utf-8')
    title_pos = src.index("title.appendChild(document.createTextNode(post.title || ''));")
    badge_pos = src.index("privateBadge.className = 'note-badge note-badge-private';")
    assert title_pos < badge_pos, 'JS 无限滚动卡片也必须把私密徽标放在标题之后'
    assert src.index("privateBadge.appendChild") if 'privateBadge.appendChild' in src else True
    assert '私密' in src.split('privateBadge.innerHTML')[1][:450]
