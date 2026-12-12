"""Admission and stream limits for downloads that go through the API server."""

import asyncio
from contextlib import asynccontextmanager
from ipaddress import ip_address
import logging
from uuid import uuid4

from anyio import CancelScope
from fastapi import HTTPException, Request
from fastapi_limiter import FastAPILimiter
from redis.exceptions import RedisError
from starlette.responses import StreamingResponse

from app.core.config import settings

logger = logging.getLogger(__name__)

# Use Redis time across workers, and let expired reservations disappear after a crash.
_ACQUIRE_SLOT = """
local clock = redis.call('TIME')
local now = clock[1] * 1000 + math.floor(clock[2] / 1000)
for _, key in ipairs(KEYS) do
    redis.call('ZREMRANGEBYSCORE', key, '-inf', now)
end
if redis.call('ZCARD', KEYS[2]) >= tonumber(ARGV[3]) then return 1 end
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 2 end
local ttl = tonumber(ARGV[4])
for _, key in ipairs(KEYS) do
    redis.call('ZADD', key, now + ttl, ARGV[1])
    if redis.call('PTTL', key) < ttl then
        redis.call('PEXPIRE', key, ttl)
    end
end
return 0
"""

_RELEASE_SLOT = """
for _, key in ipairs(KEYS) do
    redis.call('ZREM', key, ARGV[1])
end
"""


def proxy_download_max_bytes() -> int:
    return settings.VIDEO_PROXY_DOWNLOAD_MAX_MB * 1024 * 1024


def check_proxy_download_size(size: int | None) -> None:
    if size is not None and size > proxy_download_max_bytes():
        raise HTTPException(413, 'This file is too large to download through the server.')


def _client_key(request: Request, user_id: int | None) -> str:
    if user_id is not None:
        return f'user:{user_id}'
    try:
        address = ip_address(request.client.host if request.client else '')
        host = getattr(address, 'ipv4_mapped', None) or address
    except ValueError:
        host = 'unknown'
    return f'guest:{host}'


async def _wait_for_disconnect(request: Request) -> None:
    while (await request.receive())['type'] != 'http.disconnect':
        pass


class ProxyDownload:
    def __init__(self, deadline: float):
        self.deadline = deadline
        self.response: StreamingResponse | None = None

    async def start(self, request: Request, build_response) -> StreamingResponse:
        async def prepare():
            self.response = await build_response()
            length = self.response.headers.get('content-length')
            check_proxy_download_size(int(length) if length and length.isascii() and length.isdecimal() else None)
            return LimitedDownloadResponse(self.response, self.deadline, proxy_download_max_bytes())

        preparing = asyncio.create_task(prepare())
        disconnected = asyncio.create_task(_wait_for_disconnect(request))
        try:
            await asyncio.wait(
                (preparing, disconnected),
                timeout=max(0, self.deadline - asyncio.get_running_loop().time()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if preparing.done():
                return preparing.result()
            if disconnected.done():
                disconnected.result()
                raise HTTPException(499, 'Client closed the download request.')
            raise HTTPException(504, 'The server download timed out. Please try again.')
        finally:
            preparing.cancel()
            disconnected.cancel()
            with CancelScope(shield=True):
                await asyncio.gather(preparing, disconnected, return_exceptions=True)

    async def close(self) -> None:
        if self.response is not None:
            try:
                await self.response.body_iterator.aclose()
            finally:
                if self.response.background is not None:
                    await self.response.background()


class LimitedDownloadResponse(StreamingResponse):
    def __init__(self, response: StreamingResponse, deadline: float, max_bytes: int):
        super().__init__(response.body_iterator, status_code=response.status_code, headers=response.headers)
        self.deadline = deadline
        self.max_bytes = max_bytes

    async def __call__(self, scope, receive, send):
        sent = 0

        async def send_limited(message):
            nonlocal sent
            if message['type'] == 'http.response.body':
                sent += len(message.get('body', b''))
                if sent > self.max_bytes:
                    # After headers, abort the transfer so a partial file is reported as a failure.
                    raise RuntimeError('Proxy download exceeded its byte limit.')
            await send(message)

        async with asyncio.timeout_at(self.deadline):
            await super().__call__(scope, receive, send_limited)


@asynccontextmanager
async def reserve_proxy_download(request: Request, user_id: int | None):
    redis = FastAPILimiter.redis
    if redis is None:
        raise HTTPException(503, 'Download capacity is temporarily unavailable.')
    key = f'{FastAPILimiter.prefix}:{{proxy-download}}'
    keys = f'{key}:active', f'{key}:{_client_key(request, user_id)}'
    token = uuid4().hex
    duration = settings.VIDEO_PROXY_DOWNLOAD_MAX_SECONDS
    download = ProxyDownload(asyncio.get_running_loop().time() + duration)
    result = None
    try:
        try:
            result = await redis.eval(
                _ACQUIRE_SLOT, len(keys), *keys, token,
                settings.VIDEO_PROXY_DOWNLOAD_MAX_CONCURRENCY,
                settings.VIDEO_PROXY_DOWNLOAD_MAX_PER_CLIENT, (duration + 60) * 1000,
            )
        except RedisError as exc:
            raise HTTPException(503, 'Download capacity is temporarily unavailable.') from exc
        if result == 1:
            raise HTTPException(429, 'You already have a server download running.', headers={'Retry-After': '5'})
        if result == 2:
            raise HTTPException(503, 'The server is handling too many downloads. Please try again shortly.',
                                headers={'Retry-After': '5'})
        yield download
    finally:
        if result is None or result == 0:
            with CancelScope(shield=True):
                try:
                    await download.close()
                finally:
                    try:
                        async with asyncio.timeout(2):
                            await redis.eval(_RELEASE_SLOT, len(keys), *keys, token)
                    except (RedisError, TimeoutError):
                        logger.warning('Could not release proxy download capacity; the Redis lease will expire.')
