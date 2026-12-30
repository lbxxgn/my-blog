"""守护 pip-audit 临时豁免前提的回归测试。

CI 的 ``audit`` job 豁免了 ``GHSA-g75f-g53v-794x``（bleach linkify 邮箱解析 ReDoS）。
该豁免成立的唯一前提是项目从不调用 ``bleach.linkify``（尤其是 ``parse_email=True``）。
一旦未来代码或模板引入 linkify 用法，本测试会立即失败，提醒开发者重新评估豁免。
"""
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

SCAN_DIRS = ('backend', 'scripts', 'static/js', 'templates', 'frontend/src', 'extensions')
SCAN_SUFFIXES = {'.py', '.js', '.ts', '.tsx', '.html'}

# 匹配 linkify( 调用（含 bleach.linkify、模块别名.linkify）或 parse_email=True 传参
LINKIFY_CALL_RE = re.compile(r'\blinkify\s*\(|parse_email\s*=\s*True')
IGNORE_DIRS = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', '.npm-cache', 'dist', 'build'}


def test_bleach_linkify_is_never_used_in_project():
    offenders = []
    for sub in SCAN_DIRS:
        base = PROJECT_ROOT / sub
        if not base.exists():
            continue
        for path in base.rglob('*'):
            if not path.is_file() or path.suffix not in SCAN_SUFFIXES:
                continue
            if IGNORE_DIRS & set(path.relative_to(PROJECT_ROOT).parts):
                continue
            for lineno, line in enumerate(path.read_text(encoding='utf-8', errors='ignore').splitlines(), 1):
                stripped = line.strip()
                # 跳过纯注释说明（测试自身的说明字符串不在扫描目录内）
                if stripped.startswith(('#', '//', '*')):
                    continue
                if LINKIFY_CALL_RE.search(line):
                    offenders.append(f'{path.relative_to(PROJECT_ROOT)}:{lineno}: {stripped[:100]}')
    assert not offenders, (
        '项目引入了 bleach.linkify / parse_email 用法，'
        'CI 中 GHSA-g75f-g53v-794x 的豁免前提不再成立，请移除豁免并升级 bleach：\n'
        + '\n'.join(offenders)
    )


def test_ci_audit_exemptions_are_documented():
    ci_text = (PROJECT_ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
    assert 'GHSA-g75f-g53v-794x' in ci_text
    assert 'bleach.linkify' in ci_text, 'ci.yml 中需写明豁免该公告的原因（未使用 linkify）'
