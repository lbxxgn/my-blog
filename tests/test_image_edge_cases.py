import io


class TestImageUploadEdgeCases:
    """图像上传边界测试"""

    def _upload(self, client, admin_user, filename, payload):
        with client.session_transaction() as sess:
            sess['user_id'] = admin_user['id']

        return client.post(
            '/admin/upload',
            data={'image': (io.BytesIO(payload), filename)},
            content_type='multipart/form-data'
        )

    def test_upload_corrupted_image(self, client, admin_user):
        """损坏的图片数据应被拒绝"""
        response = self._upload(client, admin_user, 'test.jpg', b'not a valid image')
        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_upload_image_with_long_filename(self, client, admin_user):
        """超长文件名不应导致 500，无效内容返回明确错误"""
        response = self._upload(client, admin_user, 'a' * 200 + '.jpg', b'fake image data')
        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_upload_image_with_special_chars_in_filename(self, client, admin_user):
        """特殊字符文件名不应导致 500，无效内容返回明确错误"""
        response = self._upload(client, admin_user, 'image with spaces & symbols !@#$.jpg', b'fake image data')
        assert response.status_code == 400
        assert response.get_json()['success'] is False

    def test_upload_zero_byte_image(self, client, admin_user):
        """0 字节图片应被拒绝"""
        response = self._upload(client, admin_user, 'empty.jpg', b'')
        assert response.status_code == 400
        assert response.get_json()['success'] is False