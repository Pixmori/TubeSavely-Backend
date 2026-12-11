"""Bilibili parsing via the public web API with a guest buvid cookie.

Bilibili answers bare datacenter requests with HTTP 412. Bootstrapping a
guest buvid3/buvid4 cookie pair from the finger/spi endpoint first makes
the view/playurl APIs answer normally, from any egress. No login needed;
guest quality tops out at 720p (qn=64) for most videos.
"""

import logging
import re
import time
from urllib.parse import urlsplit

import httpx

from app.schemas.video import VideoFormatBase
from app.services.video_runtime import VideoParseError

logger = logging.getLogger(__name__)

HOSTS = frozenset({
    'bilibili.com', 'www.bilibili.com', 'm.bilibili.com',
    'b23.tv', 'bili2233.cn',
})
USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
# qn: 80=1080p (usually login-gated), 64=720p, 32=480p, 16=360p
QUALITIES = ((80, 1080), (64, 720), (32, 480), (16, 360))

_buvid_cache = {'cookies': None, 'expires': 0.0}


def is_bilibili_url(url: str) -> bool:
    host = (urlsplit(url).hostname or '').lower()
    return host in HOSTS


async def _guest_cookies(client: httpx.AsyncClient) -> dict:
    now = time.time()
    if _buvid_cache['cookies'] and _buvid_cache['expires'] > now:
        return _buvid_cache['cookies']
    resp = await client.get('https://api.bilibili.com/x/frontend/finger/spi')
    data = resp.json().get('data') or {}
    cookies = {}
    if data.get('b_3'):
        cookies['buvid3'] = data['b_3']
    if data.get('b_4'):
        cookies['buvid4'] = data['b_4']
    if cookies:
        _buvid_cache['cookies'] = cookies
        _buvid_cache['expires'] = now + 6 * 3600
    return cookies


async def _resolve_bvid(client: httpx.AsyncClient, url: str) -> str | None:
    match = re.search(r'\b(BV[0-9A-Za-z]{10})\b', url)
    if match:
        return match.group(1)
    # Short links (b23.tv) and av ids need one redirect / conversion hop.
    resp = await client.get(url, follow_redirects=True)
    final = str(resp.url)
    match = re.search(r'\b(BV[0-9A-Za-z]{10})\b', final)
    if match:
        return match.group(1)
    match = re.search(r'/video/av(\d+)', final)
    if match:
        resp = await client.get(
            'https://api.bilibili.com/x/web-interface/view',
            params={'aid': match.group(1)},
        )
        return ((resp.json().get('data') or {}).get('bvid'))
    return None


async def parse(url: str) -> dict:
    headers = {'User-Agent': USER_AGENT, 'Referer': 'https://www.bilibili.com/'}
    async with httpx.AsyncClient(headers=headers, timeout=15) as client:
        cookies = await _guest_cookies(client)
        for name, value in cookies.items():
            client.cookies.set(name, value, domain='.bilibili.com')

        bvid = await _resolve_bvid(client, url)
        if not bvid:
            raise VideoParseError('bilibili_url_invalid', '无法识别该哔哩哔哩链接。', 400)

        resp = await client.get(
            'https://api.bilibili.com/x/web-interface/view', params={'bvid': bvid}
        )
        payload = resp.json()
        if payload.get('code') != 0:
            raise VideoParseError(
                'bilibili_parse_failed',
                f"哔哩哔哩解析失败：{payload.get('message') or payload.get('code')}",
                400,
            )
        info = payload['data']
        cid = info.get('cid')
        pages = info.get('pages') or []
        if pages:
            cid = pages[0].get('cid', cid)

        formats = []
        seen_qn = set()
        for qn, height in QUALITIES:
            resp = await client.get(
                'https://api.bilibili.com/x/player/playurl',
                params={'bvid': bvid, 'cid': cid, 'qn': qn, 'fnval': 1},
            )
            data = resp.json().get('data') or {}
            actual_qn = data.get('quality')
            durl = data.get('durl') or []
            if not durl or not durl[0].get('url') or actual_qn in seen_qn:
                continue
            seen_qn.add(actual_qn)
            actual_height = dict(QUALITIES).get(actual_qn, height)
            fmt = VideoFormatBase(
                format_id=f'bilibili-qn{actual_qn}',
                format_note=f'{actual_height}p',
                ext='mp4',
                height=actual_height,
                filesize=durl[0].get('size'),
                url=durl[0]['url'],
                vcodec='h264',
                acodec='aac',
                resolution=f'{actual_height}p',
                protocol='https',
            )
            formats.append({
                **fmt.model_dump(),
                'download_headers': {
                    'User-Agent': USER_AGENT,
                    'Referer': 'https://www.bilibili.com/',
                },
                'direct_download': False,
            })

        if not formats:
            raise VideoParseError('bilibili_no_formats', '该哔哩哔哩视频没有可下载的格式。', 400)

        stat = info.get('stat') or {}
        owner = info.get('owner') or {}
        thumbnail = info.get('pic') or ''
        if thumbnail.startswith('http://'):
            thumbnail = 'https://' + thumbnail[len('http://'):]
        logger.info('bilibili parse success %s formats=%d', bvid, len(formats))
        return {
            'url': url,
            'video_id': bvid,
            'title': info.get('title', ''),
            'description': info.get('desc'),
            'thumbnail': thumbnail,
            'duration': str(int(info.get('duration') or 0)),
            'platform': 'bilibili',
            'formats': formats,
            'view_count': str(stat.get('view') or 0),
            'like_count': str(stat.get('like') or 0),
            'author': owner.get('name', ''),
        }
