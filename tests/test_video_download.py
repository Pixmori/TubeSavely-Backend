from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.models.user import User
from app.models.video import Video
from app.models.credit import Credit
from app.schemas.video import VideoBase
from app.services import video_download as download
from app.services.video_transaction import complete_video_transaction
from app.services.video import delete as delete_video_history
from app.services.credit import InsufficientCreditsError
from app.api.v1.endpoints.video import router
from app.api.v1.endpoints import video as video_endpoint
from app.core import deps

URL = 'https://www.tiktok.com/@example/video/1234567890123456789'


class OwnershipAndCredits(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.db = sessionmaker(bind=self.engine)()
        self.owner = User(user_id='fixture-owner', email='owner@example.com', username='Owner', hashed_password='fixture', credits=3)
        self.other = User(user_id='fixture-other', email='other@example.com', username='Other', hashed_password='fixture', credits=0)
        self.db.add_all([self.owner, self.other])
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.engine.dispose()

    def video(self):
        return VideoBase(url=URL, title='中文标题', duration='9', video_id='1234567890123456789', platform='tiktok', formats=[{
            'format_id': 'play', 'ext': 'mp4', 'url': 'https://www.tiktok.com/aweme/v1/play/',
        }])

    def test_parse_is_free_and_download_authorization_still_works(self):
        complete_video_transaction(self.db, self.owner, self.video())
        self.assertEqual(self.owner.credits, 3)
        record, selected = download.owned_format(self.db, self.owner.id, URL, 'play')
        self.assertEqual(record.title, '中文标题')
        self.assertEqual(selected['format_id'], 'play')
        self.assertEqual(self.db.query(Credit).filter(Credit.user_id == self.owner.id).count(), 0)
        with self.assertRaises(HTTPException) as error:
            download.owned_format(self.db, self.other.id, URL, 'play')
        self.assertEqual(error.exception.status_code, 404)
        with self.assertRaises(HTTPException):
            download.owned_format(self.db, self.owner.id, URL, 'unowned-format')

    def test_zero_credit_user_can_parse_without_ledger_entry(self):
        complete_video_transaction(self.db, self.other, self.video())
        self.assertEqual(self.db.query(Video).count(), 1)
        self.assertEqual(self.db.query(Credit).count(), 0)
        self.assertEqual(self.other.credits, 0)

    def test_repeated_parses_do_not_change_balance(self):
        complete_video_transaction(self.db, self.owner, self.video())
        complete_video_transaction(self.db, self.owner, self.video())
        self.assertEqual(self.owner.credits, 3)
        self.assertEqual(self.db.query(Video).count(), 2)
        self.assertEqual(self.db.query(Credit).count(), 0)

    def test_deleting_history_does_not_delete_shared_video(self):
        record = Video(
            original_url=URL,
            title="shared",
            duration="9",
            video_id="shared-id",
            platform="tiktok",
            credits_cost=3,
            formats=[{"format_id": "play", "url": "https://media.example/shared.mp4"}],
        )
        record.users.append(self.owner)
        record.users.append(self.other)
        self.db.add(record)
        self.db.commit()
        video_id = record.id

        self.assertTrue(delete_video_history(video_id, self.owner, self.db))
        remaining = self.db.query(Video).filter(Video.id == video_id).one()
        self.assertEqual(remaining.users.count(), 1)
        self.assertEqual(remaining.users.first().id, self.other.id)

        self.assertTrue(delete_video_history(video_id, self.other, self.db))
        self.assertIsNone(self.db.query(Video).filter(Video.id == video_id).first())

    def test_free_parse_preserves_external_balance_updates(self):
        with sessionmaker(bind=self.engine)() as concurrent:
            current = concurrent.query(User).filter(User.id == self.owner.id).one()
            current.credits = 0
            concurrent.commit()
        complete_video_transaction(self.db, self.owner, self.video())
        self.assertEqual(self.db.query(User).filter(User.id == self.owner.id).one().credits, 0)
        self.assertEqual(self.db.query(Credit).filter(Credit.user_id == self.owner.id).count(), 0)


def fake_response(body=b'\x00\x00\x00\x18ftypmp42fixture', status=200, content_type='video/mp4', location=None):
    async def chunks():
        yield body
        yield b'end'
    return SimpleNamespace(status_code=status, headers={'content-type': content_type, **({'location': location} if location else {})},
                           aiter_content=chunks, aclose=AsyncMock())


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_zero_credit_user_can_parse(self):
        parsed = SimpleNamespace(title='free video')
        with patch.object(video_endpoint, 'extract', new=AsyncMock(return_value=parsed)) as parse:
            response = await video_endpoint.parse(URL, db=None, current_user=SimpleNamespace(credits=0))
        self.assertEqual(response.code, 200)
        parse.assert_awaited_once()

    async def test_stream_delivers_media_with_utf8_filename_and_closes_connections(self):
        upstream = fake_response()
        client = SimpleNamespace(get=AsyncMock(return_value=upstream), close=AsyncMock())
        record = SimpleNamespace(original_url=URL, title='中文标题')
        with patch.object(download, 'owned_format', return_value=(record, {'url': 'https://media.example/a.mp4', 'ext': 'mp4'})):
            with patch.object(download, 'public_media_url', new=AsyncMock()):
                with patch.object(download.requests, 'AsyncSession', return_value=client):
                    response = await download.download(None, 1, URL, 'play')
                    body = b''.join([chunk async for chunk in response.body_iterator])
                    await response.background()
        self.assertIn(b'ftyp', body)
        self.assertIn("filename*=UTF-8''%E4%B8%AD%E6%96%87", response.headers['content-disposition'])
        upstream.aclose.assert_awaited_once()
        client.close.assert_awaited_once()

    async def test_html_and_api_errors_are_not_saved_as_media(self):
        for upstream in (fake_response(b'<html>challenge</html>', content_type='text/html'), fake_response(b'{"error":"blocked"}', content_type='application/octet-stream'), fake_response(status=403)):
            client = SimpleNamespace(get=AsyncMock(return_value=upstream), close=AsyncMock())
            with patch.object(download, 'owned_format', return_value=(SimpleNamespace(original_url=URL, title='fixture'), {'url': 'https://media.example/a.mp4'})):
                with patch.object(download, 'public_media_url', new=AsyncMock()):
                    with patch.object(download.requests, 'AsyncSession', return_value=client):
                        with self.assertRaises(HTTPException) as error:
                            await download.download(None, 1, URL, 'play')
            self.assertEqual(error.exception.status_code, 502)
            client.close.assert_awaited_once()

    async def test_private_dns_targets_are_refused(self):
        with patch.object(download.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('127.0.0.1', 80))]):
            with self.assertRaises(HTTPException):
                await download.public_media_url('https://attacker.example/video.mp4')

    async def test_redirect_is_validated_before_fetch(self):
        client = SimpleNamespace(get=AsyncMock(return_value=fake_response(status=302, location='http://127.0.0.1/admin')), close=AsyncMock())
        with patch.object(download, 'owned_format', return_value=(SimpleNamespace(original_url=URL, title='fixture'), {'url': 'https://media.example/a.mp4'})):
            with patch.object(download, 'public_media_url', new=AsyncMock(side_effect=[None, HTTPException(400, 'blocked')])):
                with patch.object(download.requests, 'AsyncSession', return_value=client):
                    with self.assertRaises(HTTPException):
                        await download.download(None, 1, URL, 'play')
        client.get.assert_awaited_once()

    async def test_non_platform_download_sets_origin_referer(self):
        upstream = fake_response()
        captured_headers = {}

        def fake_session(**kwargs):
            captured_headers.update(kwargs.get('headers', {}))
            return SimpleNamespace(get=AsyncMock(return_value=upstream), close=AsyncMock())

        record = SimpleNamespace(original_url='https://video.weibo.com/show?fid=1034:4821929308389392', title='weibo')
        with patch.object(download, 'owned_format', return_value=(record, {'url': 'https://media.example/a.mp4', 'ext': 'mp4'})), \
             patch.object(download, 'public_media_url', new=AsyncMock()), \
             patch.object(download.requests, 'AsyncSession', side_effect=fake_session):
            response = await download.download(None, 1, record.original_url, 'mp4_hd')
            _ = b''.join([chunk async for chunk in response.body_iterator])
            await response.background()
        self.assertEqual(captured_headers.get('Referer'), 'https://video.weibo.com/')

    async def test_hls_format_routes_to_ffmpeg_stream(self):
        record = SimpleNamespace(original_url='https://www.huya.com/video/play/970597584.html', title='huya')
        selected = {'url': 'https://media.example/playlist.m3u8', 'ext': 'mp4'}
        with patch.object(download, 'owned_format', return_value=(record, selected)), \
             patch.object(download, '_download_hls_stream', new=AsyncMock(return_value='hls-response')) as hls:
            result = await download.download(None, 1, record.original_url, '360P')
        self.assertEqual(result, 'hls-response')
        hls.assert_awaited_once()

    async def test_ssrf_safe_proxy_blocks_private_targets(self):
        import asyncio
        server, proxy_url = await download._start_ssrf_safe_proxy()
        try:
            host_port = proxy_url.removeprefix('http://')
            proxy_host, proxy_port = host_port.split(':')
            for req in (
                b'CONNECT 127.0.0.1:80 HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n',
                b'CONNECT 169.254.169.254:80 HTTP/1.1\r\nHost: 169.254.169.254:80\r\n\r\n',
                b'GET http://127.0.0.1/secret HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n',
            ):
                reader, writer = await asyncio.open_connection(proxy_host, int(proxy_port))
                writer.write(req)
                await writer.drain()
                resp = await asyncio.wait_for(reader.read(1024), timeout=3)
                writer.close()
                self.assertTrue(resp.startswith(b'HTTP/1.1 403 Forbidden'), resp)
        finally:
            server.close()
            await server.wait_closed()

    async def test_hls_download_uses_ssrf_safe_proxy_and_protocol_whitelist(self):
        import asyncio
        from pathlib import Path

        captured_cmd = []

        async def fake_exec(*cmd, **_kwargs):
            captured_cmd.extend(cmd)
            out_path = Path(cmd[-1])
            out_path.write_bytes(b'\x00\x00\x00\x18ftypmp42hls')
            return SimpleNamespace(returncode=0, communicate=AsyncMock(return_value=(b'', b'')), kill=MagicMock())

        record = SimpleNamespace(original_url='https://media.example/watch', title='hls')
        selected = {'url': 'https://media.example/playlist.m3u8', 'ext': 'mp4'}
        with patch.object(download, 'public_media_url', new=AsyncMock()), \
             patch.object(asyncio, 'create_subprocess_exec', side_effect=fake_exec):
            resp = await download._download_hls_stream(record, selected, {'Referer': 'https://media.example/'}, None)
            body = b''.join([chunk async for chunk in resp.body_iterator])
            await resp.background()
        self.assertIn(b'ftyp', body)
        self.assertIn('-protocol_whitelist', captured_cmd)
        wl_idx = captured_cmd.index('-protocol_whitelist')
        self.assertEqual(captured_cmd[wl_idx + 1], 'http,https,tcp,tls,crypto')
        self.assertIn('-http_proxy', captured_cmd)
        proxy_idx = captured_cmd.index('-http_proxy')
        self.assertTrue(captured_cmd[proxy_idx + 1].startswith('http://127.0.0.1:'))

    async def test_download_preserves_download_headers_and_cache_preserves_direct_download(self):
        import json
        cache_store = {}

        async def fake_set(key, value, ex=None):
            cache_store[key] = value

        async def fake_get(key):
            return cache_store.get(key)

        fake_redis = SimpleNamespace(set=AsyncMock(side_effect=fake_set), get=AsyncMock(side_effect=fake_get))
        parsed = VideoBase(
            url='https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            title='yt',
            duration='10',
            video_id='dQw4w9WgXcQ',
            platform='youtube',
            formats=[{
                'format_id': '18',
                'ext': 'mp4',
                'url': 'https://rr1---sn.googlevideo.com/videoplayback',
                'download_headers': {'referer': 'https://www.youtube.com/', 'user-agent': 'CustomUA'},
                'direct_download': True,
            }],
        )
        with patch.object(download.FastAPILimiter, 'redis', fake_redis):
            await download.cache_parse_result(parsed.url, parsed)
            _, selected = await download.cached_format(parsed.url, '18')
        self.assertTrue(selected['direct_download'])
        self.assertEqual(selected['download_headers']['referer'], 'https://www.youtube.com/')
        headers = download._download_headers(SimpleNamespace(original_url='https://other.example/v'), selected, None)
        self.assertEqual(headers['Referer'], 'https://www.youtube.com/')
        self.assertEqual(headers['User-Agent'], 'CustomUA')

    async def test_invalid_guest_download_url_returns_400_not_503(self):
        fake_redis = SimpleNamespace(get=AsyncMock(side_effect=RuntimeError('redis down')))
        with patch.object(download.FastAPILimiter, 'redis', fake_redis):
            with self.assertRaises(HTTPException) as error:
                await download.cached_format('not-a-valid-url', 'play')
        self.assertEqual(error.exception.status_code, 400)
        fake_redis.get.assert_not_awaited()

    async def test_parse_video_service_extract_maps_sidecar_response(self):
        from app.services import video as video_service

        fake_resp = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                'code': 200,
                'data': {
                    'platform': 'kuaishou',
                    'title': '快手测试视频',
                    'video_url': 'https://cdn.example/ks.mp4',
                    'cover_url': 'https://cdn.example/ks.jpg',
                    'music_url': 'https://cdn.example/ks.mp3',
                    'author': {'name': 'Author', 'avatar': 'https://cdn.example/avatar.jpg'},
                },
            },
        )
        fake_client = MagicMock()
        fake_client.__aenter__ = AsyncMock(return_value=SimpleNamespace(get=AsyncMock(return_value=fake_resp)))
        fake_client.__aexit__ = AsyncMock(return_value=False)
        with patch.object(video_service.settings, 'PARSE_VIDEO_BASE_URL', 'http://127.0.0.1:8080/'), \
             patch.object(video_service.httpx, 'AsyncClient', return_value=fake_client):
            result = await video_service.parse_video_service_extract('https://www.kuaishou.com/f/X3WcgZrbGXVcWWa')
        self.assertIsNotNone(result)
        self.assertEqual(result['title'], '快手测试视频')
        self.assertEqual(result['platform'], 'kuaishou')
        self.assertEqual(result['formats'][0]['url'], 'https://cdn.example/ks.mp4')

    async def test_parse_video_service_extract_fails_over_to_second_node(self):
        from app.services import video as video_service

        ok_resp = SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {
                'code': 200,
                'data': {
                    'platform': 'kuaishou',
                    'title': '节点2成功',
                    'video_url': 'https://cdn.example/ks2.mp4',
                },
            },
        )
        fake_client = MagicMock()
        inner = SimpleNamespace(get=AsyncMock(side_effect=[RuntimeError('node1 down'), ok_resp]))
        fake_client.__aenter__ = AsyncMock(return_value=inner)
        fake_client.__aexit__ = AsyncMock(return_value=False)

        with patch.object(video_service.settings, 'PARSE_VIDEO_BASE_URL', 'http://101.132.195.154:18080,http://85.239.232.65:18080'), \
             patch.object(video_service.httpx, 'AsyncClient', return_value=fake_client):
            result = await video_service.parse_video_service_extract('https://www.kuaishou.com/f/X3WcgZrbGXVcWWa')

        self.assertIsNotNone(result)
        self.assertEqual(result['title'], '节点2成功')
        self.assertEqual(inner.get.await_count, 2)
        self.assertEqual(inner.get.call_args_list[0].args[0], 'http://101.132.195.154:18080/video/share/url/parse')
        self.assertEqual(inner.get.call_args_list[1].args[0], 'http://85.239.232.65:18080/video/share/url/parse')

    async def test_extend_parse_falls_back_to_parse_video_service(self):
        from app.services import video as video_service

        fallback_data = {'title': 'fallback', 'formats': [{'url': 'https://cdn.example/fb.mp4', 'format_id': 'default'}]}
        with patch.object(video_service, 'parse_video_share_url', new=AsyncMock(side_effect=KeyError('videoInfoRes'))), \
             patch.object(video_service, 'parse_video_service_extract', new=AsyncMock(return_value=fallback_data)) as fb:
            result = await video_service.yt_dlp_extend_parse('https://v.ixigua.com/6vhVeEN/')
        self.assertEqual(result, fallback_data)
        fb.assert_awaited_once()


class DownloadRouteTests(unittest.TestCase):
    def test_post_download_allows_guest_and_requires_prior_parse(self):
        app = FastAPI()
        app.include_router(router, prefix='/videos')
        app.dependency_overrides[deps.get_db] = lambda: None
        fake_redis = SimpleNamespace(
            evalsha=AsyncMock(return_value=0),
            script_load=AsyncMock(return_value='sha'),
            get=AsyncMock(return_value=None),
        )
        async def fake_identifier(request):
            return '127.0.0.1'
        with patch.object(video_endpoint.FastAPILimiter, 'redis', fake_redis), \
             patch.object(video_endpoint.FastAPILimiter, 'lua_sha', 'sha'), \
             patch.object(video_endpoint.FastAPILimiter, 'identifier', fake_identifier):
            with TestClient(app) as client:
                response = client.post('/videos/download', json={'url': URL, 'format_id': 'play'})
        self.assertEqual(response.status_code, 404)
        self.assertNotEqual(response.status_code, 405)

    def test_post_download_rejects_invalid_bearer_token(self):
        app = FastAPI()
        app.include_router(router, prefix='/videos')
        app.dependency_overrides[deps.get_db] = lambda: None
        with TestClient(app) as client:
            response = client.post(
                '/videos/download',
                json={'url': URL, 'format_id': 'play'},
                headers={'Authorization': 'Bearer invalid-token'},
            )
        self.assertEqual(response.status_code, 401)

    def test_parse_with_included_router_and_rate_limiter(self):
        app = FastAPI()
        app.include_router(router, prefix='/api/v1/videos')
        app.dependency_overrides[deps.get_db] = lambda: None
        fake_redis = SimpleNamespace(
            evalsha=AsyncMock(return_value=0),
            script_load=AsyncMock(return_value='sha'),
            set=AsyncMock(),
        )
        parsed = VideoBase(url=URL, title='ok', duration='9', video_id='123', platform='tiktok', formats=[])
        async def fake_identifier(request):
            return '127.0.0.1'
        with patch.object(video_endpoint.FastAPILimiter, 'redis', fake_redis), \
             patch.object(video_endpoint.FastAPILimiter, 'lua_sha', 'sha'), \
             patch.object(video_endpoint.FastAPILimiter, 'identifier', fake_identifier), \
             patch.object(video_endpoint, 'extract', new=AsyncMock(return_value=parsed)):
            with TestClient(app) as client:
                response = client.get('/api/v1/videos/parse', params={'url': URL})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data']['title'], 'ok')
        fake_redis.evalsha.assert_awaited_once()
        fake_redis.set.assert_awaited_once()

    def test_guest_parse_caches_formats_for_guest_download(self):
        app = FastAPI()
        app.include_router(router, prefix='/api/v1/videos')
        app.dependency_overrides[deps.get_db] = lambda: None
        cache_store = {}

        async def fake_set(key, value, ex=None):
            cache_store[key] = value

        async def fake_get(key):
            return cache_store.get(key)

        fake_redis = SimpleNamespace(
            evalsha=AsyncMock(return_value=0),
            script_load=AsyncMock(return_value='sha'),
            set=AsyncMock(side_effect=fake_set),
            get=AsyncMock(side_effect=fake_get),
        )
        parsed = VideoBase(
            url=URL,
            title='guest-video',
            duration='9',
            video_id='123',
            platform='tiktok',
            formats=[{'format_id': 'play', 'ext': 'mp4', 'url': 'https://media.example/guest.mp4'}],
        )

        async def fake_identifier(request):
            return '127.0.0.1'

        async def fake_chunks():
            yield b'mp4data'

        fake_response = SimpleNamespace(
            status_code=200,
            headers={'content-type': 'video/mp4', 'content-length': '7'},
            aiter_content=lambda: fake_chunks(),
            aclose=AsyncMock(),
        )
        fake_session = SimpleNamespace(get=AsyncMock(return_value=fake_response), close=AsyncMock())

        with patch.object(video_endpoint.FastAPILimiter, 'redis', fake_redis), \
             patch.object(video_endpoint.FastAPILimiter, 'lua_sha', 'sha'), \
             patch.object(video_endpoint.FastAPILimiter, 'identifier', fake_identifier), \
             patch.object(video_endpoint, 'extract', new=AsyncMock(return_value=parsed)), \
             patch.object(download, 'public_media_url', new=AsyncMock()), \
             patch.object(download.requests, 'AsyncSession', return_value=fake_session):
            with TestClient(app) as client:
                parse_resp = client.get('/api/v1/videos/parse', params={'url': URL})
                self.assertEqual(parse_resp.status_code, 200)
                dl_resp = client.post('/api/v1/videos/download', json={'url': URL, 'format_id': 'play'})
        self.assertEqual(dl_resp.status_code, 200)
        self.assertEqual(dl_resp.content, b'mp4data')
