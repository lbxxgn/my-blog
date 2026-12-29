"""敏感配置加密工具（secret_box）单元测试。

覆盖 API Key 静态加密的往返、幂等、历史明文兼容、篡改与密钥变更。
"""

import pytest

import backend.config as config
from backend.utils import secret_box


class TestEncryptDecrypt:
    """加解密往返与兼容行为。"""

    def test_roundtrip(self):
        token = secret_box.encrypt_secret('sk-abc123')

        assert token != 'sk-abc123'
        assert token.startswith('enc:v1:')
        assert secret_box.decrypt_secret(token) == 'sk-abc123'

    @pytest.mark.parametrize('value', [None, ''])
    def test_empty_values_pass_through(self, value):
        assert secret_box.encrypt_secret(value) == value
        assert secret_box.decrypt_secret(value) == value

    def test_encrypt_is_idempotent(self):
        once = secret_box.encrypt_secret('sk-abc123')

        assert secret_box.encrypt_secret(once) == once

    def test_legacy_plaintext_is_returned_unchanged(self):
        assert secret_box.decrypt_secret('legacy-plaintext-key') == 'legacy-plaintext-key'

    def test_non_ascii_value_roundtrip(self):
        token = secret_box.encrypt_secret('密钥-🎉')

        assert secret_box.decrypt_secret(token) == '密钥-🎉'

    def test_tampered_token_returns_empty_string(self):
        token = secret_box.encrypt_secret('sk-abc123')
        tampered = token[:-4] + 'AAAA'

        assert tampered != token
        assert secret_box.decrypt_secret(tampered) == ''

    def test_token_cannot_be_decrypted_with_another_secret_key(self, monkeypatch):
        token = secret_box.encrypt_secret('sk-abc123')
        monkeypatch.setattr(config, 'SECRET_KEY', 'another-secret-key')

        assert secret_box.decrypt_secret(token) == ''


class TestIsEncrypted:
    """密文前缀识别。"""

    def test_encrypted_value(self):
        assert secret_box.is_encrypted(secret_box.encrypt_secret('x')) is True

    @pytest.mark.parametrize('value', ['plain', '', None, 123])
    def test_non_encrypted_values(self, value):
        assert secret_box.is_encrypted(value) is False


class TestMaskSecret:
    """界面展示用的掩码，不能泄露完整明文。"""

    def test_long_secret_keeps_last_four(self):
        assert secret_box.mask_secret('sk-123456789') == '****6789'

    @pytest.mark.parametrize('value', ['abc', 'abcd'])
    def test_short_secret_is_fully_masked(self, value):
        assert secret_box.mask_secret(value) == '****'

    def test_encrypted_secret_is_masked(self):
        token = secret_box.encrypt_secret('sk-abcdefgh')

        assert secret_box.mask_secret(token) == '****efgh'

    @pytest.mark.parametrize('value', [None, ''])
    def test_empty_secret_returns_empty(self, value):
        assert secret_box.mask_secret(value) == ''

    def test_undecryptable_secret_returns_empty(self, monkeypatch):
        token = secret_box.encrypt_secret('sk-abcdefgh')
        monkeypatch.setattr(config, 'SECRET_KEY', 'another-secret-key')

        assert secret_box.mask_secret(token) == ''
