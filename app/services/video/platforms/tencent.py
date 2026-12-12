"""Tencent Video (v.qq.com) via the signed getvinfo API.

The unsigned getinfo endpoint (platform=10801) returns HLS playlists on
IP-based tc.qq.com hosts whose segments stall from non-China egress, so
downloads through the server never start. The signed getvinfo endpoint
(platform=10901, cKey) returns direct HTTPS MP4 URLs on smtcdns instead,
which the browser can download directly. Guest access gives 480p/720p
for most content; VIP/DRM content exposes a preview file only.
"""

import json
import random
import re
import string
import time
from urllib.parse import urlsplit

import httpx

from app.services.video.platforms.base import ParsedFormat, ParsedVideo, ParserError, PlatformParser
from app.services.video.platforms.registry import register
from app.vendor.yt_dlp.aes import aes_cbc_encrypt_bytes

DEFINITIONS = ('shd', 'hd', 'sd')
APP_VERSION = '3.5.57'
PLATFORM = '10901'


def extract_ids(url: str) -> tuple[str | None, str | None]:
    match = re.search(r'/x/cover/(\w+)/(\w+)\.html', urlsplit(url).path)
    if match:
        return match.group(2), match.group(1)
    match = re.search(r'/x/page/(\w+)\.html', urlsplit(url).path)
    if match:
        return match.group(1), None
    match = re.search(r'[?&]vid=(\w+)', url)
    return (match.group(1) if match else None), None


def _ckey(video_id: str, url: str, guid: str, user_agent: str) -> str:
    payload = (f'{video_id}|{int(time.time())}|mg3c3b04ba|{APP_VERSION}|{guid}|'
               f'{PLATFORM}|{url[:48]}|{user_agent.lower()[:48]}||Mozilla|Netscape|Windows x86_64|00|')
    return aes_cbc_encrypt_bytes(
        bytes(f'|{sum(map(ord, payload))}|{payload}', 'utf-8'),
        b'Ok\xda\xa3\x9e/\x8c\xb0\x7f^r-\x9e\xde\xf3\x14',
        b'\x01PJ\xf3V\xe6\x19\xcf.B\xbb\xa6\x8c?p\xf9',
        padding_mode='whitespace').hex().upper()


@register
class TencentParser(PlatformParser):
    name = 'tencent'
    hosts = frozenset({'v.qq.com', 'm.v.qq.com'})
    referer = 'https://v.qq.com/'
    # yt-dlp parses v.qq.com but returns a placeholder title, zero duration
    # and no thumbnail, so this parser must run first.
    prefer_custom = True

    async def _getvinfo(self, client: httpx.AsyncClient, url: str,
                        vid: str, cid: str | None, defn: str) -> dict | None:
        guid = ''.join(random.choices(string.digits + string.ascii_lowercase, k=16))
        params = {
            'vid': vid, 'cid': cid or '', 'cKey': _ckey(vid, url, guid, self.user_agent),
            'encryptVer': '8.1', 'spcaptiontype': '0', 'sphls': '0', 'dtype': '0',
            'defn': defn, 'spsrt': '2', 'sphttps': '1', 'otype': 'json', 'spwm': '1',
            'hevclv': '28', 'drm': '40', 'spvideo': '4', 'spsfrhdr': '100',
            'host': 'v.qq.com', 'referer': 'v.qq.com', 'ehost': url,
            'appVer': APP_VERSION, 'platform': PLATFORM, 'guid': guid,
            'flowid': ''.join(random.choices(string.digits + string.ascii_lowercase, k=32)),
        }
        resp = await client.get('https://h5vv6.video.qq.com/getvinfo', params=params)
        text = resp.text
        if text.startswith('QZOutputJson='):
            text = text[len('QZOutputJson='):]
        try:
            return json.loads(text.rstrip().rstrip(';'))
        except json.JSONDecodeError:
            return None

    async def _thumbnail(self, client: httpx.AsyncClient, vid: str, cid: str | None) -> str:
        # The desktop play page is a JS shell with no cover data, and the
        # puui.qpic.cn cover patterns only return a placeholder image.
        # The mobile play page embeds real cover URLs (new_pic_vt/hz).
        params = {'vid': vid}
        if cid:
            params['cid'] = cid
        try:
            resp = await client.get('https://m.v.qq.com/x/m/play', params=params, headers={
                'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
                              'AppleWebKit/605.1.15 Safari/604.1',
                'Referer': 'https://m.v.qq.com/',
            })
        except httpx.HTTPError:
            return ''
        page = resp.text.replace('\\u002F', '/').replace('\\/', '/')
        # Prefer the vertical poster: the horizontal one can be a
        # multi-megabyte PNG.
        for key in ('new_pic_vt', 'new_pic_hz'):
            found = re.search(rf'"{key}"\s*:\s*"(https?[^"]+)"', page)
            if found:
                return found.group(1)
        return ''

    async def parse(self, url: str) -> ParsedVideo:
        vid, cid = extract_ids(url)
        if not vid:
            raise ParserError('url_invalid', '无法识别该腾讯视频链接，请使用单集播放页链接。')
        formats, seen = [], set()
        title, duration = '', 0
        async with self.client() as client:
            thumbnail = await self._thumbnail(client, vid, cid)
            for defn in DEFINITIONS:
                data = await self._getvinfo(client, url, vid, cid, defn)
                vi_list = (((data or {}).get('vl') or {}).get('vi')) or []
                if not vi_list:
                    continue
                vi = vi_list[0]
                title = title or vi.get('ti', '')
                # td is a float string for some definitions ('15141.1').
                duration = duration or int(float(vi.get('td') or 0))
                ui_list = ((vi.get('ul') or {}).get('ui')) or []
                if not ui_list or not vi.get('fn'):
                    continue
                # drm is the string '0'/'1'. DRM/VIP content still exposes
                # a preview MP4; keep it, labelled, rather than falling
                # back to yt-dlp's placeholder metadata for the same file.
                is_preview = str(vi.get('drm')) == '1'
                ui = ui_list[0]
                if ui.get('hls') or not ui.get('url'):
                    continue
                # The API silently downgrades unavailable definitions; the
                # entry flagged `sl == 1` is the one actually served.
                fi_list = ((data.get('fl') or {}).get('fi')) or []
                fi = next((f for f in fi_list if f.get('sl') == 1), None) \
                    or next((f for f in fi_list if f.get('name') == defn), {})
                actual = fi.get('name') or defn
                if actual in seen:
                    continue
                seen.add(actual)
                formats.append(ParsedFormat(
                    format_id=f'tencent-{actual}',
                    url=f"{ui['url']}{vi['fn']}?vkey={vi.get('fvkey', '')}",
                    height=fi.get('height'),
                    width=fi.get('width'),
                    # fi.fs is the full-length size; preview files differ,
                    # so don't show a wrong size for them.
                    filesize=None if is_preview else fi.get('fs'),
                    note=(fi.get('resolution') or actual) + (' 试看' if is_preview else ''),
                    protocol='https',
                ))
        return ParsedVideo(video_id=vid, title=title, thumbnail=thumbnail,
                           duration=duration, formats=formats)
