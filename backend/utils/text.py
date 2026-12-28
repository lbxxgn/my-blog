"""纯文本处理工具（无数据库依赖）。

``strip_html_tags`` / ``truncate_text`` 原先寄居在 ``backend.models.utils``，
现在由本模块持有，模型层只做 re-export，保持 ``backend.models`` 的导入路径不变。
"""

import re
from html.parser import HTMLParser

__all__ = [
    'strip_html_tags',
    'truncate_text',
    'make_excerpt',
    'auto_title',
    'heuristic_summary',
    'escape_like',
]

_BLOCK_TAGS = {
    'address', 'article', 'aside', 'blockquote', 'br', 'caption', 'center',
    'dd', 'details', 'div', 'dl', 'dt', 'figcaption', 'figure', 'footer',
    'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'header', 'hgroup', 'hr',
    'li', 'main', 'nav', 'ol', 'p', 'pre', 'section', 'summary', 'table',
    'tbody', 'td', 'tfoot', 'th', 'thead', 'tr', 'ul',
}
_SKIP_TAGS = {'script', 'style', 'select', 'noscript', 'template'}


class _PlainTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip_stack = []

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP_TAGS:
            self._skip_stack.append(tag)
            return
        if not self._skip_stack and tag in _BLOCK_TAGS:
            self.parts.append(' ')

    def handle_startendtag(self, tag, attrs):
        if not self._skip_stack and tag in _BLOCK_TAGS:
            self.parts.append(' ')

    def handle_endtag(self, tag):
        if tag in self._skip_stack:
            for i in range(len(self._skip_stack) - 1, -1, -1):
                if self._skip_stack[i] == tag:
                    del self._skip_stack[i:]
                    break
            return
        if not self._skip_stack and tag in _BLOCK_TAGS:
            self.parts.append(' ')

    def handle_data(self, data):
        if not self._skip_stack:
            self.parts.append(data)


def _html_to_plain_text(html_content):
    parser = _PlainTextExtractor()
    parser.feed(str(html_content or ''))
    parser.close()
    return re.sub(r'\s+', ' ', ''.join(parser.parts)).strip()


def _strip_markdown_syntax(text):
    text = re.sub(r'(?m)^[ \t]*(?:```|~~~)[^\n]*(?:\n|$)', ' ', text)
    text = re.sub(r'!\[([^\]]*)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', text)
    text = re.sub(r'(?m)^[ \t]{0,3}(?:#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+|\d+\.[ \t]+)', '', text)
    return text.replace('**', '').replace('`', '')


def escape_like(value):
    """转义 SQL LIKE 模式里的通配符（配合 ``ESCAPE '\\'`` 使用）。

    用户搜索 ``100%`` 或 ``a_b`` 时，不转义会把 ``%``/``_`` 当成通配符，
    返回大量无关结果。
    """
    return str(value or '').replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def strip_html_tags(html_content):
    """移除 HTML 标签并解码一次实体，返回压缩空白后的纯文本。"""
    if not html_content:
        return ""
    return _html_to_plain_text(html_content)


def make_excerpt(content, max_length=160, content_format='html'):
    """生成统一的纯文本摘要：去标签、解码实体、压缩空白并截断。

    不调用 Markdown 渲染与 bleach（列表批量生成成本可控），Markdown 只做
    轻量标记清理后再走 HTML 解析，因此 HTML 内嵌标签和 ``&nbsp;`` 都能正确处理。
    """
    if not content or max_length <= 0:
        return ''
    raw = str(content)[:max(max_length * 40, 4000)]
    if str(content_format or '').strip().lower() == 'markdown':
        raw = _strip_markdown_syntax(raw)
    text = _html_to_plain_text(raw)
    return text[:max_length]


def truncate_text(text, max_length=200, suffix='...'):
    """截断文本到指定长度，尽量不在单词中间截断。"""
    if not text:
        return ""

    text = strip_html_tags(text)

    if len(text) <= max_length:
        return text

    truncated = text[:max_length]
    last_space = truncated.rfind(' ')
    if last_space > max_length * 0.8:  # 空格出现在末尾 20% 时才回退，避免截得过短
        truncated = truncated[:last_space]

    return truncated + suffix


def auto_title(content, max_length=24, fallback='未命名记录'):
    """从正文中取首句作为标题（无标题时的兜底）。

    后台新建文章、AI 标题生成失败时的启发式回退都使用同一实现。
    """
    text = strip_html_tags(content)
    if not text:
        return fallback
    sentence = re.split(r'[。！？.!?\n]', text)[0].strip()
    return sentence[:max_length] if sentence else text[:max_length]


def heuristic_summary(content, max_length=120):
    """无 AI 时按正文截断生成摘要。"""
    text = strip_html_tags(content)
    if len(text) <= max_length:
        return text
    return text[:max_length].rstrip() + '...'
