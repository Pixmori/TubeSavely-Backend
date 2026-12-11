"""Kuaishou parsing via the mobile share page.

Desktop pages hide video data behind a captcha wall for datacenter IPs, but
the mobile share page (v.m.chenzhongtech.com/fw/photo/...) renders
window.INIT_STATE with the video URLs for guest requests when fetched with
a mobile User-Agent and Chrome TLS fingerprint.
"""

import asyncio
import json
import re
from urllib.parse import urlsplit

from app.services.video.platforms.base import ParsedFormat, ParsedVideo, ParserError, PlatformParser
from app.services.video.platforms.registry import register

MOBILE_UA = (
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) '
    'AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 '
    'Mobile/15E148 Safari/604.1'
)


@register
class KuaishouParser(PlatformParser):
    name = 'kuaishou'
    hosts = frozenset({
        'kuaishou.com', 'www.kuaishou.com', 'v.kuaishou.com', 'kuaishou.cn',
        'v.m.chenzhongtech.com', 'm.gifshow.com',
    })
    user_agent = MOBILE_UA
    referer = 'https://v.kuaishou.com/'
    timeout = 20
    domestic = True

    def matches(self, url: str) -> bool:
        host = (urlsplit(url).hostname or '').lower()
        return host in self.hosts or host.endswith('.chenzhongtech.com')

    def _fetch_photo(self, url: str) -> dict:
        from curl_cffi import requests

        session = requests.Session(impersonate='chrome')
        resp = session.get(
            url, headers=self.download_headers, allow_redirects=False,
            timeout=self.timeout, proxy=self.proxy,
        )
        location = resp.headers.get('location', '')
        if location:
            location = location.replace('/fw/long-video/', '/fw/photo/')
            resp = session.get(
                location, headers={'User-Agent': self.user_agent},
                timeout=self.timeout, proxy=self.proxy,
            )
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

    async def parse(self, url: str) -> ParsedVideo:
        photo = {}
        last_error = None
        for _ in range(2):
            try:
                photo = await asyncio.to_thread(self._fetch_photo, url)
                break
            except Exception as error:  # network timeouts are common on this route
                last_error = error
        if not photo:
            if last_error is not None:
                raise last_error
            raise ParserError('no_formats', '未能解析该快手作品，请使用 App 分享链接重试。')

        candidates = [item['url'] for item in (photo.get('mainMvUrls') or []) if item.get('url')]
        if photo.get('photoUrl'):
            candidates.append(photo['photoUrl'])
        manifest = ((photo.get('manifest') or {}).get('adaptationSet') or [{}])[0]
        candidates.extend(rep['url'] for rep in (manifest.get('representation') or []) if rep.get('url'))

        formats = [
            ParsedFormat(
                format_id=f'kuaishou-{index}',
                url=video_url,
                height=photo.get('height'),
                width=photo.get('width'),
            )
            for index, video_url in enumerate(candidates)
        ]
        return ParsedVideo(
            video_id=str(photo.get('id') or ''),
            title=photo.get('caption') or '',
            thumbnail=((photo.get('coverUrls') or photo.get('webpCoverUrls') or [{}])[0].get('url') or ''),
            duration=int((photo.get('duration') or 0) / 1000),
            author=photo.get('userName') or '',
            view_count=int(photo.get('viewCount') or 0) if str(photo.get('viewCount') or '').isdigit() else 0,
            like_count=int(photo.get('likeCount') or 0) if str(photo.get('likeCount') or '').isdigit() else 0,
            formats=formats,
        )
