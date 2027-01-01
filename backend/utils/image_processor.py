"""
图片处理服务

提供图片压缩、缩略图生成、格式转换等功能
"""

import os
from pathlib import Path
from PIL import Image
import hashlib
from typing import Optional
import logging

logger = logging.getLogger(__name__)

# 配置
IMAGE_QUALITY = 85  # WebP 压缩质量

# 图片尺寸定义：按宽度分档（像素）。只限制宽度，高度按原图比例缩放（不放大），
# 避免竖图被固定高度上限压窄（旧 600x400 外框曾把 1170x2532 手机截图压成 185px 宽）。
# thumbnail 额外保留高度上限，仅供灯箱缩略图条等小方图场景。
IMAGE_SIZES = {
    'thumbnail': (300, 300),
    'medium': (720, None),
    'large': (1280, None),
    'feed': (1920, None),
}


def resize_to_size(img: Image.Image, max_width: int,
                   max_height: Optional[int] = None) -> Image.Image:
    """按目标宽度等比例缩放图片，不放大，可选高度上限。

    Args:
        img: 原始图片（PIL Image）
        max_width: 目标宽度上限
        max_height: 目标高度上限；为 None 时不限制高度

    Returns:
        缩放后的新图片
    """
    if img.width <= 0 or img.height <= 0:
        return img.copy()

    width = min(int(max_width), img.width) if max_width else img.width
    height = max(1, round(img.height * width / img.width))

    if max_height and height > max_height:
        height = max(1, int(max_height))
        width = max(1, round(img.width * height / img.height))

    if (width, height) == img.size:
        return img.copy()
    return img.resize((width, height), Image.Resampling.LANCZOS)



def get_image_hash(image_path: str) -> str:
    """
    计算图片的哈希值（用于去重）

    Args:
        image_path: 图片路径

    Returns:
        str: MD5哈希值
    """
    hash_md5 = hashlib.md5()
    with open(image_path, 'rb') as f:
        for chunk in iter(lambda: f.read(4096), b''):
            hash_md5.update(chunk)
    return hash_md5.hexdigest()


def generate_image_sizes(image_path: str, output_dir: str) -> dict:
    """
    生成多种尺寸的图片

    Args:
        image_path: 原始图片路径
        output_dir: 输出目录

    Returns:
        dict: 各尺寸图片的路径
        {
            'original': '原图路径',
            'thumbnail': 'path/to/thumbnail.webp',   # 最大 300x300
            'medium': 'path/to/medium.webp',         # 最大宽 720
            'large': 'path/to/large.webp',           # 最大宽 1280
            'feed': 'path/to/feed.webp',             # 最大宽 1920
        }
    """
    try:
        # 确保输出目录存在
        os.makedirs(output_dir, exist_ok=True)

        # 从原始文件名中提取hash（格式：timestamp_hash.ext）
        # 使用与原图相同的hash，以便能找到对应的原图文件
        filename = os.path.basename(image_path)
        if '_' in filename:
            # 提取时间戳和hash之间的部分，或者文件名的基础部分
            parts = filename.rsplit('.', 1)[0]  # 去掉扩展名
            if '_' in parts:
                # 使用最后一个下划线后的部分作为hash
                file_hash = parts.rsplit('_', 1)[-1]
            else:
                # 如果没有下划线，使用内容MD5
                file_hash = get_image_hash(image_path)
        else:
            file_hash = get_image_hash(image_path)

        base_path = os.path.join(output_dir, file_hash)

        result = {
            'original': image_path,
            'thumbnail': None,
            'medium': None,
            'large': None,
            'feed': None
        }

        # 打开原始图片
        with Image.open(image_path) as img:
            # 转换为RGB
            if img.mode != 'RGB':
                img = img.convert('RGB')

            # 生成各种尺寸（按宽度分档，高度按比例）
            for size_name, (max_width, max_height) in IMAGE_SIZES.items():
                img_copy = resize_to_size(img, max_width, max_height)

                # 先写临时文件再原子替换，避免重建优化图时线上读到半张图
                output_path = f"{base_path}_{size_name}.webp"
                tmp_path = f"{output_path}.{os.getpid()}.tmp"
                try:
                    img_copy.save(tmp_path, 'WEBP', quality=IMAGE_QUALITY)
                    os.replace(tmp_path, output_path)
                finally:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)

                result[size_name] = output_path
                logger.debug(f'Generated {size_name}: {output_path} ({img_copy.width}x{img_copy.height})')

        return result

    except Exception as e:
        logger.error(f'Error generating image sizes: {e}')
        return {
            'original': image_path,
            'thumbnail': None,
            'medium': None,
            'large': None,
            'feed': None,
        }


def get_image_info(image_path: str) -> dict:
    """
    获取图片信息

    Args:
        image_path: 图片路径

    Returns:
        dict: 图片信息
    """
    try:
        with Image.open(image_path) as img:
            return {
                'width': img.width,
                'height': img.height,
                'format': img.format,
                'mode': img.mode,
                'size_bytes': os.path.getsize(image_path),
                'size_mb': os.path.getsize(image_path) / (1024 * 1024)
            }
    except Exception as e:
        logger.error(f'Error getting image info: {e}')
        return None


def is_image_file(filename: str) -> bool:
    """
    检查是否为图片文件

    Args:
        filename: 文件名

    Returns:
        bool: 是否为图片
    """
    image_extensions = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.avif', '.heic', '.heif', '.svg'}
    return Path(filename).suffix.lower() in image_extensions


def get_image_url(image_path: str, size: Optional[str] = None) -> str:
    """
    获取图片URL（用于响应式图片）

    Args:
        image_path: 图片路径
        size: 尺寸类型 (thumbnail/medium/large)

    Returns:
        str: 图片URL
    """
    path = Path(image_path)

    # 如果是WebP图片且有不同尺寸
    if path.suffix == '.webp':
        if size and f'_{size}' in path.stem:
            # 返回指定尺寸的图片
            return f"/static/uploads/{path.name}"
        else:
            # 返回原图片或默认尺寸
            return f"/static/uploads/{path.name}"

    # 非WebP图片，返回原路径
    return f"/static/uploads/{path.name}"
