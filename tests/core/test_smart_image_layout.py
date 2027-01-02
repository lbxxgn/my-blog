"""方案一+方案二：智能体草稿自动配图与博客一键摆图/富文本转换测试。"""

import json

from backend.utils.source_blocks import (
    auto_arrange_images_by_hints,
    normalize_mixed_markdown_to_html,
    place_images_in_markdown,
    prepare_blog_for_visual_editor,
)


SAMPLE_411_LIKE = (
    '<p><img src="/static/uploads/p1.webp"></p>'
    '<p><img src="/static/uploads/p2.webp"></p>'
    '<p><img src="/static/uploads/p3.webp"></p>'
    '<p>&gt; 配图建议：跨年夜景照片。现在是 2027 年新年第一天，窗外很安静。2026 年发生了很多事，值得慢慢记住。 '
    '&gt; 配图建议：最喜欢的合影。如果一定要给新年留几句话，不想列太满。 '
    '**一、把身体放在前面。** 少熬夜多睡觉。 **二、把普通日子过厚。** 好好吃饭散步。 '
    '&gt; 配图建议：一顿热饭照片。零点到了，新年快乐。</p>'
)


class TestAgentMarkdownImagePlacement:
    def test_placeholders_replace_with_real_urls_and_strip_hints(self):
        content = (
            '> 配图建议：不要保留这句提示。\n\n开场第一段。\n\n[[image:2]]\n\n中间第二段。\n\n[[image:1]]\n\n结尾段。'
        )
        out = place_images_in_markdown(content, ['https://x.test/a.webp', 'https://x.test/b.webp'])
        assert '配图建议' not in out and '[[image:' not in out
        assert out.index('![](https://x.test/b.webp)') < out.index('中间第二段') < out.index('![](https://x.test/a.webp)')
        assert out.count('![](https://x.test/') == 2

    def test_without_placeholders_images_distribute_into_paragraph_gaps_not_top(self):
        content = '\n\n'.join(f'第 {i} 段正文内容，写点东西。' for i in range(1, 8))
        imgs = [f'/static/uploads/i{i}.webp' for i in range(5)]
        out = place_images_in_markdown(content, imgs)
        assert not out.startswith('!['), '图片不应堆在文章最顶部'
        assert out.count('![](/static/uploads/') == 5
        for u in imgs:
            assert out.index(u) > out.index('第 1 段正文内容')
        positions = [out.index(f'![]({u})') for u in imgs]
        assert positions == sorted(positions)

    def test_invalid_placeholder_removed_cleanly(self):
        out = place_images_in_markdown('前段。\n\n[[image:99]]\n\n后段。', ['/static/uploads/ok.webp'])
        assert '[[' not in out and ']]' not in out
        assert '前段。' in out and '后段。' in out

    def test_html_input_converted_to_markdown_images(self):
        out = place_images_in_markdown('<p><img src="/static/uploads/a.webp"></p><p>正文 **加粗**</p>', [])
        assert '<img' not in out and '![](/static/uploads/a.webp)' in out


class TestCreateDraftSmartPlacement:
    def test_create_draft_with_placeholders_and_images_param(self, test_user):
        from backend.services.agent.tools import execute_agent_tool
        from backend.models import get_db_context

        raw, _ = execute_agent_tool(test_user['id'], 'create_draft', {
            'title': '跨年草稿',
            'target': 'post',
            'content': '开场正文。\n\n[[image:1]]\n\n第二段正文。\n\n[[image:2]]\n\n收尾。\n\n> 配图建议：多余提示。',
            'images': ['/static/uploads/a.webp', '/static/uploads/b.webp'],
        })
        out = json.loads(raw)
        assert out['ok'] is True
        with get_db_context() as conn:
            row = conn.execute('SELECT content, content_format FROM posts WHERE id=?', (out['draft_id'],)).fetchone()
        assert row['content_format'] == 'markdown'
        assert '配图建议' not in row['content'] and '[[image:' not in row['content']
        assert row['content'].index('![](/static/uploads/a.webp)') < row['content'].index('第二段正文')
        assert row['content'].index('第二段正文') < row['content'].index('![](/static/uploads/b.webp)')

    def test_create_draft_auto_uses_recent_user_uploaded_images_when_omitted(self, test_user):
        from backend.models import get_or_create_general_conversation, add_companion_message, get_db_context
        from backend.services.agent.tools import execute_agent_tool

        conv = get_or_create_general_conversation(test_user['id'])
        add_companion_message(conv['id'], 'user', '帮我配图写篇草稿', meta={
            'images': [{'url': '/static/uploads/u1.webp'}, {'url': '/static/uploads/u2.webp'}],
        })
        raw, _ = execute_agent_tool(test_user['id'], 'create_draft', {
            'title': '自动取图草稿', 'target': 'post',
            'content': '第一段话。\n\n[[image:1]]\n\n第二段话。\n\n[[image:2]]',
        }, conversation_id=conv['id'])
        out = json.loads(raw)
        assert out['ok'] is True
        with get_db_context() as conn:
            content = conn.execute('SELECT content FROM posts WHERE id=?', (out['draft_id'],)).fetchone()[0]
        assert '![](/static/uploads/u1.webp)' in content and '![](/static/uploads/u2.webp)' in content
        assert content.index('u1.webp') < content.index('u2.webp')


class TestEditorVisualConversionAndAutoArrange:
    def test_mixed_html_markdown_auto_converts_for_blog_visual_editor(self):
        p, converted = prepare_blog_for_visual_editor({
            'post_type': 'blog', 'type': 'post', 'content_format': 'markdown', 'content': SAMPLE_411_LIKE,
        })
        assert converted is True and p['content_format'] == 'html'
        assert '<img' in p['content'] and '<strong>一、把身体放在前面。</strong>' in p['content']
        assert '**' not in p['content'] and '&gt; 配图建议' not in p['content']

        pure_md, conv2 = prepare_blog_for_visual_editor({
            'post_type': 'blog', 'type': 'post', 'content_format': 'markdown', 'content': '## 纯 Markdown\n\n正文。',
        })
        assert conv2 is False and pure_md['content_format'] == 'markdown'

    def test_auto_arrange_places_images_in_hint_order_and_removes_hints(self):
        html = normalize_mixed_markdown_to_html(SAMPLE_411_LIKE)
        out, placed = auto_arrange_images_by_hints(html, 'html')
        assert placed == 3
        assert '配图建议' not in out
        assert out.count('<img') == 3
        assert out.index('p1.webp') < out.index('p2.webp') < out.index('p3.webp')
        assert '<strong>' in out

    def test_auto_arrange_no_hints_keeps_content_and_returns_zero(self):
        out, placed = auto_arrange_images_by_hints('<p>普通正文</p><p><img src="/a.webp"></p>', 'html')
        assert placed == 0 and '<img src="/a.webp">' in out and '普通正文' in out

    def test_auto_arrange_route(self, client, test_user):
        with client.session_transaction() as sess:
            sess['user_id'] = test_user['id']
        html = '<p>开场白正文</p><p><img src="/static/uploads/a.webp"></p><p>提示</p>'
        # 直接给 Markdown 格式测试接口转换输出保持 markdown
        md = '![](/static/uploads/a.webp)\n\n开场正文\n\n> 配图建议：夜景照片。第二段正文。'
        r = client.post('/admin/auto-arrange-images', json={'content': md, 'content_format': 'markdown'})
        assert r.status_code == 200
        body = r.get_json()
        assert body['success'] and body['placed_count'] == 1
        assert '配图建议' not in body['content'] and '![' in body['content']
        # 顺序：图片应在“第二段正文”之前（提示所在位置）、在开场正文之后或顶部
        assert body['content'].index('a.webp') < body['content'].index('第二段正文')


def test_chat_prompt_exposes_uploaded_image_urls_to_model(test_user):
    from backend.models import update_companion_settings
    from backend.services.companion.conversation import chat_general

    update_companion_settings(test_user['id'], enabled=True, include_private=False, include_unpublished=False)

    class _CapProvider:
        SUPPORTS_CHAT_TOOLS = False
        model = 'cap-test'

        def __init__(self):
            self.seen = []

        def chat_messages(self, messages, **kwargs):
            self.seen = list(messages)
            return {'text': '收到这几张图。', 'finish_reason': 'stop', 'tokens_used': 10}

    prov = _CapProvider()
    chat_general(
        test_user['id'], '用我发的这两张图写篇小文章', mode='chat', provider=prov,
        images=['/static/uploads/companion/1/a.jpg', '/static/uploads/companion/1/b.jpg'],
    )
    joined = '\n'.join(str(m.get('content') or '') for m in prov.seen if m.get('role') == 'user')
    assert '<user_uploaded_images>' in joined
    assert '/static/uploads/companion/1/a.jpg' in joined and '/static/uploads/companion/1/b.jpg' in joined
    assert '[[image:编号]]' in joined
