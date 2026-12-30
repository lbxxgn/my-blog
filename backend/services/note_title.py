"""日常随记标题生成规则（服务端权威实现，与快速记事弹窗一致）。

规则：
1. 手填标题（去首尾空白后非空）优先，并视为锁定标题（后续改正文不自动重算）。
2. 快速记事弹窗规则（PC 与移动端统一，沿用原 buildTitleFromContent 算法）：
   - 正文去 HTML/实体、压缩空白后去掉末尾中英文标点，截前 24 字；
   - >= 6 字：直接用该候选文本；
   - 1~5 字：<候选>· YYYY-MM-DD（保持历史格式）；
   - 无文字有图：图片随记 · YYYY-MM-DD；纯空兜底：移动随记· YYYY-MM-DD。
3. 非弹窗渠道（语音 / 外部 API / 伴侣工具）：沿用首句 auto_title（24 字，兜底「随记」），
   避免产生「移动随记」这类弹窗前缀。
"""
import re

from backend.utils.text import auto_title, strip_html_tags
from backend.utils.timezone import local_now

TRAILING_PUNCT_RE = re.compile(r'[。！？!?.，,、；;：:]+$')
NOTE_KINDS = ('moment', 'daily', 'review', 'decision')


def normalize_note_plain_text(content):
    """与前端 buildTitleFromContent 完全一致的纯文本清洗顺序（&amp; 最后解码）。"""
    text = re.sub(r'<img[^>]*>', ' ', str(content or ''), flags=re.I)
    text = re.sub(r'<[^>]+>', ' ', text)
    for old, new in (('&nbsp;', ' '), ('&quot;', '"'), ('&#39;', "'"),
                     ('&lt;', '<'), ('&gt;', '>'), ('&amp;', '&')):
        text = text.replace(old, new)
    return re.sub(r'\s+', ' ', text).strip()


def build_note_html(text):
    import html
    lines = str(text or '').replace('\r', '').split('\n')
    parts = []
    for line in lines:
        s = line.rstrip()
        parts.append(f'<p>{html.escape(s)}</p>' if s.strip() else '<p><br></p>')
    while parts and parts[0] == '<p><br></p>':
        parts.pop(0)
    while parts and parts[-1] == '<p><br></p>':
        parts.pop()
    return ''.join(parts) or '<p><br></p>'


def build_quick_note_title(raw_title, content, image_count=0, local_date=None, title_rule='paragraph'):
    """生成随记标题，返回 (title, title_locked)。"""
    manual = str(raw_title or '').strip()
    if manual:
        return manual[:200], True

    if title_rule == 'sentence':
        plain = strip_html_tags(content or '') or '语音随记'
        return auto_title(plain, max_length=24, fallback='随记'), False

    # 默认 'paragraph'：PC / 移动端快速记事统一规则
    date_str = str(local_date or '').strip()[:10] or local_now().strftime('%Y-%m-%d')
    normalized = normalize_note_plain_text(content)
    if not normalized:
        return (f'图片随记 · {date_str}' if image_count > 0 else f'移动随记· {date_str}'), False

    candidate = TRAILING_PUNCT_RE.sub('', normalized)[:24].strip()
    if len(candidate) >= 6:
        return candidate, False
    return f"{candidate or '移动随记'}· {date_str}", False
