"""Refresh and download YouTube in one extractor session, including audio."""

import asyncio
import ipaddress
import logging
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import quote, urlsplit

import imageio_ffmpeg
from anyio import CancelScope
from fastapi import HTTPException
from starlette.background import BackgroundTask
from starlette.responses import StreamingResponse

from app.core.config import settings
from app.services.video.download_limits import proxy_download_max_bytes
from app.vendor import yt_dlp
from app.services.video.runtime import (
    ExtractorLogger, VideoParseError, extraction_error,
    javascript_runtimes, youtube_cookie_file, youtube_proxy, youtube_proxy_candidates,
    mark_youtube_proxy_bad, mark_youtube_proxy_good, initialize_youtube_guest,
)
from app.services.video.platforms.youtube.pot import apply_youtube_pot_options

logger = logging.getLogger(__name__)

_global_download_semaphore = asyncio.Semaphore(max(1, settings.YOUTUBE_DOWNLOAD_MAX_CONCURRENCY))
_user_download_semaphores: dict[int | str, asyncio.Semaphore] = {}
_user_semaphore_refs: dict[int | str, int] = {}
_global_waiting_downloads = 0


class ClientDisconnected(Exception):
    pass


def _user_semaphore(user_id: int | str) -> asyncio.Semaphore:
    return _user_download_semaphores.setdefault(
        user_id,
        asyncio.Semaphore(max(1, settings.YOUTUBE_DOWNLOAD_MAX_PER_USER)),
    )


def _retain_user_semaphore(user_id: int | str) -> asyncio.Semaphore:
    sem = _user_semaphore(user_id)
    _user_semaphore_refs[user_id] = _user_semaphore_refs.get(user_id, 0) + 1
    return sem


def _release_user_semaphore_ref(user_id: int | str, sem: asyncio.Semaphore) -> None:
    remaining = _user_semaphore_refs.get(user_id, 0) - 1
    if remaining <= 0:
        _user_semaphore_refs.pop(user_id, None)
        if _user_download_semaphores.get(user_id) is sem:
            _user_download_semaphores.pop(user_id, None)
    else:
        _user_semaphore_refs[user_id] = remaining


async def _acquire_download_slots(user_id: int | str, request=None):
    global _global_waiting_downloads
    user_sem = _retain_user_semaphore(user_id)

    try:
        await asyncio.wait_for(user_sem.acquire(), timeout=0.05)
    except TimeoutError:
        _release_user_semaphore_ref(user_id, user_sem)
        raise HTTPException(429, 'You already have a YouTube download running. Please wait for it to finish.') from None
    except BaseException:
        _release_user_semaphore_ref(user_id, user_sem)
        raise

    try:
        await asyncio.wait_for(_global_download_semaphore.acquire(), timeout=0.05)
        return user_sem
    except TimeoutError:
        if _global_waiting_downloads >= max(0, settings.YOUTUBE_DOWNLOAD_QUEUE_SIZE):
            user_sem.release()
            _release_user_semaphore_ref(user_id, user_sem)
            raise HTTPException(429, 'The YouTube download queue is full. Please try again shortly.') from None
    except BaseException:
        user_sem.release()
        _release_user_semaphore_ref(user_id, user_sem)
        raise

    _global_waiting_downloads += 1
    try:
        while True:
            try:
                await asyncio.wait_for(_global_download_semaphore.acquire(), timeout=0.25)
                return user_sem
            except TimeoutError:
                if request is not None and await request.is_disconnected():
                    raise ClientDisconnected()
    except BaseException:
        user_sem.release()
        _release_user_semaphore_ref(user_id, user_sem)
        raise
    finally:
        _global_waiting_downloads -= 1


def _youtube_max_bytes() -> int:
    return min(settings.YOUTUBE_MAX_FILE_MB * 1024 * 1024, proxy_download_max_bytes())


def _validate_download_limits(record, selected):
    try:
        duration = int(float(getattr(record, 'duration', 0) or 0))
    except (TypeError, ValueError):
        duration = 0
    if duration and duration > settings.YOUTUBE_MAX_DURATION_SECONDS:
        raise HTTPException(413, 'This video is too long to download through the server.')

    max_bytes = _youtube_max_bytes()
    try:
        estimated = int(selected.get('filesize') or selected.get('filesize_approx') or 0)
    except (TypeError, ValueError):
        estimated = 0
    if estimated and estimated > max_bytes:
        raise HTTPException(413, 'This video format is too large to download through the server.')



def format_selector(selected, include_audio=True):
    identity = str(selected.get('format_id', ''))
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', identity):
        raise HTTPException(400, 'Invalid YouTube format.')
    if include_audio and selected.get('vcodec') != 'none' and selected.get('acodec') == 'none':
        audio_ext = 'webm' if selected.get('ext') == 'webm' else 'm4a'
        return f'{identity}+bestaudio[ext={audio_ext}]/{identity}+bestaudio'
    return identity


def fetch(original_url, selected, directory, include_audio=True, cached_info=None, cancel_event=None):
    """Re-extract URLs and use yt-dlp's headers, cookies and chunked downloader."""
    runtime = javascript_runtimes()
    if not runtime:
        raise HTTPException(503, 'The YouTube download runtime is unavailable.')
    deadline = time.monotonic() + min(240, settings.VIDEO_PROXY_DOWNLOAD_MAX_SECONDS)
    max_bytes = _youtube_max_bytes()

    def progress(status):
        if cancel_event is not None and cancel_event.is_set():
            raise yt_dlp.utils.DownloadError('YouTube download cancelled')
        if time.monotonic() > deadline:
            raise yt_dlp.utils.DownloadError('YouTube download timed out')
        downloaded = int(status.get('downloaded_bytes') or 0)
        if downloaded > max_bytes:
            raise yt_dlp.utils.DownloadError('YouTube download exceeded the server size limit')

    output_ext = 'webm' if selected.get('ext') == 'webm' else 'mp4'
    options = {
        'quiet': True, 'noprogress': True, 'logger': ExtractorLogger(),
        'cachedir': False, 'noplaylist': True, 'js_runtimes': runtime,
        'socket_timeout': 10, 'retries': 1, 'fragment_retries': 1,
        'extractor_retries': 0, 'http_chunk_size': 5 * 1024 * 1024,
        'max_filesize': max_bytes,
        'format': format_selector(selected, include_audio), 'merge_output_format': output_ext,
        'ffmpeg_location': imageio_ffmpeg.get_ffmpeg_exe(),
        'outtmpl': str(Path(directory) / 'video.%(ext)s'),
        'progress_hooks': [progress], 'proxy': youtube_proxy(),
    }
    with youtube_cookie_file(settings.YOUTUBE_COOKIES_BASE64) as cookies:
        if cookies:
            options['cookiefile'] = cookies
        apply_youtube_pot_options(options, has_cookies=bool(cookies))
        candidates = [''] if selected.get('direct_download') is True else youtube_proxy_candidates()
        attempts = [(candidates[0], cached_info)]
        attempts.extend((proxy, None) for proxy in candidates)
        if candidates[0]:
            attempts.append(('', None))
        for attempt, (proxy, current_info) in enumerate(attempts):
            if cancel_event is not None and cancel_event.is_set():
                raise HTTPException(499, 'Client closed the download request.')
            if time.monotonic() > deadline:
                raise HTTPException(504, 'YouTube download timed out. Please try again.')
            try:
                with yt_dlp.YoutubeDL({**options, 'proxy': proxy}) as downloader:
                    if current_info:
                        downloader.process_ie_result(current_info, download=True)
                    else:
                        if not cookies:
                            initialize_youtube_guest(downloader)
                        downloader.extract_info(original_url, download=True)
                mark_youtube_proxy_good(proxy)
                break
            except Exception as error:
                reason = extraction_error(error).reason
                if current_info and '403' in str(error):
                    logger.warning('Cached YouTube stream was refused; refreshing its manifest')
                    continue
                if proxy and reason in ('youtube_auth_required', 'video_network_error') and attempt + 1 < len(attempts):
                    mark_youtube_proxy_bad(proxy)
                    logger.warning('YouTube download via %s failed (%s); rotating egress', proxy, reason)
                    for partial in Path(directory).glob('video.*.part'):
                        partial.unlink(missing_ok=True)
                    continue
                logger.warning('YouTube native download failed: %s', reason)
                if reason == 'youtube_auth_required':
                    raise HTTPException(503, str(extraction_error(error))) from None
                if reason == 'video_network_error':
                    raise HTTPException(504, 'YouTube download timed out. Please try again.') from None
                raise HTTPException(502, 'YouTube refused the download session. Please check the platform Cookies or server network.') from None
    path = Path(directory) / f'video.{output_ext}'
    if not path.is_file() or not path.stat().st_size:
        # A progressive/audio-only source can have a different native extension.
        candidates = [p for p in Path(directory).glob('video.*') if p.suffix in ('.mp4', '.webm', '.m4a', '.mp3')]
        if len(candidates) != 1:
            raise HTTPException(502, 'YouTube did not produce a complete media file.')
        path = candidates[0]
    return path


def _valid_ip(candidate: str | None) -> str | None:
    if not candidate:
        return None
    try:
        return str(ipaddress.ip_address(candidate.strip()))
    except ValueError:
        return None


def _guest_slot_key(request) -> str:
    client_host = _valid_ip(getattr(getattr(request, 'client', None), 'host', None))
    return f"guest:{client_host or 'unknown'}"


async def download(record, selected, include_audio=True, user_id: int | None = 0, request=None, *, monitor_disconnect=True):
    _validate_download_limits(record, selected)
    cached_formats = []
    for candidate in getattr(record, 'formats', None) or []:
        host = (urlsplit(candidate.get('url') or '').hostname or '').lower()
        if not host.endswith('.googlevideo.com'):
            continue
        safe_headers = {key: value for key, value in (candidate.get('download_headers') or {}).items()
                        if key.lower() in ('user-agent', 'referer', 'origin', 'accept', 'accept-language')
                        and isinstance(value, str) and '\r' not in value and '\n' not in value}
        cached_formats.append({**candidate, 'http_headers': safe_headers})
    cached_info = {'id': getattr(record, 'video_id', None) or 'video',
                   'title': record.title or 'video', 'webpage_url': record.original_url,
                   'extractor': 'youtube', 'formats': cached_formats} if cached_formats and selected.get('download_headers') else None
    slot_key = user_id if user_id is not None else _guest_slot_key(request)
    disconnect_request = request if monitor_disconnect else None
    temporary = tempfile.TemporaryDirectory(prefix='tubesavely-youtube-')
    try:
        user_sem = await _acquire_download_slots(slot_key, request=disconnect_request)
    except BaseException:
        temporary.cleanup()
        raise
    released = False

    def cleanup():
        nonlocal released
        if released:
            return
        released = True
        try:
            temporary.cleanup()
        finally:
            user_sem.release()
            _global_download_semaphore.release()
            _release_user_semaphore_ref(slot_key, user_sem)

    cancel_event = threading.Event()
    fetch_task = asyncio.create_task(asyncio.to_thread(
        fetch,
        record.original_url,
        selected,
        temporary.name,
        include_audio,
        cached_info,
        cancel_event,
    ))
    disconnected = False
    try:
        while not fetch_task.done():
            await asyncio.wait({fetch_task}, timeout=0.25)
            if disconnect_request is not None and await disconnect_request.is_disconnected():
                disconnected = True
                cancel_event.set()
        path = await fetch_task
        if disconnected:
            raise HTTPException(499, 'Client closed the download request.')
        size = path.stat().st_size
        if size > _youtube_max_bytes():
            raise HTTPException(413, 'The prepared video is too large to download through the server.')
    except VideoParseError as error:
        cleanup()
        raise HTTPException(error.code, str(error)) from None
    except asyncio.CancelledError:
        cancel_event.set()
        # Keep the download slot until the native worker has finished using it.
        with CancelScope(shield=True):
            try:
                await asyncio.gather(fetch_task, return_exceptions=True)
            finally:
                cleanup()
        raise
    except BaseException:
        cleanup()
        raise

    async def body():
        try:
            with path.open('rb') as source:
                while chunk := await asyncio.to_thread(source.read, 256 * 1024):
                    yield chunk
        finally:
            cleanup()

    title = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]', '_', record.title or 'video')[:150]
    extension = path.suffix.lstrip('.')
    media_kind = 'audio' if selected.get('vcodec') == 'none' else 'video'
    mime_type = f'{media_kind}/webm' if extension == 'webm' else ('audio/mp4' if extension == 'm4a' else f'{media_kind}/mp4')
    return StreamingResponse(body(), media_type=mime_type, headers={
        'Content-Disposition': f"attachment; filename=video.{extension}; filename*=UTF-8''{quote(title + path.suffix, safe='')}",
        'Content-Length': str(size), 'Cache-Control': 'private, no-store',
        'X-Content-Type-Options': 'nosniff',
    }, background=BackgroundTask(cleanup))
