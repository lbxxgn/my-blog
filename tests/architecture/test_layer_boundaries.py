"""架构分层守护：防止路由/服务边界在后续迭代中再次腐化。"""

import ast
from pathlib import Path

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)


def _module_name_for(path):
    rel = path.relative_to(PROJECT_ROOT).with_suffix('')
    parts = list(rel.parts)
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def _is_private(name):
    return name.startswith('_') and not (name.startswith('__') and name.endswith('__'))


def test_services_never_import_routes():
    violations = []
    for path in (PROJECT_ROOT / 'backend' / 'services').rglob('*.py'):
        module_name = _module_name_for(path)
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.ImportFrom):
                if node.level:
                    base = module_name if path.name == '__init__.py' else module_name.rpartition('.')[0]
                    base_parts = base.split('.')
                    keep = len(base_parts) - (node.level - 1)
                    resolved = '.'.join(base_parts[:keep] + ([node.module] if node.module else []))
                else:
                    resolved = node.module or ''
                targets.append(resolved)
            elif isinstance(node, ast.Import):
                targets.extend(alias.name for alias in node.names)
            for target in targets:
                if target == 'backend.routes' or target.startswith('backend.routes.'):
                    violations.append(f'{path.relative_to(PROJECT_ROOT)}:{node.lineno} -> {target}')
    assert not violations, 'services 层不得反向依赖 routes 层：\n' + '\n'.join(violations)


def test_no_cross_route_package_private_imports():
    """禁止 routes/<包A> 从 routes/<包B> 导入下划线私有函数；同包内共享不在此列。"""
    routes_root = PROJECT_ROOT / 'backend' / 'routes'
    violations = []
    for path in routes_root.rglob('*.py'):
        module_name = _module_name_for(path)
        # 顶层路由子包名，例如 backend.routes.admin.posts -> admin
        parts = module_name.split('.')
        own_group = '.'.join(parts[:3])
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            privates = [a.name for a in node.names if _is_private(a.name)]
            if not privates:
                continue
            if node.level:
                base = module_name if path.name == '__init__.py' else module_name.rpartition('.')[0]
                base_parts = base.split('.')
                keep = len(base_parts) - (node.level - 1)
                resolved = '.'.join(base_parts[:keep] + ([node.module] if node.module else []))
            else:
                resolved = node.module or ''
            if resolved == 'backend.routes' or resolved.startswith('backend.routes.'):
                target_group = '.'.join(resolved.split('.')[:3])
                # 从包本身导入共享蓝图（如 from backend.routes import admin_bp）不算私有跨包耦合
                if target_group != own_group and resolved != 'backend.routes':
                    violations.append(
                        f'{path.relative_to(PROJECT_ROOT)}:{node.lineno} -> {resolved} {privates}'
                    )
    assert not violations, '跨路由子包私有引用：\n' + '\n'.join(violations)


def test_route_package_init_files_only_wire_blueprints():
    offenders = []
    for path in (PROJECT_ROOT / 'backend' / 'routes').rglob('__init__.py'):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        defs = [
            n.name for n in tree.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        if defs:
            offenders.append(f'{path.relative_to(PROJECT_ROOT)}: {defs}')
    assert not offenders, '路由包 __init__.py 不应定义业务/路由函数：\n' + '\n'.join(offenders)
