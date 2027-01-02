"""源文块切分、渲染与图片拖拽源文移动测试。"""

import pytest

from backend.utils.source_blocks import (
    move_image_in_source,
    render_source_blocks,
    split_source_blocks,
)


class TestSplitAndMoveSourceBlocks:
    def test_concatenated_html_paragraphs_without_newlines_split_into_separate_blocks(self):
        src = (
            '<p><img src="/a.webp"></p><p><img src="/b.webp"></p>'
            '<p>第一段文字</p><p><img src="/c.webp"></p><p>结尾段落</p>'
        )
        blocks = split_source_blocks(src, 'markdown')
        assert len(blocks) == 5
        assert [len(b['images']) for b in blocks] == [1, 1, 0, 1, 0]
        assert blocks[0]['images'][0]['src'] == '/a.webp'
        assert blocks[4]['images'] == []
        for b in blocks:
            assert src[b['start']:b['end']] == b_text_or_raw(b, src)

    def test_move_first_image_after_text_leaves_no_empty_paragraph(self):
        src = (
            '<p><img src="/1.webp"></p><p><img src="/2.webp"></p>'
            '<p>正文第一段</p><p>正文第二段</p>'
        )
        blocks = split_source_blocks(src, 'markdown')
        moved = move_image_in_source(src, 0, 0, target_index=2, position='after', content_format='markdown')
        blocks_after = split_source_blocks(moved, 'markdown')
        assert '<p></p>' not in moved and '<p> </p>' not in moved
        assert [len(b['images']) for b in blocks_after] == [1, 0, 1, 0]
        # 第 3 个块（index 2）应是刚移过来的 1.webp，紧跟在 正文第一段 后面
        assert blocks_after[2]['images'][0]['src'] == '/1.webp'
        assert '正文第一段' in src[blocks[2]['start']:blocks[2]['end']]
        before_moved_img = moved.split('<img src="/1.webp"></p>')[0]
        assert '正文第一段' in before_moved_img and '正文第二段' not in before_moved_img

    def test_inline_image_moves_alone_without_removing_surrounding_text(self):
        src = '<p>前文 <img src="/x.webp"> 后文</p><p>目标段</p>'
        moved = move_image_in_source(src, 0, 0, target_index=1, position='after', content_format='html')
        assert '前文' in moved and '后文' in moved
        blocks = split_source_blocks(moved, 'html')
        assert moved.index('/x.webp') > moved.index('目标段') and moved.index('前文') < moved.index('后文')
        assert sum(len(b['images']) for b in blocks) == 1

    def test_markdown_image_syntax_move(self):
        src = '![](/1.png)\n\n第一段正文\n\n第二段正文\n\n![](/2.png)\n'
        moved = move_image_in_source(src, 3, 0, target_index=0, position='before', content_format='markdown')
        blocks = split_source_blocks(moved, 'markdown')
        assert [b['images'][0]['src'] if b['images'] else None for b in blocks] == [
            '/2.png', '/1.png', None, None,
        ]

    def test_render_source_blocks_sanitizes_html(self):
        src = '<p><script>alert(1)</script><img src="/a.png"></p>\n\n文字 **加粗**'
        blocks = render_source_blocks(src, 'markdown')
        assert all('<script>' not in b['html'] for b in blocks)
        assert any('<strong>加粗</strong>' in b['html'] for b in blocks)

    def test_invalid_indices_and_position_rejected(self):
        src = '<p><img src="/a.png"></p><p>正文</p>'
        with pytest.raises(ValueError):
            move_image_in_source(src, 0, 5, 1, 'after', 'markdown')
        with pytest.raises(ValueError):
            move_image_in_source(src, 0, 0, 99, 'after', 'markdown')
        with pytest.raises(ValueError):
            move_image_in_source(src, 0, 0, 1, 'middle', 'markdown')


def b_text_or_raw(b, src):
    return src[b['start']:b['end']]


class TestImageDragPreviewRoutes:
    def test_endpoints_require_login(self, client):
        r1 = client.post('/admin/preview-blocks', json={'content': 'x'})
        r2 = client.post('/admin/move-image', json={'content': 'x'})
        assert r1.status_code in (401, 302) and r2.status_code in (401, 302)

    def test_preview_blocks_and_move_image_roundtrip(self, client, test_user):
        with client.session_transaction() as sess:
            sess['user_id'] = test_user['id']
        src = '<p><img src="/a.webp"></p><p><img src="/b.webp"></p><p>中间正文段落</p>'
        r1 = client.post('/admin/preview-blocks', json={'content': src, 'content_format': 'markdown'})
        assert r1.status_code == 200
        body1 = r1.get_json()
        assert body1['success'] and len(body1['blocks']) == 3
        assert '<img' in body1['blocks'][0]['html']

        r2 = client.post('/admin/move-image', json={
            'content': src, 'content_format': 'markdown',
            'block_index': 0, 'image_index': 0,
            'target_index': 2, 'position': 'after',
        })
        assert r2.status_code == 200
        body2 = r2.get_json()
        assert body2['success'] and len(body2['blocks']) == 3
        assert body2['blocks'][2]['image_count'] == 1

        r_bad = client.post('/admin/move-image', json={
            'content': src, 'content_format': 'markdown',
            'block_index': 0, 'image_index': 9, 'target_index': 1, 'position': 'after',
        })
        assert r_bad.status_code == 400


def test_create_draft_tool_converts_html_blocks_to_markdown(test_user):
    import json
    from backend.services.agent.tools import execute_agent_tool
    from backend.models import get_db_context

    raw, _ = execute_agent_tool(test_user['id'], 'create_draft', {
        'title': '伴侣 HTML 草稿',
        'target': 'post',
        'content': '<p><img src="/static/uploads/a.webp"></p><p>正文段落 **加粗**</p>',
    })
    out = json.loads(raw)
    assert out['ok'] is True
    with get_db_context() as conn:
        row = conn.execute('SELECT content, content_format FROM posts WHERE id=?', (out['draft_id'],)).fetchone()
    assert row['content_format'] == 'markdown'
    assert '<img' not in row['content'] and '![' in row['content']
