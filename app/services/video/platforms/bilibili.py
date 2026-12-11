"""Bilibili via the public web API with a guest buvid cookie.

Bilibili answers bare datacenter requests with HTTP 412. Bootstrapping a
guest buvid3/buvid4 cookie pair from the finger/spi endpoint first makes
the view/playurl APIs answer normally. No login needed; guest quality tops
out at 720p (qn=64) for most videos.
"""

import re
import time
from urllib.parse import parse_qs, urlsplit

import httpx

from app.services.video.platforms.base import ParsedFormat, ParsedVideo, ParserError, PlatformParser
from app.services.video.platforms.registry import register

# qn: 80=1080p (usually login-gated), 64=720p, 32=480p, 16=360p
QUALITIES = ((80, 1080), (64, 720), (32, 480), (16, 360))
_BVID = re.compile(r'\b(BV[0-9A-Za-z]{10})\b')

_buvid_cache = {'cookies': None, 'expires': 0.0}


def _parse_page(url: str, default: int = 1) -> int:
    raw = (parse_qs(urlsplit(url).query).get('p') or [''])[0]
    return int(raw) if raw.isdigit() and int(raw) > 0 else default


@register
class BilibiliParser(PlatformParser):
    name = 'bilibili'
    hosts = frozenset({'bilibili.com', 'www.bilibili.com', 'm.bilibili.com', 'b23.tv', 'bili2233.cn'})
    referer = 'https://www.bilibili.com/'

    async def _guest_cookies(self, client: httpx.AsyncClient, refresh: bool = False) -> dict:
        now = time.time()
        if not refresh and _buvid_cache['cookies'] and _buvid_cache['expires'] > now:
            return _buvid_cache['cookies']
        resp = await client.get('https://api.bilibili.com/x/frontend/finger/spi')
        resp.raise_for_status()
        data = resp.json().get('data') or {}
        cookies = {key: data[src] for key, src in (('buvid3', 'b_3'), ('buvid4', 'b_4')) if data.get(src)}
        _buvid_cache['cookies'] = cookies or None
        _buvid_cache['expires'] = now + 6 * 3600 if cookies else 0.0
        return cookies

    async def _api(self, client: httpx.AsyncClient, url: str, **params) -> dict:
        """GET a JSON API; on HTTP 412 refresh the guest cookie and retry once."""
        for attempt in (0, 1):
            resp = await client.get(url, params=params)
            if resp.status_code != 412 or attempt:
                break
            for name, value in (await self._guest_cookies(client, refresh=True)).items():
                client.cookies.set(name, value, domain='.bilibili.com')
        resp.raise_for_status()
        return resp.json()

    async def _resolve_bvid(self, client: httpx.AsyncClient, url: str) -> tuple[str | None, int]:
        page = _parse_page(url)
        match = _BVID.search(url)
        if match:
            return match.group(1), page
        # Short links (b23.tv) and av ids need one redirect / conversion hop.
        resp = await client.get(url, follow_redirects=True)
        final = str(resp.url)
        page = _parse_page(final, default=page)
        match = _BVID.search(final)
        if match:
            return match.group(1), page
        match = re.search(r'/video/av(\d+)', final)
        if match:
            payload = await self._api(client, 'https://api.bilibili.com/x/web-interface/view', aid=match.group(1))
            return (payload.get('data') or {}).get('bvid'), page
        return None, page

    async def parse(self, url: str) -> ParsedVideo:
        async with self.client() as client:
            for name, value in (await self._guest_cookies(client)).items():
                client.cookies.set(name, value, domain='.bilibili.com')

            bvid, page = await self._resolve_bvid(client, url)
            if not bvid:
                raise ParserError('url_invalid', '无法识别该哔哩哔哩链接。')

            payload = await self._api(client, 'https://api.bilibili.com/x/web-interface/view', bvid=bvid)
            if payload.get('code') != 0:
                raise ParserError('parse_failed', f"哔哩哔哩解析失败：{payload.get('message') or payload.get('code')}")
            info = payload['data']
            pages = info.get('pages') or []
            cid = info.get('cid')
            if pages:
                cid = pages[min(max(page, 1), len(pages)) - 1].get('cid', cid)

            formats, seen_qn = [], set()
            for qn, height in QUALITIES:
                data = (await self._api(
                    client, 'https://api.bilibili.com/x/player/playurl',
                    bvid=bvid, cid=cid, qn=qn, fnval=1,
                )).get('data') or {}
                actual_qn = data.get('quality')
                durl = data.get('durl') or []
                # Multi-segment streams cannot be served as a single file URL.
                if len(durl) != 1 or not durl[0].get('url') or actual_qn in seen_qn:
                    continue
                seen_qn.add(actual_qn)
                actual_height = dict(QUALITIES).get(actual_qn, height)
                formats.append(ParsedFormat(
                    format_id=f'bilibili-qn{actual_qn}',
                    url=durl[0]['url'],
                    height=actual_height,
                    filesize=durl[0].get('size'),
                ))

            stat = info.get('stat') or {}
            return ParsedVideo(
                video_id=bvid,
                title=info.get('title', ''),
                description=info.get('desc'),
                thumbnail=info.get('pic') or '',
                duration=info.get('duration') or 0,
                author=(info.get('owner') or {}).get('name', ''),
                view_count=stat.get('view') or 0,
                like_count=stat.get('like') or 0,
                formats=formats,
            )
