"""Kuaishou parsing via the mobile share page.

Desktop pages hide video data behind a captcha wall for datacenter
IPs, but the mobile share page (v.m.chenzhongtech.com/fw/photo/...)
renders window.INIT_STATE with the video URLs for guest requests
when fetched with a mobile User-Agent and Chrome TLS fingerprint.
"""

import asyncio
import json
import logging
import os
import re
from urllib.parse import urlsplit

from app.schemas.video import VideoFormatBase
from app.services.video.runtime import VideoParseError

logger = logging.getLogger(__name__)

HOSTS = frozenset({
    'kuaishou.com', 'www.kuaishou.com', 'v.kuaishou.com', 'kuaishou.cn',
    'v.m.chenzhongtech.com', 'm.gifshow.com',
})
MOBILE_UA = (
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
    'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 '
    'Mobile/15E148 Safari/604.1'
)


def is_kuaishou_url(url: str) -> bool:
    host = (urlsplit(url).hostname or '').lower()
    return host in HOSTS or host.endswith('.chenzhongtech.com')


def _fetch_photo(url: str) -> dict:
    from curl_cffi import requests

    session = requests.Session(impersonate='chrome')
    proxy = os.environ.get('CN_PROXY') or None
    resp = session.get(
        url,
        headers={'User-Agent': MOBILE_UA, 'Referer': 'https://v.kuaishou.com/'},
        allow_redirects=False,
        timeout=20,
        proxy=proxy,
    )
    location = resp.headers.get('location', '')
    if location:
        location = location.replace('/fw/long-video/', '/fw/photo/')
        resp = session.get(location, headers={'User-Agent': MOBILE_UA}, timeout=20, proxy=proxy)
    match = re.search(r'window\.INIT_STATE\s*=\s*(.*?)</script>', resp.text, re.S)
    if not match:
        return {}
    try:
        state = json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}
    for value in state.values():
        if isinstance(value, dict) and 'photo' in value:
            return value['photo'] or {}
    return {}


async def parse(url: str) -> dict:
    photo = {}
    last_error = None
    for _ in range(2):
        try:
            photo = await asyncio.to_thread(_fetch_photo, url)
            break
        except Exception as error:  # network timeouts are common on this route
            last_error = error
    if not photo:
        raise VideoParseError(
            'kuaishou_no_formats',
            '未能解析该快手作品，请使用 App 分享链接重试。',
            400,
        ) from last_error
    formats = []
    seen = set()
    candidates = []
    for item in photo.get('mainMvUrls') or []:
        if item.get('url'):
            candidates.append(item['url'])
    if photo.get('photoUrl'):
        candidates.append(photo['photoUrl'])
    manifest = ((photo.get('manifest') or {}).get('adaptationSet') or [{}])[0]
    for rep in manifest.get('representation') or []:
        if rep.get('url'):
            candidates.append(rep['url'])
    for index, video_url in enumerate(candidates):
        if video_url in seen:
            continue
        seen.add(video_url)
        fmt = VideoFormatBase(
            format_id=f'kuaishou-{index}',
            ext='mp4',
            height=photo.get('height'),
            width=photo.get('width'),
            url=video_url,
            vcodec='h264',
            acodec='aac',
            protocol='https',
        )
        formats.append({
            **fmt.model_dump(),
            'download_headers': {'User-Agent': MOBILE_UA, 'Referer': 'https://v.kuaishou.com/'},
            'direct_download': False,
        })
    if not formats:
        raise VideoParseError('kuaishou_no_formats', '该快手作品没有可下载的视频。', 400)
    logger.info('kuaishou parse success formats=%d', len(formats))
    return {
        'url': url,
        'video_id': str(photo.get('id') or ''),
        'title': photo.get('caption') or '',
        'description': None,
        'thumbnail': photo.get('coverUrl') or '',
        'duration': str(int((photo.get('duration') or 0) / 1000)),
        'platform': 'kuaishou',
        'formats': formats,
        'view_count': str(photo.get('viewCount') or 0),
        'like_count': str(photo.get('likeCount') or 0),
        'author': photo.get('userName') or '',
    }
