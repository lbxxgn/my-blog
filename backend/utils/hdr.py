"""HDR 照片（gain map）识别与 HDR 母版文件约定。

iPhone 拍的 HEIC 照片通常带 Apple 的 HDR gain map，Safari 27（iOS 27）能直接
把它渲染成 HDR。历史上传流程会把 HEIC 重新编码成 8 位 JPEG，gain map 随之丢失，
照片在 HDR 屏上退化成普通 SDR。

为了不丢 HDR，同时不影响其它浏览器，上传时保留一份原始文件作为「HDR 母版」，
和兼容版放在同一目录：

    images/20260101-120000-ab12cd34.jpg       兼容版（JPEG，给旧浏览器 / 缩略图）
    images/20260101-120000-ab12cd34-hdr.heic  HDR 母版（原始字节，给 Safari 27）

正文渲染时用 ``<picture>`` 把母版作为 ``image/heic`` / ``image/avif`` 源交给支持的
浏览器，不支持的浏览器继续用优化后的 WebP。约定用文件名后缀 ``-hdr`` 识别母版，
因此不需要改数据库结构。
"""

from pathlib import Path

__all__ = [
    'HDR_MASTER_SUFFIX',
    'HDR_MIME_TYPES',
    'HDR_SOURCE_TYPES',
    'has_hdr_gain_map',
    'hdr_mime_type',
    'hdr_master_path_for',
    'write_hdr_master',
]

HDR_MASTER_SUFFIX = '-hdr'

# 可以作为 HDR 母版的容器（浏览器原生解码）
HDR_MIME_TYPES = {
    '.heic': 'image/heic',
    '.heif': 'image/heif',
    '.avif': 'image/avif',
}
HDR_SOURCE_TYPES = tuple(HDR_MIME_TYPES)

# gain map 在容器里的标志性字符串：
# - Apple HEIC：urn:com:apple:photo:2020:aux:hdrgainmap / hdrgainmap
# - ISO 21496-1（AVIF / HEIC）：urn:iso:std:iso:ts:21496:-1
# - Google / Adobe Ultra HDR（JPEG）：XMP 命名空间 ns.adobe.com/hdr-gain-map 与 hdrgm:
_GAIN_MAP_MARKERS = (
    b'hdrgainmap',
    b'urn:com:apple:photo:2020:aux:hdrgainmap',
    b'urn:iso:std:iso:ts:21496:-1',
    b'ns.adobe.com/hdr-gain-map',
    b'hdrgm',
)

# 头部扫描范围：HEIC 的 meta box、JPEG 的 XMP 都在文件前部
_HEAD_SCAN_BYTES = 4 * 1024 * 1024
# 尾部再扫一段，兼容把 XMP 写在文件末尾的 JPEG
_TAIL_SCAN_BYTES = 1024 * 1024


def has_hdr_gain_map(source):
    """判断图片是否带 HDR gain map。

    ``source`` 可以是文件路径，也可以是原始字节串（上传时还没落盘）。

    只做容器级字符串扫描，不依赖 libheif / libavif 的 gain map API——
    Pillow 目前拿不到增益图信息，而扫描足以判断「这张图有 HDR」，具体渲染交给浏览器。
    """
    try:
        if isinstance(source, (bytes, bytearray, memoryview)):
            data = bytes(source)
            if _contains_marker(data[:_HEAD_SCAN_BYTES]):
                return True
            return len(data) > _HEAD_SCAN_BYTES and _contains_marker(data[-_TAIL_SCAN_BYTES:])
    except Exception:
        return False

    try:
        path = Path(source)
        size = path.stat().st_size
        with path.open('rb') as fh:
            head = fh.read(min(size, _HEAD_SCAN_BYTES))
            tail = b''
            if size > _HEAD_SCAN_BYTES:
                fh.seek(max(0, size - _TAIL_SCAN_BYTES))
                tail = fh.read(_TAIL_SCAN_BYTES)
        return _contains_marker(head) or _contains_marker(tail)
    except Exception:
        return False


def _contains_marker(chunk):
    if not chunk:
        return False
    lowered = chunk.lower()
    return any(marker in lowered for marker in _GAIN_MAP_MARKERS)


def hdr_mime_type(suffix):
    """返回容器对应的 MIME；不是可当 HDR 母版的格式时返回 None。"""
    return HDR_MIME_TYPES.get(str(suffix or '').lower())


def hdr_master_path_for(image_path):
    """按 ``-hdr`` 约定找出兼容版对应的 HDR 母版；没有则返回 None。

    兼容版本身就叫 ``xxx-hdr.avif`` 时（AVIF 直接作为原图），它自己就是母版。
    """
    try:
        path = Path(image_path)
    except Exception:
        return None

    if path.stem.endswith(HDR_MASTER_SUFFIX) and hdr_mime_type(path.suffix):
        return path if path.exists() else None

    for suffix in HDR_SOURCE_TYPES:
        candidate = path.with_name(f'{path.stem}{HDR_MASTER_SUFFIX}{suffix}')
        if candidate.exists():
            return candidate
    return None


def write_hdr_master(image_path, content, suffix):
    """把 HDR 母版写到兼容版旁边，返回母版路径；失败返回 None。"""
    try:
        primary = Path(image_path)
        ext = str(suffix or '').lstrip('.').lower()
        if not ext:
            return None
        master = primary.with_name(f'{primary.stem}{HDR_MASTER_SUFFIX}.{ext}')
        master.write_bytes(content)
        return master
    except Exception:
        return None
