"""Stream an already purchased parse result without charging a second time."""

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import socket
import tempfile
from types import SimpleNamespace
from urllib.parse import quote, urljoin, urlsplit

from curl_cffi import requests
import imageio_ffmpeg
from fastapi import HTTPException
from fastapi_limiter import FastAPILimiter
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.core.config import settings
from app.models.video import Video
from app.services.short_video import USER_AGENT, platform_proxy
from app.services.video_urls import extract_url, platform_of
from app.services.video_runtime import is_youtube_url
from app.services import youtube_download


async def public_media_url(url):
    try:
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password or parts.port not in (None, 80, 443):
            raise ValueError
        addresses = await asyncio.to_thread(socket.getaddrinfo, parts.hostname, parts.port or (443 if parts.scheme == 'https' else 80), type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses):
            raise ValueError
    except (ValueError, OSError):
        raise HTTPException(400, 'The media address is not publicly accessible.') from None


logger = logging.getLogger(__name__)
PARSE_CACHE_TTL_SECONDS = 1800


def _parse_cache_key(original_url: str) -> str:
    normalized = extract_url(original_url) or original_url
    digest = hashlib.sha256(normalized.encode('utf-8')).hexdigest()
    return f'video:parse_cache:{digest}'


def _serialize_format(fmt) -> dict:
    data = fmt.model_dump() if hasattr(fmt, 'model_dump') else dict(fmt)
    download_headers = getattr(fmt, 'download_headers', None)
    if download_headers and 'download_headers' not in data:
        data['download_headers'] = dict(download_headers)
    return data


async def cache_parse_result(original_url: str, video_base) -> None:
    """Cache server-parsed formats in Redis so guest downloads stay scoped to parsed URLs."""
    redis = FastAPILimiter.redis
    if redis is None or video_base is None:
        return
    requested_url = extract_url(original_url)
    resolved_url = extract_url(getattr(video_base, 'original_url', None) or getattr(video_base, 'url', None) or original_url)
    formats = [_serialize_format(fmt) for fmt in (getattr(video_base, 'formats', None) or [])]
    payload = json.dumps({
        'original_url': resolved_url or requested_url,
        'title': getattr(video_base, 'title', None),
        'duration': getattr(video_base, 'duration', None),
        'video_id': getattr(video_base, 'video_id', None),
        'formats': formats,
    })
    keys = {_parse_cache_key(requested_url)}
    if resolved_url:
        keys.add(_parse_cache_key(resolved_url))
    try:
        for key in keys:
            await redis.set(key, payload, ex=PARSE_CACHE_TTL_SECONDS)
    except Exception as exc:
        logger.warning('Failed to cache parse result: %s', exc)


async def cached_format(original_url: str, format_id: str):
    """Look up a previously parsed format from Redis for unauthenticated downloads."""
    redis = FastAPILimiter.redis
    if redis is None:
        raise HTTPException(404, 'Please parse this video before downloading it.')
    try:
        raw = await redis.get(_parse_cache_key(original_url))
    except Exception as exc:
        logger.warning('Failed to read parse cache: %s', exc)
        raise HTTPException(503, 'Download cache is temporarily unavailable. Please try again.') from None
    if not raw:
        raise HTTPException(404, 'Please parse this video before downloading it.')
    if isinstance(raw, bytes):
        raw = raw.decode('utf-8')
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        raise HTTPException(404, 'Please parse this video before downloading it.') from None
    formats = data.get('formats') or []
    selected = next((entry for entry in formats if entry.get('format_id') == format_id), None)
    if not selected or not selected.get('url'):
        raise HTTPException(404, 'This format is unavailable. Please parse the video again.')
    record = SimpleNamespace(
        original_url=data.get('original_url') or extract_url(original_url),
        title=data.get('title'),
        duration=data.get('duration'),
        video_id=data.get('video_id'),
        formats=formats,
    )
    return record, selected


def owned_format(db, user_id, original_url, format_id):
    record = db.query(Video).filter(
        Video.users.any(id=user_id), Video.original_url == extract_url(original_url),
    ).order_by(Video.created_at.desc(), Video.id.desc()).first()
    if record is None:
        raise HTTPException(404, 'Please parse this video before downloading it.')
    selected = next((entry for entry in (record.formats or []) if entry.get('format_id') == format_id), None)
    if not selected or not selected.get('url'):
        raise HTTPException(404, 'This format is unavailable. Please parse the video again.')
    return record, selected


def _is_hls_or_dash(url: str) -> bool:
    return urlsplit(url).path.lower().endswith(('.m3u8', '.mpd'))


def _download_headers(record, selected, platform):
    headers = {'User-Agent': USER_AGENT, 'Accept-Encoding': 'identity'}
    raw_headers = selected.get('http_headers')
    if isinstance(raw_headers, dict):
        for key in ('User-Agent', 'Referer', 'Origin'):
            value = raw_headers.get(key)
            if isinstance(value, str) and value and '\r' not in value and '\n' not in value:
                headers[key] = value
    if 'Referer' not in headers:
        if platform:
            headers['Referer'] = f'https://www.{platform}.com/'
        else:
            parts = urlsplit(record.original_url or '')
            if parts.scheme in ('http', 'https') and parts.netloc:
                headers['Referer'] = f'{parts.scheme}://{parts.netloc}/'
    return headers


def _attachment_headers(title: str | None, extension: str, size: int | None = None) -> dict[str, str]:
    if not re.fullmatch(r'[a-zA-Z0-9]{1,8}', extension or ''):
        extension = 'mp4'
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', '_', title or 'video')[:150]
    filename = quote(f'{name}.{extension}', safe='')
    headers = {
        'Content-Disposition': f"attachment; filename=video.{extension}; filename*=UTF-8''{filename}",
        'Cache-Control': 'private, no-store',
        'X-Content-Type-Options': 'nosniff',
    }
    if size is not None:
        headers['Content-Length'] = str(size)
    return headers


async def _download_hls_stream(record, selected, headers, proxy):
    url = selected['url']
    await public_media_url(url)
    directory = tempfile.mkdtemp(prefix='tubesavely-hls-')
    output_path = Path(directory) / 'video.mp4'

    def cleanup():
        shutil.rmtree(directory, ignore_errors=True)

    header_lines = ''.join(
        f'{k}: {v}\r\n'
        for k, v in headers.items()
        if k.lower() in ('user-agent', 'referer', 'origin')
    )
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        '-y',
        '-loglevel', 'error',
    ]
    if header_lines:
        cmd.extend(['-headers', header_lines])
    if proxy:
        cmd.extend(['-http_proxy', proxy])
    cmd.extend(['-i', url, '-c', 'copy', '-movflags', '+faststart', str(output_path)])

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await asyncio.wait_for(proc.communicate(), timeout=240)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.communicate()
            raise HTTPException(502, 'Timed out while downloading media stream.') from None
        if proc.returncode != 0 or not output_path.is_file() or output_path.stat().st_size == 0:
            raise HTTPException(502, 'Unable to download from the video platform. Please try again.')
        size = output_path.stat().st_size

        async def file_chunks():
            try:
                with open(output_path, 'rb') as fp:
                    while True:
                        chunk = await asyncio.to_thread(fp.read, 65536)
                        if not chunk:
                            break
                        yield chunk
            finally:
                cleanup()

        return StreamingResponse(
            file_chunks(),
            media_type='video/mp4',
            headers=_attachment_headers(record.title, 'mp4', size=size),
            background=BackgroundTask(cleanup),
        )
    except Exception:
        cleanup()
        raise


async def download(db, user_id, original_url, format_id, include_audio=True, request=None):
    if user_id is not None:
        try:
            record, selected = owned_format(db, user_id, original_url, format_id)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            record, selected = await cached_format(original_url, format_id)
    else:
        record, selected = await cached_format(original_url, format_id)
    if is_youtube_url(record.original_url):
        return await youtube_download.download(record, selected, include_audio, user_id=user_id, request=request)
    platform = platform_of(record.original_url)
    headers = _download_headers(record, selected, platform)
    proxy = (platform_proxy(platform) if platform else settings.VIDEO_PROXY) or None
    if _is_hls_or_dash(selected['url']):
        return await _download_hls_stream(record, selected, headers, proxy)
    session = requests.AsyncSession(
        impersonate='chrome131', headers=headers, trust_env=False,
        proxy=proxy,
        timeout=(10, 240), max_clients=1,
    )
    response = None
    closed = False

    async def close():
        nonlocal closed
        if closed:
            return
        closed = True
        if response is not None:
            if getattr(response, 'quit_now', None) is not None:
                response.quit_now.set()
            await response.aclose()
        await session.close()

    try:
        url = selected['url']
        for _ in range(6):
            await public_media_url(url)
            response = await session.get(url, stream=True, allow_redirects=False)
            if response.status_code in (301, 302, 303, 307, 308):
                target = response.headers.get('location')
                await response.aclose()
                response = None
                if not target:
                    raise HTTPException(502, 'The video platform returned an invalid redirect.')
                url = urljoin(url, target)
                continue
            break
        else:
            raise HTTPException(502, 'The video platform returned too many redirects.')
        if response.status_code not in (200, 206):
            raise HTTPException(502, 'The video address expired or was refused. Please parse it again.')
        media_type = response.headers.get('content-type', '').split(';')[0].strip().lower()
        if not media_type.startswith(('video/', 'audio/')) and media_type not in ('application/octet-stream', 'binary/octet-stream'):
            raise HTTPException(502, 'The platform returned a web page instead of a video file.')
        iterator = response.aiter_content()
        first = await anext(iterator, b'')
        if not first or first.lstrip().lower().startswith((b'<!doctype', b'<html', b'<?xml', b'{', b'[')):
            raise HTTPException(502, 'The platform did not return a valid media file.')
        extension = selected.get('ext') or 'mp4'
        content_length = response.headers.get('content-length')
        size = int(content_length) if content_length and content_length.isdigit() else None

        async def chunks():
            try:
                yield first
                async for chunk in iterator:
                    if chunk:
                        yield chunk
            finally:
                await close()

        headers = _attachment_headers(record.title, extension, size=size)

        return StreamingResponse(
            chunks(),
            media_type=media_type,
            headers=headers,
            background=BackgroundTask(close),
        )
    except HTTPException:
        await close()
        raise
    except (requests.RequestsError, OSError, TimeoutError):
        await close()
        raise HTTPException(502, 'Unable to download from the video platform. Please try again.') from None
