"""Contract for custom platform parsers.

A custom parser is the fallback used when yt-dlp cannot parse a URL. To add
a platform, create ``app/services/video/platforms/<name>.py`` containing one
class decorated with ``@register``::

    @register
    class ExampleParser(PlatformParser):
        name = 'example'
        hosts = frozenset({'example.com', 'www.example.com'})

        async def parse(self, url: str) -> ParsedVideo:
            async with self.client() as client:
                ...
            return ParsedVideo(video_id=..., title=..., formats=[ParsedFormat(...)])

The parser only extracts data. Everything else is handled by the framework
(see ``registry.py``): host matching, HTTP client / proxy / UA defaults,
response shaping (https thumbnails, string counters, sorted + de-duplicated
formats, download headers), and error translation. In particular:

* raise ``ParserError(reason, message)`` for expected failures;
* any other exception (network, JSON, KeyError...) is translated for you,
  so never catch-and-wrap errors inside a parser;
* never build the response dict yourself.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from app.core.config import settings
from app.services.video.runtime import VideoParseError

DEFAULT_USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)


class ParserError(VideoParseError):
    """Expected, user-facing parse failure raised by a custom parser.

    ``reason`` is a machine-readable code (prefixed with the parser name by
    the framework), ``message`` is shown to the user, ``code`` is the HTTP
    status (default 400).
    """

    def __init__(self, reason: str, message: str, code: int = 400):
        super().__init__(reason, message, code)


@dataclass
class ParsedFormat:
    format_id: str
    url: str
    ext: str = 'mp4'
    height: int | None = None
    width: int | None = None
    filesize: int | None = None
    fps: int | None = None
    tbr: float | None = None
    vcodec: str | None = 'h264'
    acodec: str | None = 'aac'
    protocol: str = 'https'
    note: str | None = None
    # Overrides the parser's ``download_headers`` for this format only.
    headers: dict[str, str] | None = None


@dataclass
class ParsedVideo:
    video_id: str
    title: str
    formats: list[ParsedFormat]
    thumbnail: str = ''
    description: str | None = None
    duration: int = 0
    author: str = ''
    view_count: int = 0
    like_count: int = 0


class PlatformParser:
    #: Short unique id, also stored as the video's ``platform``.
    name: str = ''
    #: Exact lowercase hostnames handled by this parser.
    hosts: frozenset[str] = frozenset()
    #: Headers sent while parsing *and* when downloading the media file.
    user_agent: str = DEFAULT_USER_AGENT
    referer: str = ''
    timeout: float = 15
    domestic: bool = False
    #: Run before yt-dlp instead of after it. For platforms where yt-dlp
    #: "succeeds" but with placeholder metadata (no real title/thumbnail).
    prefer_custom: bool = False

    def matches(self, url: str) -> bool:
        return (urlsplit(url).hostname or '').lower() in self.hosts

    @property
    def download_headers(self) -> dict[str, str]:
        headers = {'User-Agent': self.user_agent}
        if self.referer:
            headers['Referer'] = self.referer
        return headers

    @property
    def proxy(self) -> str | None:
        """Egress used for parsing; matches what the downloader uses."""
        if self.domestic:
            cn_proxy = os.environ.get('CN_PROXY')
            if cn_proxy:
                return cn_proxy
        return settings.VIDEO_PROXY or None

    def client(self, **kwargs) -> httpx.AsyncClient:
        """HTTP client preconfigured with headers, timeout and proxy."""
        kwargs.setdefault('headers', self.download_headers)
        kwargs.setdefault('timeout', self.timeout)
        kwargs.setdefault('proxy', self.proxy)
        kwargs.setdefault('trust_env', False)
        return httpx.AsyncClient(**kwargs)

    async def parse(self, url: str) -> ParsedVideo:
        raise NotImplementedError
