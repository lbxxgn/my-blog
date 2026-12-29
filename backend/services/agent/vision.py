"""视觉多模态支撑：模型看图能力识别、本地图片安全转 base64、按权限取记录图片与降级辅助。

安全与成本约束：
- 本地图片只接受 `/static/uploads/` 下的相对路径，解析后强制限定在 uploads 目录内（防目录穿越）；
- 本地图经 Pillow 解码验证、压到最长边 1280、JPEG 压缩后再作为 data URL 发送（私有内网地址模型拉不到也能看）；
- 远程 http(s) 图片以 URL 直传给模型提供方拉取（服务器不主动下载外部图片，零 SSRF 风险）；
- 单轮默认最多 4 张图，避免 token 与请求体失控。
"""

import base64
import html as _html
import io
import logging
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from backend.config import BASE_DIR

logger = logging.getLogger(__name__)

VISION_MODES = ('auto', 'on', 'off')
MAX_IMAGES_PER_TURN = 4
MAX_IMAGE_SIDE = 1280
MAX_RAW_IMAGE_BYTES = 850_000

# 明确不看图的模型族（嵌入/语音/重排/纯文本模型）
_NON_VISION_RE = re.compile(
    r'embed|bge-|rerank|whisper|paraformer|sensevoice|tts|transcribe|asr|cosyvoice|sambert', re.I,
)
_VISION_MODEL_RE = re.compile(
    r'(?:-vl\b|vl-|_vl_|vl-max|vl-plus|vl-flash|qwen-vl|qwen2\.?5-vl|qwen3-vl|qwen-vl|'
    r'internvl|deepseek-vl|llava|minicpm-v|minicpm-o|glm-4v|glm-4\.1v|glm-4\.5v|glm-4\.6v|glm-5v|'
    r'step-1v|step-1\.5v|step-2.*vision|hunyuan-vision|moonshot-v1-.*vision|kimi-vl|pixtral|'
    r'vision|multimodal|-omni\b|omni-)', re.I,
)
_GPT_VISION_RE = re.compile(r'(?:gpt-4o|gpt-4\.1|gpt-5|gpt-4-turbo|gpt-4-.*vision|^chatgpt-4o|^o1\b|^o3\b|^o4-mini\b)', re.I)
_CLAUDE_VISION_RE = re.compile(r'claude-(?:3|4|sonnet-4|opus-4|haiku-4|fable|mythos)', re.I)
_GEMINI_VISION_RE = re.compile(r'gemini-(?:1\.5|2|3)', re.I)

_VISUAL_CUE_RE = re.compile(
    r'图片|照片|图里|图中|图上|这张|这张截图|截图|看看图|配图|拍的|白板|报表|图表|饼图|柱状|折线|流程图|'
    r'架构图|示意图|表格图|看图|看一下.{0,6}图|识别.{0,8}图|读一下.{0,6}图|发给你的图|发的图|图上的字',
    re.I,
)


def model_supports_vision(model_name, base_url=''):
    """按模型名与接口特征判断是否支持图片输入（可用用户设置 on/off 覆盖）。"""
    m = str(model_name or '').strip().lower()
    if not m:
        return False
    if _NON_VISION_RE.search(m):
        return False
    if 'deepseek' in m and not ('vision' in m or 'vl' in m or '-ocr' in m):
        return False
    if ('deepseek' in m) and '-ocr' in m:
        return True
    if (_VISION_MODEL_RE.search(m) or _GPT_VISION_RE.search(m)
            or _CLAUDE_VISION_RE.search(m) or _GEMINI_VISION_RE.search(m)):
        return True
    # 部分网关以 provider/model 形式命名多模态模型
    if 'openai/gpt-4o' in m or 'google/gemini-' in m or 'anthropic/claude-3' in m:
        return True
    return False


def vision_enabled_for_user(user_id, settings=None, model_name=None):
    """按用户设置 auto/on/off 解析是否开启看图；auto 时用给定或目标对话模型名判定。"""
    from backend.models import get_companion_settings
    from backend.services.agent.models import target_model_for_role

    s = settings if settings is not None else (get_companion_settings(user_id) or {})
    mode = s.get('vision_enabled') or 'auto'
    if mode == 'on':
        return True
    if mode == 'off':
        return False
    mn = model_name or target_model_for_role(user_id, 'chat')
    return model_supports_vision(mn)


def message_has_visual_cue(text):
    return bool(_VISUAL_CUE_RE.search(str(text or '')))


def extract_image_entries(content, limit=6):
    """从 HTML `<img>` 或 Markdown 图片语法提取 [{url, alt}]（去重保序）。"""
    text = str(content or '')
    items = []
    seen = set()

    def add(url, alt=''):
        u = _html.unescape(str(url or '').strip().strip('\'"'))
        if not u or u in seen or len(u) > 1500:
            return
        if u.lower().startswith('data:'):
            return  # 跳过内联 base64/SVG，统一由本地文件或外链处理
        if u.lower().endswith('.svg') or 'spacer' in u.lower():
            return
        seen.add(u)
        items.append({'url': u, 'alt': str(alt or '').strip()[:120]})

    for m in re.finditer(r'<img\b[^>]*>', text, re.I):
        tag = m.group(0)
        sm = re.search(r'\bsrc\s*=\s*["\']([^"\']+)["\']', tag, re.I) or re.search(r'\bsrc\s*=\s*([^\s>]+)', tag, re.I)
        am = re.search(r'\balt\s*=\s*["\']([^"\']*)["\']', tag, re.I)
        if sm:
            add(sm.group(1), am.group(1) if am else '')
            if len(items) >= limit:
                return items[:limit]
    for m in re.finditer(r'!\[([^\]]*)\]\(\s*([^)\s]+)(?:\s+["\'][^"\']*["\'])?\s*\)', text):
        add(m.group(2), m.group(1))
        if len(items) >= limit:
            break
    return items[:limit]


def extract_image_urls(content, limit=6):
    return [it['url'] for it in extract_image_entries(content, limit=limit)]


def resolve_local_upload_path(url):
    """把 `/static/uploads/...` 映射为服务器真实文件路径；越界或非本地上传路径返回 None。"""
    text = str(url or '').strip()
    if not text or text.startswith(('http://', 'https://', '//')):
        return None
    path_part = unquote(urlsplit(text).path)
    if not path_part.startswith('/static/uploads/'):
        return None
    rel = path_part[len('/static/uploads/'):]
    if not rel or '\x00' in rel:
        return None
    uploads_root = (Path(BASE_DIR) / 'static' / 'uploads').resolve()
    candidate = (uploads_root / rel).resolve()
    try:
        candidate.relative_to(uploads_root)
    except ValueError:
        return None
    return candidate


def encode_local_image_data_url(path, max_side=MAX_IMAGE_SIDE, max_raw_bytes=MAX_RAW_IMAGE_BYTES):
    """把本地图片文件缩放压成 JPEG data URL；非图片或超限失败返回 None。"""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        logger.warning('未安装 Pillow，无法把本地图片编码为模型输入')
        return None

    p = Path(path)
    try:
        if not p.is_file() or p.stat().st_size > 25 * 1024 * 1024:
            return None
        with Image.open(p) as im:
            if im.format not in ('JPEG', 'PNG', 'WEBP', 'GIF', 'BMP'):
                return None
            im.seek(0)
            im = ImageOps.exif_transpose(im)
            if im.mode in ('RGBA', 'LA') or (im.mode == 'P' and 'transparency' in im.info):
                rgba = im.convert('RGBA')
                bg = Image.new('RGB', rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                rgb = bg
            else:
                rgb = im.convert('RGB')

        for side, quality in ((max_side, 85), (max_side, 72), (960, 68)):
            resized = rgb.copy()
            resized.thumbnail((side, side), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            resized.save(buf, format='JPEG', quality=quality, optimize=True)
            raw = buf.getvalue()
            if len(raw) <= max_raw_bytes or (side == 960 and quality == 68):
                if len(raw) > 1_500_000:
                    return None
                return 'data:image/jpeg;base64,' + base64.b64encode(raw).decode('ascii')
    except Exception as exc:
        logger.info('本地图片编码失败 %s: %s', p.name if 'p' in locals() else '', exc)
    return None


def build_image_blocks(urls, max_count=MAX_IMAGES_PER_TURN):
    """把图片 URL 列表转为 OpenAI 多模态 `image_url` blocks。

    返回 (blocks, infos)：infos[i] 与 blocks[i] 对应 {url, kind, alt}，绝不把 base64 放进 infos。
    """
    blocks = []
    infos = []
    seen = set()
    for raw in urls or []:
        if len(blocks) >= max_count:
            break
        if isinstance(raw, dict):
            u = str(raw.get('url') or '').strip()
            alt = str(raw.get('alt') or '')[:120]
        else:
            u = str(raw or '').strip()
            alt = ''
        if not u or u in seen:
            continue
        seen.add(u)
        local_path = resolve_local_upload_path(u)
        if local_path is not None:
            data_url = encode_local_image_data_url(local_path)
            if not data_url:
                logger.info('跳过无法编码的本地图片: %s', u[:80])
                continue
            blocks.append({'type': 'image_url', 'image_url': {'url': data_url}})
            infos.append({'url': u, 'kind': 'local', 'alt': alt})
        elif u.startswith('http://') or u.startswith('https://'):
            blocks.append({'type': 'image_url', 'image_url': {'url': u}})
            infos.append({'url': u, 'kind': 'remote', 'alt': alt})
    return blocks, infos


def get_post_images_for_viewer(user_id, source_type, doc_id, limit=MAX_IMAGES_PER_TURN, viewer_role=None):
    """按查看者权限读取某篇 posts 记录里的图片条目 [{url, alt}]；无权限/无记录返回 None。

    source_type 支持 blog / note / knowledge（内部按 posts.post_type 区分，note 要求 type='note'）。
    """
    from backend.models import get_user_by_id, post_listing_visibility, get_db_context
    from backend.services.agent.search import _doc_allowed

    st = str(source_type or 'blog').strip().lower()
    if st not in ('blog', 'note', 'knowledge'):
        st = 'blog'
    post_type = 'knowledge' if st == 'knowledge' else 'blog'
    if viewer_role is None and user_id:
        viewer_role = (get_user_by_id(user_id) or {}).get('role')

    with get_db_context() as conn:
        row = conn.execute(
            'SELECT id, title, content, post_type, type, is_published, access_level, access_password, author_id '
            'FROM posts WHERE id = ? AND post_type = ? AND deleted_at IS NULL',
            (int(doc_id), post_type),
        ).fetchone()
    if not row:
        return None
    d = dict(row)
    if st == 'note' and d.get('type') != 'note':
        # note 显式查询时不误匹配普通文章；若 model 传错类型仍允许按真实 post_type 读到公开内容
        st = 'blog'
    if not _doc_allowed(d, user_id, viewer_role):
        return None
    if post_listing_visibility(d, user_id=user_id, role=viewer_role) != 'full':
        return None
    images = extract_image_entries(d.get('content') or '', limit=max(1, min(int(limit or 4), 8)))
    return {'id': d['id'], 'title': d.get('title') or '未命名记录', 'images': images}


def strip_images_from_messages(messages):
    """生成去掉图片块的 messages 副本（保留纯文本部分），用于模型拒收图片时的降级重试。"""
    cleaned = []
    for m in messages or []:
        item = dict(m)
        content = item.get('content')
        if isinstance(content, list):
            texts = []
            for part in content:
                if isinstance(part, dict) and part.get('type') == 'text' and part.get('text'):
                    texts.append(str(part['text']))
            item['content'] = '\n'.join(texts) if texts else '（此前附带的图片已省略）'
        cleaned.append(item)
    return cleaned


def messages_have_images(messages):
    for m in messages or []:
        content = m.get('content')
        if isinstance(content, list) and any(
            isinstance(part, dict) and part.get('type') == 'image_url' for part in content
        ):
            return True
    return False


def looks_like_vision_rejection(exc):
    """判断异常是否像“该模型/接口不支持 image_url 多模态输入”（区别于普通超时/网络错误）。"""
    status = getattr(exc, 'status_code', None)
    msg = str(exc or '').lower()
    if any(k in msg for k in ('image_url', 'image url', 'multimodal', 'multi-modal', 'vision model', '不支持图片', '不支持图像')):
        return True
    if status in (400, 404, 422) and ('image' in msg or 'vision' in msg or 'modalit' in msg):
        return True
    if 'invalid' in msg and 'content' in msg and 'image' in msg:
        return True
    return False


def build_multimodal_user_content(text, blocks):
    return [{'type': 'text', 'text': str(text or '')}] + list(blocks or [])
