"""Registry, discovery and unified execution of custom platform parsers."""

from __future__ import annotations

import importlib
import logging
import pkgutil

import httpx
try:
    from curl_cffi.requests.errors import RequestsError as _CurlRequestsError
except ImportError:  # pragma: no cover - optional dependency
    _CurlRequestsError = ()

_NETWORK_ERRORS = (httpx.TimeoutException, httpx.TransportError, TimeoutError, OSError, _CurlRequestsError)

from app.services.video.platforms.base import ParsedVideo, ParserError, PlatformParser
from app.services.video.runtime import VideoParseError

logger = logging.getLogger(__name__)

_PARSERS: list[PlatformParser] = []
_loaded = False
_SKIP_MODULES = {'base', 'registry'}


def register(cls: type[PlatformParser]) -> type[PlatformParser]:
    """Class decorator: instantiate and register a parser."""
    if not cls.name or not cls.hosts:
        raise ValueError(f'{cls.__name__} must define `name` and `hosts`')
    if any(parser.name == cls.name for parser in _PARSERS):
        raise ValueError(f'duplicate platform parser name: {cls.name}')
    _PARSERS.append(cls())
    return cls


def load_parsers() -> list[PlatformParser]:
    """Import every single-file module in ``platforms`` once (no wiring needed)."""
    global _loaded
    if not _loaded:
        package = importlib.import_module('app.services.video.platforms')
        for module in pkgutil.iter_modules(package.__path__):
            if module.ispkg or module.name in _SKIP_MODULES:
                continue
            importlib.import_module(f'{package.__name__}.{module.name}')
        _loaded = True
    return _PARSERS


def find_parser(url: str) -> PlatformParser | None:
    return next((parser for parser in load_parsers() if parser.matches(url)), None)


def _safe_https(url: str | None) -> str:
    url = url or ''
    return 'https://' + url[len('http://'):] if url.startswith('http://') else url


def build_response(parser: PlatformParser, url: str, video: ParsedVideo) -> dict:
    """Single place that shapes the parse response for every custom parser."""
    from app.schemas.video import VideoFormatBase

    formats = []
    used_ids: set[str] = set()
    seen_urls: set[str] = set()
    for item in video.formats:
        if not item.url or item.url in seen_urls:
            continue
        seen_urls.add(item.url)
        format_id, suffix = item.format_id, 1
        while format_id in used_ids:
            suffix += 1
            format_id = f'{item.format_id}-{suffix}'
        used_ids.add(format_id)
        resolution = f'{item.width}x{item.height}' if item.width and item.height else (
            f'{item.height}p' if item.height else None
        )
        model = VideoFormatBase(
            format_id=format_id,
            format_note=item.note or (f'{item.height}p' if item.height else None),
            ext=item.ext,
            height=item.height,
            width=item.width,
            filesize=item.filesize,
            fps=item.fps,
            tbr=item.tbr,
            url=item.url,
            vcodec=item.vcodec,
            acodec=item.acodec,
            resolution=resolution,
            protocol=item.protocol,
        )
        formats.append({
            **model.model_dump(),
            'download_headers': dict(item.headers or parser.download_headers),
            'direct_download': False,
        })
    if not formats:
        raise ParserError('no_formats', '该视频没有可下载的格式，可能需要登录或会员。')
    formats.sort(key=lambda fmt: fmt.get('height') or 0, reverse=True)
    return {
        'url': url,
        'video_id': video.video_id,
        'title': video.title or '',
        'description': video.description,
        'thumbnail': _safe_https(video.thumbnail),
        'duration': str(int(video.duration or 0)),
        'platform': parser.name,
        'formats': formats,
        'view_count': str(int(video.view_count or 0)),
        'like_count': str(int(video.like_count or 0)),
        'author': video.author or '',
    }


def _translate(parser: PlatformParser, error: Exception) -> VideoParseError:
    if isinstance(error, ParserError):
        reason = error.reason if error.reason.startswith(f'{parser.name}_') else f'{parser.name}_{error.reason}'
        return VideoParseError(reason, str(error), error.code)
    if isinstance(error, VideoParseError):
        return error
    if isinstance(error, _NETWORK_ERRORS):
        return VideoParseError(
            f'{parser.name}_network_error', '视频平台连接失败或超时，请稍后重试。', 503,
        )
    return VideoParseError(
        f'{parser.name}_upstream_changed', '该平台页面或接口发生变化，暂时无法解析该链接。', 502,
    )


async def run_parser(parser: PlatformParser, url: str) -> dict:
    """Run a parser; always returns a response dict or raises VideoParseError."""
    try:
        video = await parser.parse(url)
        if not isinstance(video, ParsedVideo):
            raise TypeError('parser must return ParsedVideo')
        result = build_response(parser, url, video)
    except Exception as error:
        translated = _translate(parser, error)
        unexpected = translated.reason.endswith('_upstream_changed') and not isinstance(error, VideoParseError)
        log = logger.exception if unexpected else logger.warning
        log('%s parser failed (%s)', parser.name, translated.reason)
        raise translated from None
    logger.info('%s parser succeeded %s formats=%d', parser.name, result['video_id'], len(result['formats']))
    return result


__all__ = ['register', 'load_parsers', 'find_parser', 'build_response', 'run_parser']
