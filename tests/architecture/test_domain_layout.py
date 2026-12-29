"""第三阶段领域归位与导入完整性的结构守护测试。"""

import ast
import importlib.util
from pathlib import Path

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)


def _backend_module_exists(mod):
    if not mod.startswith('backend'):
        return True
    p = PROJECT_ROOT.joinpath(*mod.split('.'))
    return p.with_suffix('.py').is_file() or (p / '__init__.py').is_file()


def test_companion_domain_layout_is_consolidated():
    ai_dir = PROJECT_ROOT / 'backend' / 'ai_services'
    assert not list(ai_dir.glob('companion*')), 'ai_services 下不应残留伴侣领域子包/模块'
    assert not (ai_dir / 'card_merger.py').exists()

    services_dir = PROJECT_ROOT / 'backend' / 'services'
    assert not list(services_dir.glob('companion_*')), 'services 根目录不应再平铺 companion_* 文件或子目录'

    companion = services_dir / 'companion'
    expected_entries = (
        '__init__.py', 'conversation.py', 'review.py', 'profile.py', 'user_profile.py',
        'decision.py', 'dream.py', 'memory', 'understanding', 'living', 'llm',
    )
    for entry in expected_entries:
        assert (companion / entry).exists(), f'缺少 {companion / entry}'

    assert not (PROJECT_ROOT / 'backend' / 'models' / 'companion_living.py').exists()
    assert (PROJECT_ROOT / 'backend' / 'models' / 'companion' / 'living.py').is_file()


def test_removed_module_paths_are_not_importable():
    removed = [
        'backend.services.companion_review', 'backend.services.companion_profile',
        'backend.services.companion_user_profile', 'backend.services.companion_decision',
        'backend.services.companion_dream', 'backend.services.companion_memory',
        'backend.services.companion_understanding', 'backend.services.companion_living',
        'backend.models.companion_living', 'backend.ai_services.companion',
        'backend.ai_services.companion_understanding', 'backend.ai_services.companion_memory',
        'backend.ai_services.card_merger',
    ]
    for mod in removed:
        assert importlib.util.find_spec(mod) is None, f'旧模块路径仍可导入: {mod}'


def test_models_facade_has_no_silent_all_collisions():
    import backend.models as models
    from backend.models import draft
    from backend.models.companion import living

    assert set(draft.__all__) <= set(models.__all__)
    assert set(living.__all__) <= set(models.__all__)

    # 门面文档约定：各聚合模块 __all__ 不重叠，否则后面的模块会静默覆盖同名函数
    total_exports = sum(len(mod.__all__) for mod in models._MODULES)
    assert total_exports == len(models.__all__), 'models 各子模块 __all__ 存在重名覆盖'


def test_all_static_backend_imports_resolve_to_existing_modules():
    """覆盖函数内部延迟 import（ast.walk 全树），防止移动模块后残留旧路径。"""
    violations = []
    for folder in ('backend', 'tests', 'scripts'):
        for path in (PROJECT_ROOT / folder).rglob('*.py'):
            module_rel = path.relative_to(PROJECT_ROOT).with_suffix('')
            parts = list(module_rel.parts)
            is_init = parts[-1] == '__init__'
            if is_init:
                parts = parts[:-1]
            current_module = '.'.join(parts)
            tree = ast.parse(path.read_text(encoding='utf-8'))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if not _backend_module_exists(alias.name):
                            violations.append(f'{path.relative_to(PROJECT_ROOT)}:{node.lineno} import {alias.name}')
                elif isinstance(node, ast.ImportFrom):
                    if node.level:
                        pkg = current_module if is_init else current_module.rpartition('.')[0]
                        import importlib.util as iu
                        resolved = iu.resolve_name('.' * node.level + (node.module or ''), pkg)
                    else:
                        resolved = node.module or ''
                    if not _backend_module_exists(resolved):
                        violations.append(f'{path.relative_to(PROJECT_ROOT)}:{node.lineno} from {resolved}')
    assert not violations, '存在指向不存在模块的 import：\n' + '\n'.join(violations[:40])
