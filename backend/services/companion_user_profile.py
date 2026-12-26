"""伴侣“关于我”资料卡：称呼识别与固定上下文注入。

只保存用户亲口给出的稳定信息，不新增复杂表结构：
- companion_settings.preferred_name：固定称呼
- companion_settings.about_user：用户自己写的资料卡（自由文本，最多 1500 字）
"""

import re

from backend.models import get_companion_settings, update_companion_settings


_NEGATIVE_NAME_CUES = re.compile(r'别叫我|不要叫我|不用叫我|不想被叫|别再叫我|怎么叫我|如何称呼我|该怎么叫我')
_NAME_STOPWORDS = {
    '一声', '什么', '啥', '吗', '呢', '呀', '哦', '吧', '你', '我', '他', '她', '它',
    '这个', '那个', '了', '过', '外卖', '车', '醒', '人',
}
_BAD_NAME_CHARS = re.compile(r'[？?，,。！!；;、\s]')

_DIRECT_CALL_RE = re.compile(
    r'^(?:记住[：:，,\s]*)?'
    r'(?:(?:以后|之后|往后|平时|私下|在这里|你就|你可以|你直接|你以后|你平时|你)[就都直接可以]?\s*)?'
    r'叫我\s*[“"「『]?([^\s，,。！？!?；;、]{1,12}?)[”"」』]?'
    r'(?:就(?:行|好|可以|成)|就行|好了|吧|啦|呀|哦)?\s*[。！!~～]?$'
)
_MY_NAME_RE = re.compile(
    r'^(?:我的名字(?:是|叫)|我叫)\s*[“"「『]?([^\s，,。！？!?；;、]{1,12}?)[”"」』]?'
    r'(?:[，,。！!\s].*)?$'
)


def _clean_name(raw):
    name = (raw or '').strip().strip('“”"「」『』')
    if not name or len(name) > 12 or _BAD_NAME_CHARS.search(name):
        return ''
    if name in _NAME_STOPWORDS:
        return ''
    if name.startswith(('了', '过', '你', '我', '他', '她', '它', '一声', '外卖')):
        return ''
    if name.endswith(('了', '过')):
        return ''
    return name


def detect_preferred_name(message):
    """从“以后叫我乐乐 / 叫我阿迟就行 / 我叫乐乐”这类话里识别称呼。"""
    text = (message or '').strip()
    if not text or len(text) > 120:
        return None
    if _NEGATIVE_NAME_CUES.search(text):
        return None
    for pattern in (_DIRECT_CALL_RE, _MY_NAME_RE):
        match = pattern.match(text)
        if not match:
            continue
        name = _clean_name(match.group(1))
        if name:
            return name
    return None


def save_preferred_name_from_message(user_id, message):
    """如果这轮对话明确了称呼，立即写入资料卡；返回当前生效的称呼或 None。"""
    name = detect_preferred_name(message)
    if not name:
        return None
    settings = get_companion_settings(user_id)
    if settings.get('preferred_name') == name:
        return name
    update_companion_settings(
        user_id,
        enabled=settings.get('enabled', False),
        include_private=settings.get('include_private', False),
        include_unpublished=settings.get('include_unpublished', False),
        excluded_category_ids=settings.get('excluded_category_ids', []),
        excluded_tag_ids=settings.get('excluded_tag_ids', []),
        proactive_enabled=settings.get('proactive_enabled', True),
        preferred_name=name,
    )
    return name


def build_about_user_context(user_id=None, settings=None):
    """生成固定注入 system prompt 的“关于我”块：称呼必带，资料卡自然呈现。"""
    settings = settings if settings is not None else get_companion_settings(user_id)
    name = (settings.get('preferred_name') or '').strip()
    about = (settings.get('about_user') or '').strip()

    lines = ['<about_user>']
    if name:
        lines.append(f'你一直叫对方“{name}”。')
        lines.append(
            f'对方问起“你知道怎么叫我吗 / 你还记得我吗”这类话时，直接、笃定地回应，'
            f'可以直接叫“{name}”（比如“知道啊，{name}。怎么突然考我？”），不要再反问确认。'
        )
    else:
        lines.append('对方还没设置固定称呼；需要称呼时直接用“你”，不用猜，也不用反复确认。')
    if about:
        lines.append('对方亲口告诉过你的关于 TA 的信息（自然记住，不用每轮复述）：')
        lines.append(about)
    lines.append('这些是已经确认过的信息；被问到时直接回答，不要用“我记着但得确认一下”这类话拖着。')
    lines.append('</about_user>')
    return '\n'.join(lines)
