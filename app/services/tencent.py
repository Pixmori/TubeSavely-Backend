"""Tencent Video (v.qq.com) parsing via the public getinfo API.

Guest requests to vv.video.qq.com/getinfo with platform=10801 return
format metadata plus HLS playlist URLs without login (480p/720p for
most content; VIP content may only expose a preview).
"""

import json
import logging
import re
from urllib.parse import urlsplit

import httpx

from app.schemas.video import VideoFormatBase
from app.services.video_runtime import VideoParseError

logger = logging.getLogger(__name__)

HOSTS = frozenset({'v.qq.com', 'm.v.qq.com'})
USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
DEFINITIONS = ('shd', 'hd', 'sd')


def is_tencent_url(url: str) -> bool:
    host = (urlsplit(url).hostname or '').lower()
    return host in HOSTS


def _extract_vid(url: str) -> str | None:
    path = urlsplit(url).path
    match = re.search(r'/x/(?:cover|page)/\w+/(\w+)\.html', path)
    if match:
        return match.group(1)
    match = re.search(r'/x/page/(\w+)\.html', path)
    if match:
        return match.group(1)
    match = re.search(r'[?&]vid=(\w+)', url)
    if match:
        return match.group(1)
    return None


async def _getinfo(client: httpx.AsyncClient, vid: str, defn: str) -> dict | None:
    resp = await client.get(
        'https://vv.video.qq.com/getinfo',
        params={
            'vid': vid, 'defn': defn, 'otype': 'json', 'platform': '10801',
            'fhdswitch': 1, 'show1080p': 1, 'dtype': 3,
        },
    )
    text = resp.text
    if text.startswith('QZOutputJson='):
        text = text[len('QZOutputJson='):]
    text = text.rstrip().rstrip(';')
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


async def parse(url: str) -> dict:
    vid = _extract_vid(url)
    if not vid:
        raise VideoParseError('tencent_url_invalid', '无法识别该腾讯视频链接，请使用单集播放页链接。', 400)
    headers = {'User-Agent': USER_AGENT, 'Referer': 'https://v.qq.com/'}
    async with httpx.AsyncClient(headers=headers, timeout=15) as client:
        formats = []
        seen = set()
        title = ''
        duration = 0
        for defn in DEFINITIONS:
            data = await _getinfo(client, vid, defn)
            if not data:
                continue
            vi_list = ((data.get('vl') or {}).get('vi')) or []
            if not vi_list:
                continue
            vi = vi_list[0]
            title = title or vi.get('ti', '')
            duration = duration or int(vi.get('td') or 0)
            if vi.get('drm'):
                continue
            ui_list = ((vi.get('ul') or {}).get('ui')) or []
            if not ui_list:
                continue
            ui = ui_list[0]
            hls = ui.get('hls') or {}
            playlist = hls.get('pt')
            if not playlist or not ui.get('url'):
                continue
            keyid = vi.get('keyid', '')
            format_id = keyid.rsplit('.', 1)[-1] if keyid else defn
            if format_id in seen:
                continue
            seen.add(format_id)
            fi_list = ((data.get('fl') or {}).get('fi')) or []
            fi = next((f for f in fi_list if f.get('name') == defn), fi_list[0] if fi_list else {})
            height = fi.get('height')
            fmt = VideoFormatBase(
                format_id=f'tencent-{defn}',
                format_note=fi.get('resolution') or defn,
                ext='mp4',
                height=height,
                width=fi.get('width'),
                filesize=fi.get('fs'),
                url=ui['url'] + playlist,
                vcodec='h264',
                acodec='aac',
                resolution=fi.get('resolution'),
                protocol='m3u8_native',
            )
            formats.append({
                **fmt.model_dump(),
                'download_headers': {'User-Agent': USER_AGENT, 'Referer': 'https://v.qq.com/'},
                'direct_download': False,
            })
        if not formats:
            raise VideoParseError('tencent_no_formats', '该腾讯视频没有可下载的格式，可能需要会员。', 400)
        logger.info('tencent parse success %s formats=%d', vid, len(formats))
        return {
            'url': url,
            'video_id': vid,
            'title': title,
            'description': None,
            'thumbnail': '',
            'duration': str(duration),
            'platform': 'tencent',
            'formats': formats,
            'view_count': '0',
            'like_count': '0',
            'author': '',
        }
