"""编辑器源文块切分与图片移动（Markdown 与 HTML 混排兼容）。

块切分返回原始 source 中的精确字符区间 ``[start, end)``，前端预览块与源文块一一对应；
拖放落点只回传源文区间索引，由这里在源文里移动对应的 ``<img>`` / ``<p><img>`` / ``![](...)`` 片段，
不依赖浏览器 DOM 偏移猜测。
"""

import re

from backend.utils.markdown_renderer import render_html, render_markdown

_HTML_BLOCK_OPEN_RE = re.compile(
    r'<(p|figure|div|section|article|blockquote|h[1-6]|ul|ol|pre|table|hr)\b[^>]*>',
    re.I,
)
_IMG_HTML_RE = re.compile(r'<img\b[^>]*>', re.I)
_IMG_MD_RE = re.compile(r'!\[([^\]]*)\]\(([^)]+)\)')
_SRC_ATTR_RE = re.compile(r'\bsrc\s*=\s*["\']([^"\']+)["\']', re.I)
_BLANK_LINE_RE = re.compile(r'\n[ \t]*\n')


def _match_html_block_end(src, pos):
    m = re.match(r'<([a-zA-Z][a-zA-Z0-9]*)\b[^>]*>', src[pos:])
    if not m:
        return None
    tag = m.group(1).lower()
    open_tag = m.group(0)
    open_end = pos + m.end()
    if tag == 'hr' or open_tag.rstrip().endswith('/>'):
        return open_end
    pair_re = re.compile(r'</?' + re.escape(tag) + r'\b[^>]*>', re.I)
    depth = 1
    for tm in pair_re.finditer(src, open_end):
        token = tm.group(0)
        if token.startswith('</'):
            depth -= 1
            if depth == 0:
                return tm.end()
        elif not token.rstrip().endswith('/>'):
            depth += 1
    return None


def _block_images(src, start, end):
    text = src[start:end]
    images = []
    for m in _IMG_HTML_RE.finditer(text):
        tag = m.group(0)
        sm = _SRC_ATTR_RE.search(tag)
        src_url = sm.group(1) if sm else ''
        images.append({
            'src': src_url, 'start': start + m.start(), 'end': start + m.end(), 'is_html': True,
        })
    for m in _IMG_MD_RE.finditer(text):
        url = m.group(2).strip()
        images.append({
            'src': url, 'start': start + m.start(), 'end': start + m.end(), 'is_html': False,
        })
    images.sort(key=lambda item: item['start'])
    return images


def split_source_blocks(content, content_format='markdown'):
    """把源文切成顶层块，返回每块的源文区间、HTML 类型与其中图片列表。"""
    content = content or ''
    n = len(content)
    blocks = []
    pos = 0

    def add_block(start, end, is_html):
        while end > start and content[end - 1].isspace():
            end -= 1
        while start < end and content[start].isspace():
            start += 1
        if end <= start:
            return
        blocks.append({
            'index': len(blocks),
            'start': start,
            'end': end,
            'is_html': bool(is_html),
            'images': _block_images(content, start, end),
        })

    while pos < n:
        ws = re.match(r'\s+', content[pos:])
        if ws:
            pos += ws.end()
        if pos >= n:
            break

        if content[pos] == '<':
            html_end = _match_html_block_end(content, pos)
            if html_end:
                add_block(pos, html_end, True)
                pos = html_end
                continue

        if content.startswith('```', pos) or content.startswith('~~~', pos):
            fence = content[pos:pos + 3]
            close_re = re.compile(r'\n[ \t]*' + re.escape(fence) + r'[ \t]*(?:\n|$)')
            cm = close_re.search(content, pos + 3)
            end = (cm.end() if cm else n)
            add_block(pos, end, False)
            pos = end
            continue

        end = n
        bm = _BLANK_LINE_RE.search(content, pos)
        if bm:
            end = bm.start()
        hm = _HTML_BLOCK_OPEN_RE.search(content, pos + 1)
        if hm and hm.start() < end:
            end = hm.start()
        add_block(pos, end, False)
        pos = end if end > pos else pos + 1

    return blocks


def render_source_blocks(content, content_format='markdown'):
    """按块渲染为服务端清洗后的 HTML，供前端直接预览与拖拽。"""
    out = []
    for b in split_source_blocks(content, content_format):
        raw = (content or '')[b['start']:b['end']]
        html = render_html(raw) if b['is_html'] else render_markdown(raw)
        out.append({
            'index': b['index'],
            'start': b['start'],
            'end': b['end'],
            'is_html': b['is_html'],
            'html': html,
            'image_count': len(b['images']),
        })
    return out


def _is_image_only_block(block_raw, im, block_start):
    rel_start = im['start'] - block_start
    rel_end = im['end'] - block_start
    before = block_raw[:rel_start]
    after = block_raw[rel_end:]
    remainder = before + after
    remainder = re.sub(r'</?(?:p|figure|div|br|span)\b[^>]*>', '', remainder, flags=re.I).strip()
    return remainder == ''


def move_image_in_source(content, block_index, image_index, target_index, position,
                         content_format='markdown'):
    """在源文里把指定块中的第 image_index 张图移动到目标块之前/之后，返回新源文。"""
    content = content or ''
    if position not in ('before', 'after'):
        raise ValueError('position 只能是 before 或 after')
    blocks = split_source_blocks(content, content_format)
    indices = (block_index, image_index, target_index)
    if any(isinstance(i, bool) or not isinstance(i, int) for i in indices):
        raise ValueError('索引必须是整数')
    if not (0 <= block_index < len(blocks)) or not (0 <= target_index < len(blocks)):
        raise ValueError('块索引超出范围')
    src_block = blocks[block_index]
    if not (0 <= image_index < len(src_block['images'])):
        raise ValueError('图片索引超出范围')
    if block_index == target_index:
        return content

    im = src_block['images'][image_index]
    block_raw = content[src_block['start']:src_block['end']]
    if _is_image_only_block(block_raw, im, src_block['start']):
        unit_start, unit_end = src_block['start'], src_block['end']
        unit_text = block_raw.strip()
    else:
        unit_start, unit_end = im['start'], im['end']
        unit_text = content[unit_start:unit_end].strip()

    tb = blocks[target_index]
    anchor = tb['start'] if position == 'before' else tb['end']
    rest = content[:unit_start] + content[unit_end:]
    if anchor >= unit_end:
        anchor_rest = anchor - (unit_end - unit_start)
    elif anchor <= unit_start:
        anchor_rest = anchor
    else:
        anchor_rest = unit_start

    left = rest[:anchor_rest].rstrip()
    right = rest[anchor_rest:].lstrip()
    sep_left = '\n\n' if left else ''
    sep_right = '\n\n' if right else ''
    return left + sep_left + unit_text + sep_right + right
