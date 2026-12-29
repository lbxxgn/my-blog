"""测试目录布局与 unit/integration 标记分区守护测试。"""

import re
from pathlib import Path

PROJECT_ROOT = next(
    p for p in Path(__file__).resolve().parents if (p / 'pyproject.toml').is_file()
)
TESTS_ROOT = PROJECT_ROOT / 'tests'


def test_no_test_files_flattened_in_tests_root():
    assert not list(TESTS_ROOT.glob('test_*.py')), '测试文件应归入 tests/<领域或层>/ 子目录'


def test_every_test_directory_is_a_python_package():
    for subdir in TESTS_ROOT.iterdir():
        if subdir.is_dir() and list(subdir.rglob('test_*.py')):
            assert (subdir / '__init__.py').is_file(), f'{subdir} 含测试文件但缺少 __init__.py'


def test_no_priority_or_phase_named_test_files():
    bad_re = re.compile(r'(test_p\d|phase\d|bugfix|_p0\.py$|_p3\.py$)')
    offenders = [p.name for p in TESTS_ROOT.rglob('test_*.py') if bad_re.search(p.name)]
    assert not offenders, f'测试文件应按职责命名而非批次/优先级: {offenders}'


def test_no_stale_manual_script_reference_outside_archive():
    stale = []
    for folder in ('backend', 'tests', 'scripts', 'frontend/src', 'docs/development', 'docs/admin'):
        for p in (PROJECT_ROOT / folder).rglob('*'):
            if p.is_file() and p.suffix in ('.py', '.md', '.ts', '.tsx', '.sh', '.txt') and p.stat().st_size < 2_000_000:
                if ('e2e' + '_kb_' + 'editor') in p.read_text(encoding='utf-8', errors='ignore'):
                    stale.append(str(p.relative_to(PROJECT_ROOT)))
    assert not stale, f'非归档位置仍引用已收编的脚本文档: {stale}'


class _FakeMarker:
    def __init__(self, name):
        self.name = name


class _FakeItem:
    def __init__(self, fixturenames=(), markers=()):
        self.fixturenames = list(fixturenames)
        self._markers = {m: _FakeMarker(m) for m in markers}
        self.keywords = dict(self._markers)

    def get_closest_marker(self, name):
        return self._markers.get(name)

    def add_marker(self, marker):
        self._markers[marker.name] = marker
        self.keywords[marker.name] = marker


def test_unit_integration_markers_partition_non_e2e_items():
    from tests.conftest import pytest_collection_modifyitems

    client_item = _FakeItem(fixturenames=['client', 'temp_db'])
    pure_item = _FakeItem(fixturenames=['tmp_path'])
    explicit_int = _FakeItem(fixturenames=['monkeypatch'], markers=['integration'])
    e2e_item = _FakeItem(fixturenames=['page'], markers=['e2e'])
    items = [client_item, pure_item, explicit_int, e2e_item]

    pytest_collection_modifyitems(None, items)

    for item in items[:3]:
        is_unit = 'unit' in item.keywords
        is_integration = 'integration' in item.keywords
        assert is_unit != is_integration, '非 e2e 用例必须有且仅有一个 unit/integration 标记'
    assert 'integration' in client_item.keywords and 'unit' not in client_item.keywords
    assert 'unit' in pure_item.keywords and 'integration' not in pure_item.keywords
    assert 'integration' in explicit_int.keywords and 'unit' not in explicit_int.keywords
    assert 'unit' not in e2e_item.keywords and 'integration' not in e2e_item.keywords
