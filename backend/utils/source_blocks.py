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
    if tag in _VOID_HTML_TAGS or open_tag.rstrip().endswith('/>'):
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


_PLACEHOLDER_RE = re.compile(r'\[\[(?:image|img):([0-9]+)\]\]', re.I)
_HINT_MD_LINE_RE = re.compile(r'^[ \t]*>[ \t]*配图建议[:：][^\n]*(?:\n|$)', re.M)
_HINT_INLINE_RE = re.compile(r'\s*>?\s*配图建议[:：][^。\n]*。')


def _valid_image_urls(images):
    out = []
    for u in images or []:
        if not isinstance(u, str):
            continue
        s = u.strip()
        if not s or len(s) > 1200:
            continue
        if s.startswith(('/static/uploads/', 'https://', 'http://')) and s not in out:
            out.append(s)
    return out[:12]


def _remove_hint_lines(text):
    text = _HINT_MD_LINE_RE.sub('', text)
    text = _HINT_INLINE_RE.sub('', text)
    return text


def place_images_in_markdown(content, images=None):
    """把草稿里的 [[image:编号]] 占位替换为真实图片 Markdown，并剥掉“配图建议”提示。

    - 模型未写占位符时：把图片按顺序均匀穿插到正文段落之间，绝不堆在文章开头。
    - 模型只用了一部分占位符时：剩余图片插到正文剩余段落空隙中，同样不堆顶部。
    """
    text = str(content or '').strip()
    if re.search(r'<(?:p|div|figure|img)\b', text, re.I):
        from backend.models.knowledge import html_to_markdown
        text = html_to_markdown(text)
    text = _remove_hint_lines(text)
    urls = _valid_image_urls(images)
    used_indices = set()

    def replace_ph(m):
        n = int(m.group(1))
        idx = n - 1
        if 0 <= idx < len(urls) and idx not in used_indices:
            used_indices.add(idx)
            return f'\n\n![]({urls[idx]})\n\n'
        return ''

    text = _PLACEHOLDER_RE.sub(replace_ph, text)
    text = re.sub(r'\n{3,}', '\n\n', text).strip()

    unused = [u for i, u in enumerate(urls) if i not in used_indices]
    if unused:
        paras = [p.strip() for p in re.split(r'\n\s*\n', text) if p.strip()]
        text_paras = [p for p in paras if not re.fullmatch(r'!\[[^\]]*\]\([^)]+\)', p)]
        if not text_paras:
            text = '\n\n'.join(paras + [f'![]({u})' for u in unused])
            return text
        # 在原非图片段落之间按均匀比例插入未用图片（映射到 paras 索引中分配）
        insert_map = {}
        m_unused = len(unused)
        n_text_paras = len(text_paras)
        for k, u in enumerate(unused):
            # 目标插入在第 t 个文本段落后（0-based 文本段索引）
            target_text_idx = min(n_text_paras - 1, int((k + 1) * n_text_paras / (m_unused + 1)))
            # 找到该文本段在 paras 里的下标（遇到图片段跳过其前插点会偏后，统一放到该文本段之后即可）
            seen = 0
            pos_idx = 0
            for pi, p in enumerate(paras):
                is_only_img = bool(re.fullmatch(r'!\[[^\]]*\]\([^)]+\)', p))
                if not is_only_img:
                    if seen == target_text_idx:
                        pos_idx = pi + 1
                        break
                    seen += 1
            insert_map.setdefault(pos_idx, []).append(f'![]({u})')
        rebuilt = []
        for pi, p in enumerate(paras):
            rebuilt.append(p)
            for extra in insert_map.get(pi + 1, []):
                rebuilt.append(extra)
        for extra in insert_map.get(0, []):
            rebuilt.insert(0, extra)
        text = '\n\n'.join(rebuilt)
    return text.strip()


_HINT_HTML_RE = re.compile(r'(?:&gt;|>)?\s*配图建议[:：][^<。]*。[\s]*', re.I)
_VOID_HTML_TAGS = {'img', 'br', 'hr', 'input', 'meta', 'link'}


def _clean_segment_html(seg):
    inner = re.sub(r'</?(?:p|blockquote)\b[^>]*>', '', seg, flags=re.I)
    inner = re.sub(r'^(?:\s|<br\s*/?>|&nbsp;|&gt;|>)*', '', inner, flags=re.I)
    inner = re.sub(r'(?:\s|&nbsp;|<br\s*/?>)+$', '', inner, flags=re.I)
    from backend.utils.text import strip_html_tags
    plain = strip_html_tags(inner).replace('&nbsp;', ' ').strip()
    if not plain and '<img' not in inner.lower():
        return ''
    return f'<p>{inner}</p>'


def _top_html_blocks(html):
    out = []
    pos = 0
    n = len(html or '')
    while pos < n:
        while pos < n and html[pos].isspace():
            pos += 1
        if pos >= n:
            break
        if html[pos] != '<':
            nxt = html.find('<', pos)
            nxt = n if nxt == -1 else nxt
            out.append(f'<p>{html[pos:nxt]}</p>')
            pos = nxt
            continue
        end = _match_html_block_end(html, pos)
        if not end:
            gt = html.find('>', pos)
            end = gt + 1 if gt != -1 else n
        out.append(html[pos:end])
        pos = end
    return out


def normalize_mixed_markdown_to_html(content):
    """把被误存成 Markdown 的 HTML 混排正文整理成干净 HTML（供 Quill 可视化编辑）。"""
    parts = []
    for b in split_source_blocks(content or '', 'markdown'):
        raw = (content or '')[b['start']:b['end']]
        if b['is_html']:
            from backend.models.knowledge import html_to_markdown
            md_part = html_to_markdown(raw).strip()
            md_part = re.sub(r'\s+(?=> 配图建议)', '\n\n', md_part)
            lines_out = []
            for line in md_part.split('\n'):
                if re.match(r'^\s*>', line) and '配图建议' in line:
                    s = line.lstrip()[1:].strip()
                    dot = s.find('。')
                    if dot != -1:
                        hint = s[:dot + 1]
                        rest = s[dot + 1:].strip()
                        lines_out.append('> ' + hint)
                        if rest:
                            lines_out.extend(['', rest])
                        continue
                lines_out.append(line)
            md_part = '\n'.join(lines_out)
            md_part = re.sub(
                r'\s+(?=\*\*[一二三四五六七八九十]+、)',
                '\n\n', md_part,
            )
            md_part = re.sub(
                r'(\*\*[一二三四五六七八九十]+、[^*\n]*\*\*)[ \t]+',
                r'\1\n\n', md_part,
            )
            md_part = re.sub(r'\n{3,}', '\n\n', md_part).strip()
        else:
            md_part = raw
        if md_part:
            parts.append(md_part)
    return render_markdown('\n\n'.join(parts))


def prepare_blog_for_visual_editor(post):
    """编辑博客时：伪 Markdown（内部是 HTML 标签）自动以干净 HTML 富文本展示，不动数据库。"""
    d = dict(post or {})
    is_blog = d.get('post_type') in (None, '', 'blog') and d.get('type') != 'note'
    raw = str(d.get('content') or '')
    if (is_blog and d.get('content_format') == 'markdown'
            and re.search(r'<(?:p|div|figure|section)\b', raw, re.I)):
        return dict(d, content=normalize_mixed_markdown_to_html(raw), content_format='html'), True
    return d, False


def auto_arrange_images_by_hints(content, content_format='html'):
    """按正文里 `配图建议` 的先后顺序，把图片放到对应提示位置并移除提示文字。

    纯代码规则：第 i 张图对应第 i 处提示，不调用模型；返回 (HTML 正文, 摆放图片数)。
    """
    html_in = (
        normalize_mixed_markdown_to_html(content or '')
        if str(content_format or '').strip().lower() == 'markdown'
        else str(content or '')
    )
    items = []
    for block_raw in _top_html_blocks(html_in):
        imgs = [m.group(0) for m in _IMG_HTML_RE.finditer(block_raw)]
        from backend.utils.text import strip_html_tags
        plain = strip_html_tags(block_raw).replace('&nbsp;', ' ').strip()

        if imgs and _is_html_block_image_only(block_raw):
            for tag in imgs:
                items.append({'kind': 'image', 'html': tag})
            continue

        if '配图建议' not in plain:
            items.append({'kind': 'text', 'html': block_raw})
            continue

        last = 0
        for m in _HINT_HTML_RE.finditer(block_raw):
            seg_html = _clean_segment_html(block_raw[last:m.start()])
            if seg_html:
                items.append({'kind': 'text', 'html': seg_html})
            items.append({'kind': 'anchor'})
            last = m.end()
        tail_html = _clean_segment_html(block_raw[last:])
        if tail_html:
            items.append({'kind': 'text', 'html': tail_html})

    base_items = [it for it in items if it['kind'] != 'image']
    all_images = [it['html'] for it in items if it['kind'] == 'image']
    anchor_count = sum(1 for it in base_items if it['kind'] == 'anchor')
    if not anchor_count:
        return render_html(html_in), 0

    out = []
    img_idx = 0
    placed = 0
    for it in base_items:
        if it['kind'] == 'anchor':
            if img_idx < len(all_images):
                out.append(f'<p>{all_images[img_idx]}</p>')
                img_idx += 1
                placed += 1
        else:
            out.append(it['html'])
    for extra in all_images[img_idx:]:
        out.append(f'<p>{extra}</p>')
    return render_html('\n'.join(out)), placed


def _is_html_block_image_only(raw):
    remainder = _IMG_HTML_RE.sub('', raw)
    remainder = re.sub(r'</?(?:p|figure|div|br|span)\b[^>]*>', '', remainder, flags=re.I).strip()
    return remainder == ''
