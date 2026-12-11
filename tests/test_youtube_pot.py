import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services.video.platforms.youtube import pot as youtube_pot
from app.vendor.yt_dlp.extractor.youtube.pot._registry import _pot_providers
from app.vendor.yt_dlp.extractor.youtube.pot.provider import (
    PoTokenContext,
    PoTokenProviderError,
    PoTokenProviderRejectedRequest,
    PoTokenRequest,
)
from app.vendor.yt_dlp.networking.exceptions import TransportError


class _FakeLogger:
    def trace(self, message):
        pass

    def debug(self, message, *, once=False):
        pass

    def info(self, message, *, once=False):
        pass

    def warning(self, message, *, once=False):
        pass

    def error(self, message, cause=None):
        pass


class _FakeIE:
    def __init__(self, downloader):
        self._downloader = downloader

    def _search_regex(self, pattern, string, name, default=None):
        import re
        match = re.search(pattern, string)
        if not match:
            return default
        return match.group(1)


class BgUtilPotProviderTests(unittest.TestCase):
    def test_provider_is_registered_in_vendored_yt_dlp(self):
        youtube_pot.ensure_bgutil_pot_provider_registered()
        self.assertIn('BgUtilHTTP', _pot_providers.value)
        self.assertIs(_pot_providers.value['BgUtilHTTP'], youtube_pot.BgUtilHTTPPTP)

    def test_apply_options_preserves_visionos_when_pot_disabled(self):
        with patch.object(youtube_pot.settings, 'YOUTUBE_POT_BASE_URL', ''):
            guest_opts = {}
            self.assertFalse(youtube_pot.apply_youtube_pot_options(guest_opts, has_cookies=False))
            self.assertEqual(guest_opts['extractor_args']['youtube']['player_client'], ['visionos'])
            self.assertNotIn('youtubepot-bgutilhttp', guest_opts['extractor_args'])

            authed_opts = {}
            self.assertFalse(youtube_pot.apply_youtube_pot_options(authed_opts, has_cookies=True))
            self.assertNotIn('extractor_args', authed_opts)

    def test_apply_options_configures_http_provider_and_clients(self):
        with patch.object(youtube_pot.settings, 'YOUTUBE_POT_BASE_URL', 'http://bgutil-provider:4416/'), \
             patch.object(youtube_pot.settings, 'YOUTUBE_POT_PLAYER_CLIENTS', ''):
            guest_opts = {}
            self.assertTrue(youtube_pot.apply_youtube_pot_options(guest_opts, has_cookies=False))
            self.assertEqual(
                guest_opts['extractor_args']['youtubepot-bgutilhttp'],
                {'base_url': ['http://bgutil-provider:4416']},
            )
            self.assertEqual(
                guest_opts['extractor_args']['youtube']['player_client'],
                ['mweb', 'visionos'],
            )
            self.assertEqual(
                guest_opts['extractor_args']['youtube']['fetch_pot'],
                ['always'],
            )

            authed_opts = {}
            self.assertTrue(youtube_pot.apply_youtube_pot_options(authed_opts, has_cookies=True))
            self.assertEqual(
                authed_opts['extractor_args']['youtubepot-bgutilhttp'],
                {'base_url': ['http://bgutil-provider:4416']},
            )
            self.assertEqual(authed_opts['extractor_args']['youtube'], {'fetch_pot': ['always']})

    def test_apply_options_respects_custom_player_clients(self):
        with patch.object(youtube_pot.settings, 'YOUTUBE_POT_BASE_URL', 'http://127.0.0.1:4416'), \
             patch.object(youtube_pot.settings, 'YOUTUBE_POT_PLAYER_CLIENTS', 'web, mweb'):
            opts = {}
            self.assertTrue(youtube_pot.apply_youtube_pot_options(opts, has_cookies=False))
            self.assertEqual(opts['extractor_args']['youtube']['player_client'], ['web', 'mweb'])

    def test_provider_unavailable_when_base_url_unset(self):
        with patch.object(youtube_pot.settings, 'YOUTUBE_POT_BASE_URL', ''):
            provider = youtube_pot.BgUtilHTTPPTP(_FakeIE(MagicMock()), _FakeLogger(), {})
            self.assertFalse(provider.is_available())

    def test_request_pot_calls_ping_and_get_pot_without_proxy(self):
        captured = []

        def fake_urlopen(req):
            captured.append(req)
            if req.url.endswith('/ping'):
                return io.BytesIO(json.dumps({'version': '2.0.2', 'server_uptime': 12.3}).encode('utf-8'))
            if req.url.endswith('/get_pot'):
                return io.BytesIO(json.dumps({'poToken': 'MnFakePoTokenValue123456'}).encode('utf-8'))
            raise AssertionError(f'Unexpected URL: {req.url}')

        downloader = SimpleNamespace(urlopen=fake_urlopen)
        provider = youtube_pot.BgUtilHTTPPTP(
            _FakeIE(downloader),
            _FakeLogger(),
            {'base_url': ['http://127.0.0.1:4416/']},
        )
        request = PoTokenRequest(
            context=PoTokenContext.GVS,
            innertube_context={'client': {'clientName': 'MWEB', 'clientVersion': '2.20260708.05.00'}},
            internal_client_name='mweb',
            visitor_data='CgtWaXNpdG9yRGF0YQ%3D%3D',
            video_id='dQw4w9WgXcQ',
            request_proxy='http://proxy.example:8080',
        )

        response = provider.request_pot(request)
        self.assertEqual(response.po_token, 'MnFakePoTokenValue123456')
        self.assertEqual(len(captured), 2)

        ping_req, pot_req = captured
        self.assertEqual(ping_req.url, 'http://127.0.0.1:4416/ping')
        self.assertEqual(ping_req.proxies, {'all': None})

        self.assertEqual(pot_req.url, 'http://127.0.0.1:4416/get_pot')
        self.assertEqual(pot_req.proxies, {'all': None})
        sent_body = json.loads(pot_req.data.decode('utf-8'))
        self.assertEqual(sent_body['content_binding'], 'CgtWaXNpdG9yRGF0YQ%3D%3D')
        self.assertEqual(sent_body['proxy'], 'http://proxy.example:8080')
        self.assertEqual(sent_body['innertube_context']['client']['clientName'], 'MWEB')
        self.assertFalse(sent_body['bypass_cache'])

    def test_request_pot_rejects_on_unreachable_server_or_major_mismatch(self):
        downloader = SimpleNamespace(urlopen=MagicMock(side_effect=TransportError('connection refused')))
        provider = youtube_pot.BgUtilHTTPPTP(
            _FakeIE(downloader),
            _FakeLogger(),
            {'base_url': ['http://127.0.0.1:4416']},
        )
        request = PoTokenRequest(
            context=PoTokenContext.GVS,
            innertube_context={'client': {'clientName': 'MWEB'}},
            internal_client_name='mweb',
            visitor_data='visitor-1',
        )
        with self.assertRaises(PoTokenProviderRejectedRequest):
            provider.request_pot(request)
        self.assertFalse(provider.is_available())

        mismatch_downloader = SimpleNamespace(
            urlopen=MagicMock(return_value=io.BytesIO(json.dumps({'version': '1.2.2'}).encode('utf-8')))
        )
        mismatch_provider = youtube_pot.BgUtilHTTPPTP(
            _FakeIE(mismatch_downloader),
            _FakeLogger(),
            {'base_url': ['http://127.0.0.1:4416']},
        )
        with self.assertRaises(PoTokenProviderRejectedRequest):
            mismatch_provider.request_pot(request)

    def test_request_pot_raises_provider_error_when_server_returns_error(self):
        responses = [
            io.BytesIO(json.dumps({'version': '2.0.2'}).encode('utf-8')),
            io.BytesIO(json.dumps({'error': 'BotGuard failed'}).encode('utf-8')),
        ]
        downloader = SimpleNamespace(urlopen=MagicMock(side_effect=responses))
        provider = youtube_pot.BgUtilHTTPPTP(
            _FakeIE(downloader),
            _FakeLogger(),
            {'base_url': ['http://127.0.0.1:4416']},
        )
        request = PoTokenRequest(
            context=PoTokenContext.GVS,
            innertube_context={'client': {'clientName': 'WEB'}},
            internal_client_name='web',
            visitor_data='visitor-2',
        )
        with self.assertRaises(PoTokenProviderError):
            provider.request_pot(request)
