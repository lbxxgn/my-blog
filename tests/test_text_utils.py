"""纯文本摘要工具 make_excerpt / strip_html_tags 的单元测试。"""

from backend.utils.text import make_excerpt, strip_html_tags


class TestMakeExcerpt:

    def test_nbsp_and_paragraph_boundaries(self):
        html = '<p>&nbsp;&nbsp;&nbsp;&nbsp;开头缩进正文</p><p>第二段</p>'
        assert make_excerpt(html) == '开头缩进正文 第二段'

    def test_plain_spaces_tabs_and_fullwidth_spaces_collapse(self):
        html = '<p>    四个普通空格\t制表　　全角空格</p>'
        assert make_excerpt(html) == '四个普通空格 制表 全角空格'

    def test_numeric_and_named_entities_decode_once(self):
        html = '<p>&#160;&nbsp;&ldquo;引用&rdquo;&mdash;尾部 &amp;nbsp;</p>'
        text = make_excerpt(html)
        assert text == '“引用”—尾部 &nbsp;'
        assert '\xa0' not in text

    def test_gt_inside_attribute_not_mistaken_for_tag_end(self):
        assert make_excerpt('<p title="a > b">属性测试</p>') == '属性测试'

    def test_script_style_and_quill_select_excluded(self):
        html = '<style>p{color:red}</style><p>正文</p><script>alert(1)</script><select><option>代码</option></select>'
        assert make_excerpt(html) == '正文'

    def test_markdown_format_strips_markers_without_rendering(self):
        md = '# 标题文字\n\n**加粗** 与 [链接](https://example.com)\n\n```python\nprint("hi")\n```\n\n&nbsp;&nbsp;结尾'
        text = make_excerpt(md, content_format='markdown')
        assert text == '标题文字 加粗 与 链接 print("hi") 结尾'

    def test_markdown_length_cap(self):
        assert len(make_excerpt('普通段落。' * 100, 120, content_format='markdown')) == 120

    def test_empty_and_invalid_inputs(self):
        assert make_excerpt(None) == ''
        assert make_excerpt('') == ''
        assert make_excerpt('<p>文字</p>', max_length=0) == ''


class TestStripHtmlTags:

    def test_decodes_all_entities_and_keeps_paragraph_space(self):
        assert strip_html_tags('<p>&nbsp;&nbsp;甲</p><p>&#x4E59;&copy;</p>') == '甲 乙©'
