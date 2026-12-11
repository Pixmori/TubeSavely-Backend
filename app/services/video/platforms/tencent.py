"""Tencent Video (v.qq.com) via the public getinfo API.

Guest requests to vv.video.qq.com/getinfo with platform=10801 return format
metadata plus HLS playlist URLs without login (480p/720p for most content;
VIP content may only expose a preview).
"""

import json
import re
from urllib.parse import urlsplit

import httpx

from app.services.video.platforms.base import ParsedFormat, ParsedVideo, ParserError, PlatformParser
from app.services.video.platforms.registry import register

DEFINITIONS = ('shd', 'hd', 'sd')


def extract_vid(url: str) -> str | None:
    match = re.search(r'/x/(?:cover/\w+|page)/(\w+)\.html', urlsplit(url).path)
    if match:
        return match.group(1)
    match = re.search(r'[?&]vid=(\w+)', url)
    return match.group(1) if match else None


@register
class TencentParser(PlatformParser):
    name = 'tencent'
    hosts = frozenset({'v.qq.com', 'm.v.qq.com'})
    referer = 'https://v.qq.com/'
    # yt-dlp parses v.qq.com but returns a placeholder title, zero duration
    # and no thumbnail, so this parser must run first.
    prefer_custom = True

    async def _getinfo(self, client: httpx.AsyncClient, vid: str, defn: str) -> dict | None:
        resp = await client.get('https://vv.video.qq.com/getinfo', params={
            'vid': vid, 'defn': defn, 'otype': 'json', 'platform': '10801',
            'fhdswitch': 1, 'show1080p': 1, 'dtype': 3,
        })
        text = resp.text
        if text.startswith('QZOutputJson='):
            text = text[len('QZOutputJson='):]
        try:
            return json.loads(text.rstrip().rstrip(';'))
        except json.JSONDecodeError:
            return None

    async def parse(self, url: str) -> ParsedVideo:
        vid = extract_vid(url)
        if not vid:
            raise ParserError('url_invalid', '无法识别该腾讯视频链接，请使用单集播放页链接。')
        formats, seen = [], set()
        title, duration = '', 0
        async with self.client() as client:
            for defn in DEFINITIONS:
                data = await self._getinfo(client, vid, defn)
                vi_list = (((data or {}).get('vl') or {}).get('vi')) or []
                if not vi_list:
                    continue
                vi = vi_list[0]
                title = title or vi.get('ti', '')
                # td is a float string for some definitions ('15141.1').
                duration = duration or int(float(vi.get('td') or 0))
                ui_list = ((vi.get('ul') or {}).get('ui')) or []
                if not ui_list:
                    continue
                # drm is the string '0'/'1'. DRM/VIP content still exposes
                # preview streams (hls.et seconds); keep them, labelled,
                # rather than falling back to yt-dlp's placeholder metadata
                # for the same previews.
                is_preview = str(vi.get('drm')) == '1'
                ui = ui_list[0]
                playlist = (ui.get('hls') or {}).get('pt')
                if not playlist or not ui.get('url'):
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
                filesize = fi.get('fs')
                if is_preview and filesize and duration:
                    # fi.fs is the full-length size; the stream is only the
                    # preview window (hls.et seconds). Scale the estimate.
                    preview_seconds = (ui.get('hls') or {}).get('et') or 0
                    if preview_seconds:
                        filesize = int(filesize * preview_seconds / duration)
                formats.append(ParsedFormat(
                    format_id=f'tencent-{actual}',
                    url=ui['url'] + playlist,
                    height=fi.get('height'),
                    width=fi.get('width'),
                    filesize=filesize,
                    note=(fi.get('resolution') or actual) + (' 试看' if is_preview else ''),
                    protocol='m3u8_native',
                ))
        # getinfo carries no cover field, and the puui.qpic.cn cover
        # patterns only return a 120x120 placeholder image, so leave the
        # thumbnail empty rather than showing a fake cover.
        return ParsedVideo(video_id=vid, title=title,
                           duration=duration, formats=formats)
