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
from anyio import CancelScope
from fastapi import HTTPException
from fastapi_limiter import FastAPILimiter
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.core.config import settings
from app.models.video import Video
from app.services.video.download_limits import check_proxy_download_size
from app.services.video.platforms.douyin_tiktok import USER_AGENT, platform_proxy
from app.services.video.urls import extract_url, platform_of
from app.services.video.runtime import VideoParseError, is_youtube_url
from app.services.video.platforms.youtube import download as youtube_download


def _normalized_url(original_url: str) -> str:
    try:
        return extract_url(original_url) or original_url
    except VideoParseError as exc:
        raise HTTPException(exc.code, str(exc)) from None


async def _resolve_public_addresses(host: str, port: int) -> list[tuple]:
    if not host or port not in (80, 443):
        raise ValueError('unsupported host or port')
    addresses = await asyncio.to_thread(socket.getaddrinfo, host, port, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses):
        raise ValueError('non-public address')
    return addresses


async def public_media_url(url):
    try:
        parts = urlsplit(url)
        if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username or parts.password or parts.port not in (None, 80, 443):
            raise ValueError
        port = parts.port or (443 if parts.scheme == 'https' else 80)
        await _resolve_public_addresses(parts.hostname, port)
    except (ValueError, OSError):
        raise HTTPException(400, 'The media address is not publicly accessible.') from None


logger = logging.getLogger(__name__)
PARSE_CACHE_TTL_SECONDS = 1800


def _parse_cache_key(original_url: str) -> str:
    normalized = _normalized_url(original_url)
    digest = hashlib.sha256(normalized.encode('utf-8')).hexdigest()
    return f'video:parse_cache:{digest}'


def _serialize_format(fmt) -> dict:
    data = fmt.model_dump() if hasattr(fmt, 'model_dump') else dict(fmt)
    download_headers = getattr(fmt, 'download_headers', None)
    if download_headers and 'download_headers' not in data:
        data['download_headers'] = dict(download_headers)
    direct_download = getattr(fmt, 'direct_download', None)
    if direct_download is not None and 'direct_download' not in data:
        data['direct_download'] = direct_download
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
    cache_key = _parse_cache_key(original_url)
    redis = FastAPILimiter.redis
    if redis is None:
        raise HTTPException(404, 'Please parse this video before downloading it.')
    try:
        raw = await redis.get(cache_key)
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
    normalized_url = _normalized_url(original_url)
    record = db.query(Video).filter(
        Video.users.any(id=user_id), Video.original_url == normalized_url,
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
    raw_headers = selected.get('download_headers') or selected.get('http_headers')
    if isinstance(raw_headers, dict):
        canonical = {'user-agent': 'User-Agent', 'referer': 'Referer', 'origin': 'Origin'}
        for raw_key, value in raw_headers.items():
            target_key = canonical.get(str(raw_key).lower())
            if target_key and isinstance(value, str) and value and '\r' not in value and '\n' not in value:
                headers[target_key] = value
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


def _parse_connect_authority(target: str) -> tuple[str, int]:
    if target.startswith('['):
        end = target.find(']')
        if end == -1 or end + 1 >= len(target) or target[end + 1] != ':':
            raise ValueError('invalid IPv6 authority')
        host = target[1:end]
        port_text = target[end + 2:]
    else:
        host, sep, port_text = target.rpartition(':')
        if not sep or not host:
            raise ValueError('missing port')
    if not port_text.isdigit():
        raise ValueError('invalid port')
    port = int(port_text)
    if port not in (80, 443):
        raise ValueError('disallowed port')
    return host, port


async def _relay_streams(
    reader_a: asyncio.StreamReader,
    writer_a: asyncio.StreamWriter,
    reader_b: asyncio.StreamReader,
    writer_b: asyncio.StreamWriter,
) -> None:
    async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
        try:
            while True:
                chunk = await src.read(65536)
                if not chunk:
                    break
                dst.write(chunk)
                await dst.drain()
        except (OSError, asyncio.CancelledError):
            pass
        finally:
            try:
                if dst.can_write_eof():
                    dst.write_eof()
            except OSError:
                pass

    await asyncio.gather(pipe(reader_a, writer_b), pipe(reader_b, writer_a))


async def _start_ssrf_safe_proxy(upstream_proxy: str | None = None):
    """Run an ephemeral localhost HTTP proxy that validates every target against public IPs."""
    upstream_parts = urlsplit(upstream_proxy) if upstream_proxy else None
    use_http_upstream = bool(
        upstream_parts and upstream_parts.scheme == 'http' and upstream_parts.hostname
    )

    async def handle_client(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter) -> None:
        remote_writer: asyncio.StreamWriter | None = None
        try:
            header_block = await asyncio.wait_for(client_reader.readuntil(b'\r\n\r\n'), timeout=10)
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError, OSError):
            client_writer.close()
            return

        try:
            lines = header_block.decode('latin-1').split('\r\n')
            request_line = lines[0].split(' ', 2)
            if len(request_line) != 3:
                raise ValueError('malformed request line')
            method, target, version = request_line
            method_upper = method.upper()

            if method_upper == 'CONNECT':
                host, port = _parse_connect_authority(target)
                addresses = await _resolve_public_addresses(host, port)
                if use_http_upstream:
                    up_port = upstream_parts.port or 8080
                    remote_reader, remote_writer = await asyncio.wait_for(
                        asyncio.open_connection(upstream_parts.hostname, up_port),
                        timeout=10,
                    )
                    remote_writer.write(header_block)
                    await remote_writer.drain()
                else:
                    family, _, _, _, sockaddr = addresses[0]
                    remote_reader, remote_writer = await asyncio.wait_for(
                        asyncio.open_connection(sockaddr[0], port, family=family),
                        timeout=10,
                    )
                    client_writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                    await client_writer.drain()
                await _relay_streams(client_reader, client_writer, remote_reader, remote_writer)
                return

            parts = urlsplit(target)
            if (
                parts.scheme.lower() != 'http'
                or not parts.hostname
                or parts.username
                or parts.password
                or parts.port not in (None, 80, 443)
            ):
                raise ValueError('disallowed proxy URL')
            port = parts.port or 80
            addresses = await _resolve_public_addresses(parts.hostname, port)

            if use_http_upstream:
                up_port = upstream_parts.port or 8080
                remote_reader, remote_writer = await asyncio.wait_for(
                    asyncio.open_connection(upstream_parts.hostname, up_port),
                    timeout=10,
                )
                remote_writer.write(header_block)
            else:
                family, _, _, _, sockaddr = addresses[0]
                remote_reader, remote_writer = await asyncio.wait_for(
                    asyncio.open_connection(sockaddr[0], port, family=family),
                    timeout=10,
                )
                path = parts.path or '/'
                if parts.query:
                    path = f'{path}?{parts.query}'
                forwarded_headers = [f'{method_upper} {path} {version}']
                for header_line in lines[1:-2]:
                    if not header_line:
                        continue
                    name = header_line.split(':', 1)[0].strip().lower()
                    if name in ('proxy-connection', 'proxy-authorization'):
                        continue
                    forwarded_headers.append(header_line)
                forwarded_headers.append('')
                forwarded_headers.append('')
                remote_writer.write('\r\n'.join(forwarded_headers).encode('latin-1'))

            await remote_writer.drain()
            await _relay_streams(client_reader, client_writer, remote_reader, remote_writer)
        except (ValueError, OSError, TimeoutError):
            try:
                client_writer.write(b'HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
                await client_writer.drain()
            except OSError:
                pass
        finally:
            if remote_writer is not None:
                remote_writer.close()
            client_writer.close()

    clients = set()

    def connected(reader, writer):
        task = asyncio.create_task(handle_client(reader, writer))
        clients.add(task)
        task.add_done_callback(clients.discard)

    server = await asyncio.start_server(connected, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]

    async def close_proxy():
        server.close()
        server.close_clients()
        for task in clients:
            task.cancel()
        await asyncio.gather(*clients, return_exceptions=True)
        await server.wait_closed()

    return close_proxy, f'http://127.0.0.1:{port}'


async def _download_hls_stream(record, selected, headers, proxy):
    url = selected['url']
    await public_media_url(url)

    header_lines = ''.join(
        f'{k}: {v}\r\n'
        for k, v in headers.items()
        if k.lower() in ('user-agent', 'referer', 'origin')
    )
    close_proxy, local_proxy_url = await _start_ssrf_safe_proxy(proxy)
    cmd = [
        imageio_ffmpeg.get_ffmpeg_exe(),
        '-y',
        '-loglevel', 'error',
        '-protocol_whitelist', 'http,https,tcp,tls,crypto',
        '-http_proxy', local_proxy_url,
    ]
    if header_lines:
        cmd.extend(['-headers', header_lines])
    # Stream a fragmented MP4 straight to the client. Downloading the whole
    # HLS stream to a temp file first left the browser at 0% for minutes.
    cmd.extend([
        '-i', url, '-c', 'copy',
        '-movflags', '+frag_keyframe+empty_moov+default_base_moof',
        '-f', 'mp4', 'pipe:1',
    ])

    child_env = {
        k: v for k, v in os.environ.items()
        if k.lower() not in ('http_proxy', 'https_proxy', 'all_proxy', 'no_proxy')
    }
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=child_env,
        )
    except BaseException:
        with CancelScope(shield=True):
            await close_proxy()
        raise

    async def drain_stderr():
        try:
            while await proc.stderr.read(65536):
                pass
        except Exception:
            pass

    stderr_task = asyncio.create_task(drain_stderr())
    closed = False

    async def cleanup():
        nonlocal closed
        if closed:
            return
        closed = True
        with CancelScope(shield=True):
            try:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                    # Drain stdout so a paused subprocess pipe cannot keep wait() blocked.
                    await proc.stdout.read()
                await proc.wait()
            finally:
                stderr_task.cancel()
                await asyncio.gather(stderr_task, return_exceptions=True)
                await close_proxy()

    # Fail fast (before committing to a 200 response) if ffmpeg cannot
    # produce anything, e.g. the playlist URL has expired.
    try:
        first = await asyncio.wait_for(proc.stdout.read(65536), timeout=60)
    except asyncio.TimeoutError:
        await cleanup()
        raise HTTPException(502, 'Timed out while downloading media stream.') from None
    except BaseException:
        await cleanup()
        raise
    if not first:
        await cleanup()
        raise HTTPException(502, 'Unable to download from the video platform. Please try again.')

    async def chunks():
        try:
            yield first
            while True:
                chunk = await proc.stdout.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            await cleanup()

    return StreamingResponse(
        chunks(),
        media_type='video/mp4',
        headers=_attachment_headers(record.title, 'mp4'),
        background=BackgroundTask(cleanup),
    )


async def download(db, user_id, original_url, format_id, include_audio=True, request=None, *, monitor_disconnect=True):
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
        return await youtube_download.download(
            record, selected, include_audio, user_id=user_id, request=request, monitor_disconnect=monitor_disconnect
        )
    platform = platform_of(record.original_url)
    headers = _download_headers(record, selected, platform)
    if platform:
        proxy = platform_proxy(platform) or None
    else:
        from app.services.video.platforms.registry import find_parser
        parser = find_parser(record.original_url or '')
        proxy = parser.proxy if parser else (settings.VIDEO_PROXY or None)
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
        with CancelScope(shield=True):
            try:
                if response is not None:
                    if getattr(response, 'quit_now', None) is not None:
                        response.quit_now.set()
                    await response.aclose()
            finally:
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
        content_length = response.headers.get('content-length')
        size = int(content_length) if content_length and content_length.isascii() and content_length.isdecimal() else None
        check_proxy_download_size(size)
        iterator = response.aiter_content()
        first = await anext(iterator, b'')
        if not first or first.lstrip().lower().startswith((b'<!doctype', b'<html', b'<?xml', b'{', b'[')):
            raise HTTPException(502, 'The platform did not return a valid media file.')
        extension = selected.get('ext') or 'mp4'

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
    except (requests.RequestsError, OSError, TimeoutError):
        await close()
        raise HTTPException(502, 'Unable to download from the video platform. Please try again.') from None
    except BaseException:
        await close()
        raise
