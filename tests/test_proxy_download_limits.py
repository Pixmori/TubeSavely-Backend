import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI, HTTPException, Request
from fastapi_limiter import FastAPILimiter
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.api.v1.endpoints import video
from app.core import deps
from app.services.video import download_limits as limits


class ProxyDownloadLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_admission_status_and_retry_after(self):
        request = SimpleNamespace(client=SimpleNamespace(host='::ffff:198.51.100.10'))
        for result, status in ((1, 429), (2, 503)):
            with self.subTest(status=status):
                redis = SimpleNamespace(eval=AsyncMock(return_value=result))
                with patch.object(FastAPILimiter, 'redis', redis):
                    with self.assertRaises(HTTPException) as error:
                        async with limits.reserve_proxy_download(request, None):
                            self.fail('An overloaded request must not start a download')
                self.assertEqual(error.exception.status_code, status)
                self.assertEqual(error.exception.headers['Retry-After'], '5')
                redis.eval.assert_awaited_once()
                self.assertTrue(redis.eval.await_args.args[3].endswith(':guest:198.51.100.10'))

    async def test_rejects_known_size_before_sending_headers(self):
        cleanup = AsyncMock()

        async def body():
            self.fail('An oversized file must not start streaming')
            yield b''

        prepared = StreamingResponse(body(), headers={'Content-Length': '1048577'}, background=BackgroundTask(cleanup))
        request = SimpleNamespace(receive=asyncio.Queue().get)
        budget = limits.ProxyDownload(asyncio.get_running_loop().time() + 5)
        with patch.object(limits.settings, 'VIDEO_PROXY_DOWNLOAD_MAX_MB', 1):
            with self.assertRaises(HTTPException) as error:
                await budget.start(request, AsyncMock(return_value=prepared))
        self.assertEqual(error.exception.status_code, 413)
        await budget.close()
        cleanup.assert_awaited_once()

    async def test_aborts_a_stream_that_exceeds_its_byte_limit(self):
        async def body():
            yield b'a' * 3
            yield b'b' * 2

        stream = limits.LimitedDownloadResponse(
            StreamingResponse(body()), asyncio.get_running_loop().time() + 5, max_bytes=4,
        )
        send = AsyncMock()
        with self.assertRaisesRegex(RuntimeError, 'byte limit'):
            await stream({'type': 'http', 'asgi': {'spec_version': '2.4'}}, AsyncMock(), send)
        self.assertEqual(send.await_count, 2)
        self.assertEqual(send.await_args.args[0]['body'], b'aaa')
        self.assertTrue(send.await_args.args[0]['more_body'])
        await stream.body_iterator.aclose()

    async def test_deadline_covers_preparation_and_stalled_response(self):
        event = asyncio.Event()
        request = SimpleNamespace(receive=asyncio.Queue().get)
        budget = limits.ProxyDownload(asyncio.get_running_loop().time() + 0.05)
        with self.assertRaises(HTTPException) as error:
            await budget.start(request, event.wait)
        self.assertEqual(error.exception.status_code, 504)

        async def body():
            await event.wait()
            yield b''

        stream = limits.LimitedDownloadResponse(
            StreamingResponse(body()), asyncio.get_running_loop().time() + 0.05, max_bytes=100,
        )
        send = AsyncMock()
        with self.assertRaises(TimeoutError):
            await stream({'type': 'http', 'asgi': {'spec_version': '2.4'}}, AsyncMock(), send)
        send.assert_awaited_once()
        self.assertEqual(send.await_args.args[0]['type'], 'http.response.start')

    async def test_disconnect_during_preparation_cancels_upstream_and_releases_slot(self):
        redis = SimpleNamespace(eval=AsyncMock(return_value=0))
        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def prepare():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async def disconnect():
            await started.wait()
            return {'type': 'http.disconnect'}

        request = SimpleNamespace(client=None, receive=disconnect)
        with patch.object(FastAPILimiter, 'redis', redis):
            with self.assertRaises(HTTPException) as error:
                async with limits.reserve_proxy_download(request, None) as budget:
                    await budget.start(request, prepare)
        self.assertEqual(error.exception.status_code, 499)
        self.assertTrue(cancelled.is_set())
        self.assertEqual(redis.eval.await_count, 2)
        self.assertEqual(redis.eval.await_args.args[:2], (limits._RELEASE_SLOT, 2))

    async def test_route_holds_slot_through_stream_and_releases_after_disconnect(self):
        redis = SimpleNamespace(eval=AsyncMock(return_value=0), evalsha=AsyncMock(return_value=0))
        received = asyncio.Queue()
        received.put_nowait({
            'type': 'http.request',
            'body': b'{"url":"https://example.com/video","format_id":"test"}',
        })
        cleanup = AsyncMock()
        closed = asyncio.Event()

        async def body():
            try:
                yield b'first chunk'
                await asyncio.Event().wait()
            finally:
                closed.set()

        async def send(message):
            if message['type'] == 'http.response.body' and message.get('body'):
                self.assertEqual(redis.eval.await_count, 1)
                received.put_nowait({'type': 'http.disconnect'})

        app = FastAPI()
        app.include_router(video.router, prefix='/videos')
        app.dependency_overrides[deps.get_db] = lambda: None
        prepared = StreamingResponse(body(), background=BackgroundTask(cleanup))
        scope = {
            'type': 'http', 'asgi': {'spec_version': '2.0'}, 'scheme': 'http', 'http_version': '1.1',
            'method': 'POST', 'path': '/videos/download', 'query_string': b'', 'root_path': '',
            'headers': [(b'content-type', b'application/json')], 'client': ('198.51.100.4', 5000),
        }
        with patch.object(FastAPILimiter, 'redis', redis), patch.object(
            video.video_download, 'download', new=AsyncMock(return_value=prepared),
        ):
            await asyncio.wait_for(app(scope, received.get, send), timeout=3)
        self.assertTrue(closed.is_set())
        cleanup.assert_awaited_once()
        self.assertEqual(redis.eval.await_count, 2)
