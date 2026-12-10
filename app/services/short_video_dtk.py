"""Fallback Douyin/TikTok parser backed by a self-hosted DTK API instance."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.services import short_video
from app.services.video_runtime import VideoParseError
from app.services.video_urls import content_id, platform_of

logger = logging.getLogger(__name__)

MAX_WAIT_SECONDS = 30.0
POLL_INTERVAL_SECONDS = 1.0
UNAVAILABLE_ERROR_CODES = frozenset({
    'NOT_FOUND',
    'CONTENT_NOT_FOUND',
    'CONTENT_DELETED',
    'CONTENT_PRIVATE',
    'CONTENT_UNAVAILABLE',
})


def dtk_base_url() -> str:
    return (settings.DTK_API_BASE_URL or '').strip().rstrip('/')


def dtk_wait_seconds() -> float:
    try:
        value = float(settings.DTK_API_WAIT_SECONDS)
    except (TypeError, ValueError):
        value = 20.0
    return max(0.0, min(value, MAX_WAIT_SECONDS))


def dtk_timeout_seconds(wait_seconds: float) -> float:
    try:
        value = float(settings.DTK_API_TIMEOUT_SECONDS)
    except (TypeError, ValueError):
        value = 35.0
    minimum = wait_seconds + 5.0 if wait_seconds > 0 else 5.0
    return max(minimum, value)


def _request_headers() -> dict[str, str]:
    headers = {'Accept': 'application/json'}
    api_key = (settings.DTK_API_KEY or '').strip()
    if api_key:
        headers['X-API-Key'] = api_key
    return headers


CONTAINER_EXTENSIONS = frozenset({'mp4', 'webm', 'mov', 'flv', 'm4v', 'mkv'})


def _stream_ext_and_codec(stream: dict[str, Any]) -> tuple[str, str | None]:
    raw = str(stream.get('format') or '').strip().lower().lstrip('.')
    if raw in CONTAINER_EXTENSIONS:
        return raw, None
    return 'mp4', (raw or None)


def _stream_urls(stream: dict[str, Any]) -> list[str]:
    candidates: list[Any] = []
    if stream.get('url'):
        candidates.append(stream.get('url'))
    extra = stream.get('urls')
    if isinstance(extra, list):
        candidates.extend(extra)
    return short_video.urls(candidates)


def _cover_url(media: dict[str, Any]) -> str:
    covers = media.get('covers')
    if not isinstance(covers, list):
        return ''
    for cover in covers:
        if isinstance(cover, dict):
            candidates = _stream_urls(cover)
            if candidates:
                return candidates[0]
    return ''


def _handle_dtk_error(error: Any, platform: str, status_code: int | None = None) -> None:
    if isinstance(error, dict):
        code = str(error.get('code') or '').strip().upper()
    else:
        code = ''
    logger.warning(
        'DTK fallback failed for %s (status=%s, code=%s)',
        platform,
        status_code,
        code or 'unknown',
    )
    if code in UNAVAILABLE_ERROR_CODES:
        raise short_video.failure(platform, 'content_unavailable', 404)
    if code == 'INVALID_URL':
        raise short_video.failure(platform, 'unsupported_url', 400)


def map_content(content: Any, platform: str, original_url: str) -> dict[str, Any] | None:
    """Convert a DTK normalized Content payload to TubeSavely's video dict shape."""
    if not isinstance(content, dict) or not content:
        return None

    declared_platform = str(content.get('platform') or '').strip().lower()
    resolved_platform = declared_platform if declared_platform in short_video.NAMES else platform

    if content.get('is_deleted') or content.get('is_private'):
        raise short_video.failure(resolved_platform, 'content_unavailable', 404)

    kind = str(content.get('kind') or 'video').strip().lower()
    if kind == 'image_album':
        raise short_video.failure(resolved_platform, 'unsupported_album', 422)
    if kind == 'live':
        raise short_video.failure(resolved_platform, 'unsupported_url', 400)

    media = content.get('media') if isinstance(content.get('media'), dict) else {}
    clean_formats: list[dict[str, Any]] = []
    watermarked_formats: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def add_stream(stream: Any, label: str) -> None:
        if not isinstance(stream, dict):
            return
        width = short_video.number(stream.get('width'))
        height = short_video.number(stream.get('height'))
        bitrate = short_video.number(stream.get('bitrate'))
        size_bytes = short_video.number(stream.get('size_bytes'))
        ext, vcodec = _stream_ext_and_codec(stream)
        watermark = bool(stream.get('watermark'))
        target = watermarked_formats if watermark else clean_formats
        for index, stream_url in enumerate(_stream_urls(stream)):
            if stream_url in seen_urls:
                continue
            seen_urls.add(stream_url)
            target.append({
                'format_id': f'{label}-{index}',
                'format_note': '带水印' if watermark else label,
                'url': stream_url,
                'ext': ext,
                'width': width,
                'height': height,
                'resolution': f'{width}x{height}' if width and height else None,
                'filesize': size_bytes,
                'fps': None,
                'tbr': bitrate / 1000 if bitrate else None,
                'vcodec': vcodec,
            })

    streams = media.get('streams')
    if isinstance(streams, list):
        for index, stream in enumerate(streams):
            add_stream(stream, f'bitrate-{index}')
    add_stream(media.get('video'), 'play')

    formats = clean_formats or watermarked_formats
    if not formats:
        return None

    if resolved_platform == 'tiktok':
        unbound = [
            item for item in formats
            if 'webapp-prime' not in (urlsplit(item['url']).hostname or '').lower()
        ]
        if unbound:
            formats = unbound

    formats.sort(
        key=lambda item: (
            max(item['height'] or 0, item['width'] or 0),
            item['tbr'] or 0,
            resolved_platform == 'tiktok' and urlsplit(item['url']).hostname == 'www.tiktok.com',
        ),
        reverse=True,
    )

    author = content.get('author') if isinstance(content.get('author'), dict) else {}
    author_name = str(author.get('nickname') or author.get('unique_id') or '').strip()
    title_text = str(content.get('title') or '').strip()
    desc_text = str(content.get('description') or '').strip()
    fallback_title = (
        f'{author_name} 的视频' if author_name else f'{short_video.NAMES[resolved_platform]} 视频'
    )

    stats = content.get('stats') if isinstance(content.get('stats'), dict) else {}
    duration_ms = short_video.number(content.get('duration_ms')) or 0
    video_id = (
        str(content.get('content_id') or '').strip()
        or content_id(original_url, resolved_platform)
        or str(abs(hash(original_url)))
    )

    return {
        'url': original_url,
        'video_id': video_id,
        'platform': resolved_platform,
        'title': title_text or desc_text or fallback_title,
        'description': desc_text or title_text,
        'thumbnail': _cover_url(media),
        'duration': str(int(duration_ms / 1000)),
        'author': author_name,
        'formats': formats,
        'view_count': short_video.number(stats.get('play_count')) or 0,
        'like_count': short_video.number(stats.get('digg_count')) or 0,
    }


def _safe_json(response: httpx.Response) -> dict[str, Any] | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


async def parse(url: str, platform: str | None = None) -> dict[str, Any] | None:
    """Fallback to DTK POST /api/v1/parse (with ?wait= and task polling)."""
    base_url = dtk_base_url()
    if not base_url:
        return None
    resolved_platform = platform or platform_of(url)
    if not resolved_platform:
        return None

    wait_seconds = dtk_wait_seconds()
    total_timeout = dtk_timeout_seconds(wait_seconds)
    deadline = time.monotonic() + total_timeout

    params: dict[str, Any] = {'lang': 'zh'}
    if wait_seconds > 0:
        params['wait'] = wait_seconds

    try:
        async with httpx.AsyncClient(headers=_request_headers(), trust_env=False) as client:
            initial_timeout = max(5.0, min(total_timeout, wait_seconds + 10.0))
            response = await client.post(
                f'{base_url}/api/v1/parse',
                params=params,
                json={'url': url, 'include_raw': False},
                timeout=initial_timeout,
            )
            payload = _safe_json(response)
            if payload is None:
                logger.warning('DTK fallback returned non-JSON response (status=%s)', response.status_code)
                return None

            if response.status_code == 200 and payload.get('success') is True:
                return map_content(payload.get('data'), resolved_platform, url)

            if response.status_code != 202 or payload.get('success') is not True:
                _handle_dtk_error(payload.get('error'), resolved_platform, response.status_code)
                return None

            task_data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
            task_id = str(task_data.get('task_id') or '').strip()
            if not task_id:
                logger.warning('DTK fallback returned 202 without task_id')
                return None

            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning('DTK fallback timed out polling task %s', task_id)
                    return None
                await asyncio.sleep(min(POLL_INTERVAL_SECONDS, remaining))
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    logger.warning('DTK fallback timed out polling task %s', task_id)
                    return None

                poll_resp = await client.get(
                    f'{base_url}/api/v1/tasks/{task_id}',
                    params={'lang': 'zh'},
                    timeout=min(10.0, max(1.0, remaining)),
                )
                poll_payload = _safe_json(poll_resp)
                if poll_payload is None:
                    logger.warning('DTK task poll returned non-JSON response (status=%s)', poll_resp.status_code)
                    return None

                if poll_resp.status_code != 200 or poll_payload.get('success') is not True:
                    _handle_dtk_error(poll_payload.get('error'), resolved_platform, poll_resp.status_code)
                    return None

                view = poll_payload.get('data') if isinstance(poll_payload.get('data'), dict) else {}
                state = str(view.get('state') or '').strip().lower()
                if state == 'done':
                    return map_content(view.get('data'), resolved_platform, url)
                if state == 'failed':
                    _handle_dtk_error(view.get('error'), resolved_platform, poll_resp.status_code)
                    return None
                if state not in ('queued', 'running'):
                    logger.warning('DTK task %s returned unexpected state %s', task_id, state or 'empty')
                    return None
    except VideoParseError:
        raise
    except (httpx.HTTPError, TimeoutError, OSError) as exc:
        logger.warning('DTK fallback request failed for %s (%s)', resolved_platform, type(exc).__name__)
        return None
