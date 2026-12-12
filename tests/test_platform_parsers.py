import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from app.services import video
from app.services.video.platforms import bilibili, registry, tencent, xiaohongshu
from app.services.video.platforms.base import ParsedFormat, ParsedVideo, ParserError, PlatformParser
from app.services.video.runtime import VideoParseError


def run(coro):
    return asyncio.run(coro)


def mock_client(handler):
    """Patch PlatformParser.client so parsers talk to an in-memory transport."""
    def factory(self, **kwargs):
        kwargs.setdefault('headers', self.download_headers)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs)
    return patch.object(PlatformParser, 'client', factory)


class DemoParser(PlatformParser):
    name = 'demo'
    hosts = frozenset({'demo.test'})
    referer = 'https://demo.test/'

    def __init__(self, outcome):
        self.outcome = outcome

    async def parse(self, url):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


class FrameworkTests(unittest.TestCase):
    def test_builtin_parsers_are_auto_discovered(self):
        names = {parser.name for parser in registry.load_parsers()}
        self.assertTrue({'bilibili', 'tencent', 'xiaohongshu'} <= names)
        self.assertEqual(registry.find_parser('https://b23.tv/abc').name, 'bilibili')
        self.assertIsNone(registry.find_parser('https://unknown.example/v'))

    def test_response_is_shaped_in_one_place(self):
        parsed = ParsedVideo(
            video_id='1', title='t', thumbnail='http://img/x.jpg', duration=12, view_count=5,
            formats=[
                ParsedFormat('a', 'https://cdn/1.mp4', height=360),
                ParsedFormat('a', 'https://cdn/2.mp4', height=720),
                ParsedFormat('b', 'https://cdn/2.mp4', height=720),  # duplicate URL dropped
            ],
        )
        result = registry.build_response(DemoParser(None), 'https://demo.test/v', parsed)
        self.assertEqual(result['thumbnail'], 'https://img/x.jpg')
        self.assertEqual([f['format_id'] for f in result['formats']], ['a-2', 'a'])
        self.assertEqual(result['formats'][0]['height'], 720)
        self.assertEqual(result['formats'][0]['download_headers']['Referer'], 'https://demo.test/')
        self.assertEqual((result['platform'], result['duration'], result['view_count']), ('demo', '12', '5'))

    def test_errors_are_translated_uniformly(self):
        from curl_cffi.requests.errors import RequestsError

        cases = [
            (ParserError('no_formats', 'x'), 'demo_no_formats', 400),
            (json.JSONDecodeError('bad', '', 0), 'demo_upstream_changed', 502),
            (KeyError('data'), 'demo_upstream_changed', 502),
            (httpx.ConnectError('down'), 'demo_network_error', 503),
            (httpx.ReadTimeout('slow'), 'demo_network_error', 503),
            (RequestsError('curl timeout'), 'demo_network_error', 503),
        ]
        for error, reason, code in cases:
            with self.assertRaises(VideoParseError) as ctx:
                run(registry.run_parser(DemoParser(error), 'https://demo.test/v'))
            self.assertEqual((ctx.exception.reason, ctx.exception.code), (reason, code))

    def test_domestic_parser_uses_cn_proxy_when_set(self):
        class DomesticDemo(DemoParser):
            domestic = True

        parser = DomesticDemo(None)
        with patch.dict('os.environ', {'CN_PROXY': 'http://127.0.0.1:18081'}):
            self.assertEqual(parser.proxy, 'http://127.0.0.1:18081')

    def test_empty_formats_raise_standard_error(self):
        with self.assertRaises(VideoParseError) as ctx:
            run(registry.run_parser(DemoParser(ParsedVideo('1', 't', [])), 'https://demo.test/v'))
        self.assertEqual(ctx.exception.reason, 'demo_no_formats')


class DispatchOrderTests(unittest.IsolatedAsyncioTestCase):
    URL = 'https://www.bilibili.com/video/BV1xx411c7mD'

    async def test_ytdlp_runs_first_and_custom_is_skipped_on_success(self):
        with patch.object(video, 'yt_dlp_parse', new=AsyncMock(return_value={'ok': 1})), \
                patch.object(video, 'run_parser', new=AsyncMock()) as custom, \
                patch.object(video, '_ensure_public_video_url'):
            self.assertEqual(await video.dispatch(self.URL), {'ok': 1})
        custom.assert_not_awaited()

    async def test_custom_parser_used_when_ytdlp_fails(self):
        error = VideoParseError('video_network_error', 'x')
        for ytdlp in (AsyncMock(side_effect=error), AsyncMock(return_value=None)):
            with patch.object(video, 'yt_dlp_parse', new=ytdlp), \
                    patch.object(video, 'run_parser', new=AsyncMock(return_value={'custom': 1})), \
                    patch.object(video, '_ensure_public_video_url'):
                self.assertEqual(await video.dispatch(self.URL), {'custom': 1})

    async def test_ytdlp_error_surfaces_when_custom_also_fails(self):
        ytdlp_error = VideoParseError('video_network_error', 'x')
        with patch.object(video, 'yt_dlp_parse', new=AsyncMock(side_effect=ytdlp_error)), \
                patch.object(video, 'run_parser', new=AsyncMock(side_effect=VideoParseError('bilibili_no_formats', 'y'))), \
                patch.object(video, '_ensure_public_video_url'):
            with self.assertRaises(VideoParseError) as ctx:
                await video.dispatch(self.URL)
        self.assertIs(ctx.exception, ytdlp_error)

    async def test_custom_parser_runs_before_parse_video_py_and_sidecar(self):
        with patch.object(video, 'yt_dlp_parse', new=AsyncMock(return_value=None)), \
                patch.object(video, 'run_parser', new=AsyncMock(return_value={'custom': 1})), \
                patch.object(video, 'parse_video_py_extract', new=AsyncMock()) as pvpy, \
                patch.object(video, 'parse_video_service_extract', new=AsyncMock()) as sidecar, \
                patch.object(video, '_ensure_public_video_url'):
            self.assertEqual(await video.dispatch(self.URL), {'custom': 1})
        pvpy.assert_not_awaited()
        sidecar.assert_not_awaited()

    async def test_custom_error_surfaces_when_ytdlp_returns_nothing(self):
        with patch.object(video, 'yt_dlp_parse', new=AsyncMock(return_value=None)), \
                patch.object(video, 'run_parser', new=AsyncMock(side_effect=VideoParseError('bilibili_no_formats', 'y'))), \
                patch.object(video, 'parse_video_py_extract', new=AsyncMock(return_value=None)), \
                patch.object(video, 'parse_video_service_extract', new=AsyncMock(return_value=None)), \
                patch.object(video, 'openapi_parse', return_value=None), \
                patch.object(video, '_ensure_public_video_url'):
            with self.assertRaises(VideoParseError) as ctx:
                await video.dispatch(self.URL)
        self.assertEqual(ctx.exception.reason, 'bilibili_no_formats')


class BilibiliTests(unittest.TestCase):
    def setUp(self):
        bilibili._buvid_cache.update(cookies=None, expires=0.0)

    def handler(self, calls):
        def handle(request):
            path = request.url.path
            calls.append((path, dict(request.url.params), request.headers.get('cookie')))
            if path.endswith('/spi'):
                return httpx.Response(200, json={'data': {'b_3': 'B3', 'b_4': 'B4'}})
            if path.endswith('/view'):
                return httpx.Response(200, json={'code': 0, 'data': {
                    'cid': 1, 'title': 'T', 'pic': 'http://i/p.jpg', 'duration': 9,
                    'pages': [{'cid': 11}, {'cid': 22}],
                    'owner': {'name': 'U'}, 'stat': {'view': 3, 'like': 2},
                }})
            qn = int(request.url.params['qn'])
            if qn == 80:  # silently downgraded to 64
                qn = 64
            if qn == 32:  # multi-segment stream is skipped
                return httpx.Response(200, json={'data': {'quality': 32, 'durl': [{'url': 'u1'}, {'url': 'u2'}]}})
            return httpx.Response(200, json={'data': {'quality': qn, 'durl': [{'url': f'https://cdn/{qn}.mp4', 'size': 5}]}})
        return handle

    def test_page_selection_dedup_and_response(self):
        calls = []
        with mock_client(self.handler(calls)):
            result = run(registry.run_parser(
                registry.find_parser('https://www.bilibili.com/video/BV1xx411c7mD?p=2'),
                'https://www.bilibili.com/video/BV1xx411c7mD?p=2'))
        playurl = [params for path, params, _ in calls if path.endswith('/playurl')]
        self.assertTrue(all(params['cid'] == '22' for params in playurl))
        self.assertEqual([f['format_id'] for f in result['formats']], ['bilibili-qn64', 'bilibili-qn16'])
        self.assertEqual(result['thumbnail'], 'https://i/p.jpg')
        self.assertEqual(result['author'], 'U')

    def test_non_numeric_page_falls_back_to_first_part(self):
        calls = []
        with mock_client(self.handler(calls)):
            result = run(registry.run_parser(
                bilibili.BilibiliParser(),
                'https://www.bilibili.com/video/BV1xx411c7mD?p=abc'))
        playurl = [params for path, params, _ in calls if path.endswith('/playurl')]
        self.assertTrue(all(params['cid'] == '11' for params in playurl))
        self.assertEqual(result['video_id'], 'BV1xx411c7mD')

    def test_http_412_refreshes_guest_cookie_and_retries(self):
        state = {'first': True}

        def handle(request):
            if request.url.path.endswith('/spi'):
                return httpx.Response(200, json={'data': {'b_3': 'B3'}})
            if request.url.path.endswith('/view') and state.pop('first', False):
                return httpx.Response(412, text='<html>')
            return self.handler([])(request)

        with mock_client(handle):
            result = run(registry.run_parser(bilibili.BilibiliParser(), 'https://www.bilibili.com/video/BV1xx411c7mD'))
        self.assertEqual(result['video_id'], 'BV1xx411c7mD')

    def test_html_block_page_becomes_uniform_error(self):
        def handle(request):
            if request.url.path.endswith('/spi'):
                return httpx.Response(200, json={'data': {'b_3': 'B3'}})
            return httpx.Response(412, text='<html>')

        with mock_client(handle), self.assertRaises(VideoParseError) as ctx:
            run(registry.run_parser(bilibili.BilibiliParser(), 'https://www.bilibili.com/video/BV1xx411c7mD'))
        self.assertEqual(ctx.exception.reason, 'bilibili_upstream_changed')


class TencentTests(unittest.TestCase):
    def test_downgraded_definition_is_labelled_by_actual_quality(self):
        def handle(request):
            return httpx.Response(200, text='QZOutputJson=' + json.dumps({
                'vl': {'vi': [{'ti': 'Title', 'td': '60', 'fn': 'a.mp4', 'fvkey': 'k1', 'ul': {'ui': [
                    {'url': 'https://cdn/'}]}}]},
                'fl': {'fi': [
                    {'name': 'shd', 'sl': 0, 'height': 1080, 'resolution': '1080p'},
                    {'name': 'hd', 'sl': 1, 'height': 720, 'width': 1280, 'resolution': '720p'},
                ]},
            }) + ';')

        with mock_client(handle):
            result = run(registry.run_parser(tencent.TencentParser(), 'https://v.qq.com/x/cover/abc/xyz123.html'))
        self.assertEqual([f['format_id'] for f in result['formats']], ['tencent-hd'])
        self.assertEqual(result['formats'][0]['height'], 720)
        self.assertEqual(result['formats'][0]['url'], 'https://cdn/a.mp4?vkey=k1')
        self.assertEqual((result['video_id'], result['duration']), ('xyz123', '60'))

    def test_vid_extraction(self):
        self.assertEqual(tencent.extract_ids('https://v.qq.com/x/page/k0012.html'), ('k0012', None))
        self.assertEqual(tencent.extract_ids('https://v.qq.com/x/cover/c1/v1.html'), ('v1', 'c1'))
        self.assertEqual(tencent.extract_ids('https://v.qq.com/x/search?vid=abc'), ('abc', None))
        self.assertEqual(tencent.extract_ids('https://v.qq.com/'), (None, None))


class XiaohongshuTests(unittest.TestCase):
    def page(self, note):
        state = {'note': {'noteDetailMap': {'1': {'note': note}}}}
        return f'<script>window.__INITIAL_STATE__={json.dumps(state)}</script>'

    def test_state_parsing_and_response(self):
        note = {
            'noteId': 'n1', 'title': 'Hi &amp; bye', 'user': {'nickname': 'A'},
            'imageList': [{'urlDefault': 'http://img/1.jpg'}],
            'interactInfo': {'likedCount': '42'},
            'video': {'capa': {'duration': 30}, 'media': {'stream': {'h264': [
                {'masterUrl': 'https://cdn/a.mp4', 'height': 720, 'width': 1280},
                {'masterUrl': 'https://cdn/b.mp4', 'height': 720, 'width': 1280},
            ]}}},
        }
        parser = xiaohongshu.XiaohongshuParser()
        with patch.object(parser, '_fetch', return_value=(self.page(note), 'https://www.xiaohongshu.com/explore/n1')):
            result = run(registry.run_parser(parser, 'https://xhslink.com/x'))
        self.assertEqual((result['title'], result['video_id'], result['duration']), ('Hi & bye', 'n1', '30'))
        self.assertEqual(result['thumbnail'], 'https://img/1.jpg')
        self.assertEqual(result['like_count'], '42')
        self.assertEqual(len({f['format_id'] for f in result['formats']}), 2)

    def test_fallback_scan_does_not_cross_objects(self):
        page = (
            '{"width":10,"height":10,"urlDefault":"img"}'
            '{"masterUrl":"https:\\u002F\\u002Fcdn\\u002Fv.mp4","width":1280,"height":720}'
        )
        formats = xiaohongshu._formats_from_page(page)
        self.assertEqual([(f.url, f.height, f.width) for f in formats], [('https://cdn/v.mp4', 720, 1280)])

    def test_no_video_gives_standard_error(self):
        parser = xiaohongshu.XiaohongshuParser()
        with patch.object(parser, '_fetch', return_value=('<html></html>', 'u')), \
                self.assertRaises(VideoParseError) as ctx:
            run(registry.run_parser(parser, 'https://xhslink.com/x'))
        self.assertEqual(ctx.exception.reason, 'xiaohongshu_no_formats')


if __name__ == '__main__':
    unittest.main()
