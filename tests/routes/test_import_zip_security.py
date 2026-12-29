"""导入压缩包的路径安全测试。

``_safe_extract_zip`` 必须在解压前拦下目录穿越，避免上传的 ZIP
把文件写到工作目录之外。
"""

import zipfile

import pytest

from backend.routes.admin.import_export import _safe_extract_zip


def _make_zip(path, members):
    with zipfile.ZipFile(path, 'w') as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return path


class TestSafeExtractZip:

    def test_extracts_normal_members(self, tmp_path):
        archive = _make_zip(tmp_path / 'ok.zip', {
            'export/posts.json': '[]',
            'static/uploads/images/a.jpg': 'fake',
        })
        target = tmp_path / 'out'

        _safe_extract_zip(archive, target)

        assert (target / 'export/posts.json').read_text() == '[]'
        assert (target / 'static/uploads/images/a.jpg').read_text() == 'fake'

    @pytest.mark.parametrize('member', [
        '../evil.txt',
        '../../evil.txt',
        'export/../../evil.txt',
        '/etc/evil.txt',
    ])
    def test_rejects_path_traversal(self, tmp_path, member):
        archive = _make_zip(tmp_path / 'evil.zip', {member: 'pwned'})
        target = tmp_path / 'out'

        with pytest.raises(ValueError, match='非法路径'):
            _safe_extract_zip(archive, target)

        assert not (tmp_path / 'evil.txt').exists()
        assert not (tmp_path.parent / 'evil.txt').exists()

    def test_rejects_absolute_path_outside_root(self, tmp_path):
        archive = tmp_path / 'abs.zip'
        with zipfile.ZipFile(archive, 'w') as zf:
            info = zipfile.ZipInfo('/tmp/evil.txt')
            zf.writestr(info, 'pwned')
        target = tmp_path / 'out'

        with pytest.raises(ValueError):
            _safe_extract_zip(archive, target)

    def test_creates_nested_directories(self, tmp_path):
        archive = _make_zip(tmp_path / 'nested.zip', {'a/b/c/d.txt': 'deep'})
        target = tmp_path / 'out'

        _safe_extract_zip(archive, target)

        assert (target / 'a/b/c/d.txt').read_text() == 'deep'

    def test_raises_for_non_zip_file(self, tmp_path):
        broken = tmp_path / 'broken.zip'
        broken.write_bytes(b'not a zip')

        with pytest.raises(zipfile.BadZipFile):
            _safe_extract_zip(broken, tmp_path / 'out')
