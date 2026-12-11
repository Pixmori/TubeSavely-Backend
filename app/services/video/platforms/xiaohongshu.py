"""Xiaohongshu / RedNote via share-link SSR state.

Share links (xhslink.com or xiaohongshu.com/...?xsec_token=...) render the
note into window.__INITIAL_STATE__. Fetching with a Chrome TLS fingerprint
(curl_cffi) avoids the risk-control wall; guest requests get 720p H.264.
"""

import asyncio
import html
import json
import re

from app.services.video.platforms.base import ParsedFormat, ParsedVideo, ParserError, PlatformParser
from app.services.video.platforms.registry import register

_NOTE_ID = re.compile(r'/(?:explore|discovery/item)/(\w+)')
_MASTER_OBJECT = re.compile(r'\{[^{}]*"masterUrl"\s*:\s*"[^"]+"[^{}]*\}')


def _unescape(value: str) -> str:
    value = value.replace('\\u002F', '/').replace('\\/', '/')
    # CDN URLs come back as http://; browsers block those as mixed content
    # on the https site. The CDN serves the same object over https.
    if value.startswith('http://'):
        value = 'https://' + value[len('http://'):]
    return value


def parse_state(page: str) -> dict | None:
    match = re.search(r'window\.__INITIAL_STATE__=(.+?)</script>', page, re.S)
    if not match:
        return None
    text = re.sub(r'(?<=[{,:])\s*undefined(?=[,}])', 'null', match.group(1))
    try:
        state = json.loads(text)
    except json.JSONDecodeError:
        return None
    for entry in (((state.get('note') or {}).get('noteDetailMap')) or {}).values():
        note = (entry or {}).get('note')
        if note:
            return note
    return None


def _formats_from_note(note: dict) -> list[ParsedFormat]:
    stream = (((note.get('video') or {}).get('media')) or {}).get('stream') or {}
    formats = []
    for codec, items in stream.items():
        for index, item in enumerate(items or []):
            if item.get('masterUrl'):
                formats.append(ParsedFormat(
                    format_id=f'xhs-{codec}-{item.get("height") or index}',
                    url=_unescape(item['masterUrl']),
                    height=item.get('height'), width=item.get('width'),
                    filesize=item.get('size'), vcodec=codec,
                ))
    return formats


def _formats_from_page(page: str) -> list[ParsedFormat]:
    """Fallback: scan flat JSON objects that carry a masterUrl."""
    formats = []
    for index, chunk in enumerate(_MASTER_OBJECT.findall(page)):
        master = re.search(r'"masterUrl"\s*:\s*"([^"]+)"', chunk).group(1)

        def number(key):
            found = re.search(rf'"{key}"\s*:\s*(\d+)', chunk)
            return int(found.group(1)) if found else None

        height = number('height')
        formats.append(ParsedFormat(
            format_id=f'xhs-h264-{height or index}',
            url=_unescape(master), height=height, width=number('width'),
            filesize=number('size'),
        ))
    return formats


@register
class XiaohongshuParser(PlatformParser):
    name = 'xiaohongshu'
    hosts = frozenset({
        'xiaohongshu.com', 'www.xiaohongshu.com', 'rednote.com', 'www.rednote.com',
        'xhslink.com', 'xhslink.cn',
    })
    referer = 'https://www.xiaohongshu.com/'
    timeout = 20

    def _fetch(self, url: str) -> tuple[str, str]:
        from curl_cffi import requests

        resp = requests.get(url, impersonate='chrome', timeout=self.timeout, proxy=self.proxy)
        return resp.text, str(resp.url)

    async def parse(self, url: str) -> ParsedVideo:
        page, final_url = await asyncio.to_thread(self._fetch, url)
        note = parse_state(page) or {}
        formats = _formats_from_note(note) or _formats_from_page(page)
        if not formats:
            raise ParserError(
                'no_formats',
                '未能解析该小红书笔记，请使用 App 分享出来的完整链接（带 xsec_token），且链接不要过期。',
            )
        title = html.unescape(note.get('title') or '')
        if not title:
            found = re.search(r'"displayTitle"\s*:\s*"([^"]+)"', page)
            title = html.unescape(found.group(1)) if found else ''
        images = note.get('imageList') or [{}]
        thumbnail = images[0].get('urlDefault') or images[0].get('url') or ''
        if not thumbnail:
            # SSR state sometimes lacks the note; og:image still has the cover.
            found = re.search(r'property="og:image"\s+content="([^"]+)"', page)
            thumbnail = html.unescape(found.group(1)) if found else ''
        note_id = note.get('noteId') or next(
            (m.group(1) for m in map(_NOTE_ID.search, (final_url, url)) if m), '')
        duration = ((note.get('video') or {}).get('capa') or {}).get('duration') or 0
        if not duration:
            found = re.search(r'"videoDuration"\s*:\s*(\d+)', page)
            duration = int(found.group(1)) // 1000 if found else 0
        liked = str((note.get('interactInfo') or {}).get('likedCount') or '0')
        return ParsedVideo(
            video_id=note_id,
            title=title,
            thumbnail=thumbnail,
            duration=duration,
            author=(note.get('user') or {}).get('nickname') or '',
            like_count=int(liked) if liked.isdigit() else 0,
            formats=formats,
        )
