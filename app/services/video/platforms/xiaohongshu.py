"""Xiaohongshu / RedNote parsing via share-link SSR state.

Share links (xhslink.com or xiaohongshu.com/...?xsec_token=...) render
the note into window.__INITIAL_STATE__. Fetching with a Chrome TLS
fingerprint (curl_cffi) avoids the risk-control wall; guest requests
get the 720p H.264 stream.
"""

import asyncio
import html
import json
import logging
import re
from urllib.parse import urlsplit

from app.schemas.video import VideoFormatBase
from app.services.video.runtime import VideoParseError

logger = logging.getLogger(__name__)

HOSTS = frozenset({
    'xiaohongshu.com', 'www.xiaohongshu.com',
    'rednote.com', 'www.rednote.com',
    'xhslink.com', 'xhslink.cn',
})
USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)


def is_xiaohongshu_url(url: str) -> bool:
    host = (urlsplit(url).hostname or '').lower()
    return host in HOSTS


def _fetch(url: str) -> str:
    from curl_cffi import requests

    resp = requests.get(url, impersonate='chrome', timeout=20)
    return resp.text


def _unescape(value: str) -> str:
    return value.replace('\\u002F', '/').replace('\\/', '/')


def _parse_state(page: str) -> dict | None:
    match = re.search(r'window\.__INITIAL_STATE__=(.+?)</script>', page, re.S)
    if not match:
        return None
    text = re.sub(r'(?<=[{,:])\s*undefined(?=[,}])', 'null', match.group(1))
    try:
        state = json.loads(text)
    except json.JSONDecodeError:
        return None
    detail = ((state.get('note') or {}).get('noteDetailMap')) or {}
    for entry in detail.values():
        note = entry.get('note') or entry
        if note:
            return note
    return None


def _formats_from_note(note: dict) -> list[dict]:
    stream = (((note.get('video') or {}).get('media')) or {}).get('stream') or {}
    formats = []
    for codec, items in stream.items():
        for item in items or []:
            master = item.get('masterUrl')
            if not master:
                continue
            fmt = VideoFormatBase(
                format_id=f'xhs-{codec}-{item.get("height") or "unknown"}',
                format_note=f'{item.get("width")}x{item.get("height")}',
                ext='mp4',
                height=item.get('height'),
                width=item.get('width'),
                filesize=item.get('size'),
                url=master,
                vcodec=codec,
                acodec='aac',
                resolution=f'{item.get("width")}x{item.get("height")}',
                protocol='https',
            )
            formats.append({
                **fmt.model_dump(),
                'download_headers': {'User-Agent': USER_AGENT, 'Referer': 'https://www.xiaohongshu.com/'},
                'direct_download': False,
            })
    return formats


def _formats_from_page(page: str) -> list[dict]:
    formats = []
    seen = set()
    for match in re.finditer(
        r'"width"\s*:\s*(\d+),.*?"height"\s*:\s*(\d+),.*?"masterUrl"\s*:\s*"([^"]+)"',
        page,
    ):
        width, height, master = int(match.group(1)), int(match.group(2)), _unescape(match.group(3))
        if master in seen:
            continue
        seen.add(master)
        fmt = VideoFormatBase(
            format_id=f'xhs-h264-{height}',
            format_note=f'{width}x{height}',
            ext='mp4',
            height=height,
            width=width,
            url=master,
            vcodec='h264',
            acodec='aac',
            resolution=f'{width}x{height}',
            protocol='https',
        )
        formats.append({
            **fmt.model_dump(),
            'download_headers': {'User-Agent': USER_AGENT, 'Referer': 'https://www.xiaohongshu.com/'},
            'direct_download': False,
        })
    if not formats:
        for master in re.findall(r'"masterUrl"\s*:\s*"([^"]+)"', page):
            master = _unescape(master)
            if master in seen:
                continue
            seen.add(master)
            fmt = VideoFormatBase(
                format_id='xhs-h264',
                ext='mp4',
                url=master,
                vcodec='h264',
                acodec='aac',
                protocol='https',
            )
            formats.append({
                **fmt.model_dump(),
                'download_headers': {'User-Agent': USER_AGENT, 'Referer': 'https://www.xiaohongshu.com/'},
                'direct_download': False,
            })
    return formats


async def parse(url: str) -> dict:
    page = await asyncio.to_thread(_fetch, url)
    note = _parse_state(page)
    title = ''
    author = ''
    thumbnail = ''
    formats = []
    if note:
        title = html.unescape(note.get('title') or '')
        author = ((note.get('user') or {}).get('nickname')) or ''
        images = note.get('imageList') or []
        if images:
            thumbnail = images[0].get('urlDefault') or images[0].get('url') or ''
        formats = _formats_from_note(note)
    if not formats:
        formats = _formats_from_page(page)
    if not formats:
        raise VideoParseError(
            'xiaohongshu_no_formats',
            '未能解析该小红书笔记，请使用 App 分享出来的完整链接（带 xsec_token），且链接不要过期。',
            400,
        )
    if not title:
        title_match = re.search(r'"displayTitle"\s*:\s*"([^"]+)"', page)
        if title_match:
            title = html.unescape(title_match.group(1))
    note_id_match = re.search(r'/(?:explore|discovery/item)/(\w+)', url)
    logger.info('xiaohongshu parse success formats=%d', len(formats))
    return {
        'url': url,
        'video_id': note_id_match.group(1) if note_id_match else '',
        'title': title,
        'description': None,
        'thumbnail': thumbnail,
        'duration': '0',
        'platform': 'xiaohongshu',
        'formats': formats,
        'view_count': '0',
        'like_count': '0',
        'author': author,
    }
