"""Tests for Google OAuth refresh-token handling."""
import json
import unittest
from email.message import Message

from arena_worker.google_oauth import (
    DRIVE_READONLY_SCOPE,
    OAuthConfigurationError,
    OAuthRefreshError,
    GoogleOAuthRefreshTokenProvider,
)


class FakeResponse:
    def __init__(self, payload, url="https://oauth2.googleapis.com/token"):
        self.payload = json.dumps(payload).encode()
        self.headers = Message()
        self.url = url

    def read(self, amount=-1):
        return self.payload if amount < 0 else self.payload[:amount]

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeOpener:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=30):
        self.requests.append(request)
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class GoogleOAuthRefreshTokenProviderTests(unittest.TestCase):
    def credentials(self):
        return {
            "client_id": "client-id",
            "client_secret": "client-secret",
            "refresh_token": "refresh-token",
        }

    def test_requires_all_credentials(self):
        with self.assertRaises(OAuthConfigurationError):
            GoogleOAuthRefreshTokenProvider(client_id="id", client_secret="", refresh_token="refresh")

    def test_refreshes_and_caches_access_token_in_memory(self):
        clock = FakeClock()
        opener = FakeOpener([FakeResponse({
            "access_token": "short-lived-access-token",
            "token_type": "Bearer",
            "expires_in": 3600,
        })])
        provider = GoogleOAuthRefreshTokenProvider(
            **self.credentials(), opener=opener, clock=clock
        )
        self.assertEqual(provider.get_access_token(), "short-lived-access-token")
        self.assertEqual(provider.get_access_token(), "short-lived-access-token")
        self.assertEqual(len(opener.requests), 1)
        request = opener.requests[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Content-type"), "application/x-www-form-urlencoded")
        self.assertNotIn("refresh-token", request.full_url)
        self.assertIn("grant_type=refresh_token", request.data.decode())

    def test_refreshes_again_before_cached_token_expires(self):
        clock = FakeClock()
        opener = FakeOpener([
            FakeResponse({"access_token": "first-token", "token_type": "Bearer", "expires_in": 3600}),
            FakeResponse({"access_token": "second-token", "token_type": "Bearer", "expires_in": 3600}),
        ])
        provider = GoogleOAuthRefreshTokenProvider(
            **self.credentials(), opener=opener, clock=clock
        )
        self.assertEqual(provider.get_access_token(), "first-token")
        clock.advance(3550)
        self.assertEqual(provider.get_access_token(), "second-token")
        self.assertEqual(len(opener.requests), 2)

    def test_rejects_invalid_token_response(self):
        for payload in (
            {},
            {"access_token": "x", "token_type": "MAC", "expires_in": 3600},
            {"access_token": "x", "token_type": "Bearer", "expires_in": 30},
            {"access_token": "x y", "token_type": "Bearer", "expires_in": 3600},
            {"access_token": "x", "token_type": None, "expires_in": 3600},
        ):
            with self.subTest(payload=payload):
                provider = GoogleOAuthRefreshTokenProvider(
                    **self.credentials(), opener=FakeOpener([FakeResponse(payload)]),
                    clock=FakeClock()
                )
                with self.assertRaises(OAuthRefreshError):
                    provider.get_access_token()

    def test_rejects_non_https_oauth_endpoint_response(self):
        provider = GoogleOAuthRefreshTokenProvider(
            **self.credentials(),
            opener=FakeOpener([FakeResponse(
                {"access_token": "token", "token_type": "Bearer", "expires_in": 3600},
                url="http://oauth2.googleapis.com/token",
            )]),
            clock=FakeClock(),
        )
        with self.assertRaises(OAuthRefreshError):
            provider.get_access_token()


if __name__ == "__main__":
    unittest.main()
