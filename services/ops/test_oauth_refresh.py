"""Test hợp đồng ``oauth_refresh``: phân loại lỗi và không lộ bí mật.

Transport giả: không gọi mạng, không có token thật. Trọng tâm là các nhánh *hợp đồng*
mà Analyst và Publisher cùng dựa vào: mọi lỗi đều là ``OAuthRefreshError`` (hoặc lớp con
tạm thời), kể cả khi transport trả mã HTTP không phải số.
"""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import oauth_refresh
from oauth_refresh import (
    OAuthRefreshError,
    OAuthRefreshTransientError,
    refresh_access_token,
)

REFRESH_TOKEN = 'refresh-token-value'
CLIENT_ID = 'client-id'
CLIENT_SECRET = 'client-secret-value'
TOKEN_URI = 'https://oauth2.googleapis.com/token'


class ScriptedTransport:
    """Trả đúng một phản hồi; ghi lại lời gọi."""

    def __init__(self, status=200, body=b'{"access_token": "ya29.token"}', raises=None):
        self.status = status
        self.body = body
        self.raises = raises
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body, timeout))
        if self.raises is not None:
            raise self.raises
        return self.status, {}, self.body


class RefreshAccessTokenTest(unittest.TestCase):
    def refresh(self, transport):
        return refresh_access_token(
            REFRESH_TOKEN,
            CLIENT_ID,
            CLIENT_SECRET,
            transport=transport,
            token_uri=TOKEN_URI,
        )

    def test_success_returns_token_and_expiry_without_leaking_secrets(self):
        tokens = self.refresh(
            ScriptedTransport(
                body=json.dumps(
                    {'access_token': 'ya29.token', 'expires_in': 3600}
                ).encode('utf-8')
            )
        )

        self.assertEqual(tokens.access_token, 'ya29.token')
        self.assertEqual(tokens.expires_in, 3600.0)
        for secret in ('ya29.token', REFRESH_TOKEN, CLIENT_SECRET):
            self.assertNotIn(secret, repr(tokens))
            self.assertNotIn(secret, str(tokens))

    def test_non_integer_status_raises_classified_error(self):
        for status in (None, '403', 403.0, True):
            with self.subTest(status=status):
                with self.assertRaises(OAuthRefreshError) as caught:
                    self.refresh(ScriptedTransport(status=status))
                self.assertIn('mã HTTP', str(caught.exception))

    def test_invalid_grant_is_permanent(self):
        for status in (400, 401):
            with self.subTest(status=status):
                with self.assertRaises(OAuthRefreshError) as caught:
                    self.refresh(ScriptedTransport(status=status))
                self.assertNotIsInstance(
                    caught.exception, OAuthRefreshTransientError
                )
                self.assertIn(str(status), str(caught.exception))

    def test_server_errors_are_transient(self):
        for status in (408, 429, 500, 503):
            with self.subTest(status=status):
                with self.assertRaises(OAuthRefreshTransientError):
                    self.refresh(ScriptedTransport(status=status))

    def test_network_error_is_transient_and_sanitized(self):
        transport = ScriptedTransport(raises=ConnectionError(REFRESH_TOKEN))
        with self.assertRaises(OAuthRefreshTransientError) as caught:
            self.refresh(transport)
        self.assertNotIn(REFRESH_TOKEN, str(caught.exception))
        self.assertIn('ConnectionError', str(caught.exception))

    def test_unusable_body_is_permanent(self):
        for body in (b'not json', b'[]', b'{"expires_in": 3600}'):
            with self.subTest(body=body):
                with self.assertRaises(OAuthRefreshError):
                    self.refresh(ScriptedTransport(body=body))


if __name__ == '__main__':
    unittest.main()
