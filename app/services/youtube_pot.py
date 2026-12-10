"""Built-in BgUtils HTTP PO Token Provider for vendored yt-dlp."""

from __future__ import annotations

import functools
import json
import logging
import time

from app.core.config import settings
from app.vendor.yt_dlp.extractor.youtube.pot._registry import (
    _pot_providers,
    _ptp_preferences,
)
from app.vendor.yt_dlp.extractor.youtube.pot.provider import (
    ExternalRequestFeature,
    PoTokenContext,
    PoTokenProvider,
    PoTokenProviderError,
    PoTokenProviderRejectedRequest,
    PoTokenRequest,
    PoTokenResponse,
    register_preference,
    register_provider,
)
from app.vendor.yt_dlp.extractor.youtube.pot.utils import (
    WEBPO_CLIENTS,
    get_webpo_content_binding,
)
from app.vendor.yt_dlp.networking.common import Request
from app.vendor.yt_dlp.networking.exceptions import HTTPError, TransportError
from app.vendor.yt_dlp.utils import js_to_json
from app.vendor.yt_dlp.utils.traversal import traverse_obj

__version__ = '2.0.2'
DEFAULT_GUEST_POT_CLIENTS = ('mweb', 'visionos')

logger = logging.getLogger(__name__)


def youtube_pot_base_url() -> str:
    return (settings.YOUTUBE_POT_BASE_URL or '').strip().rstrip('/')


def youtube_pot_timeout() -> float:
    try:
        value = float(settings.YOUTUBE_POT_TIMEOUT)
    except (TypeError, ValueError):
        value = 15.0
    return max(1.0, value)


def youtube_pot_player_clients(*, has_cookies: bool) -> list[str]:
    configured = [
        item.strip()
        for item in (settings.YOUTUBE_POT_PLAYER_CLIENTS or '').split(',')
        if item.strip()
    ]
    if configured:
        return configured
    if has_cookies:
        return []
    return list(DEFAULT_GUEST_POT_CLIENTS)


def youtube_pot_fetch_policy() -> str:
    policy = (settings.YOUTUBE_POT_FETCH_POLICY or 'always').strip().lower()
    if policy in ('auto', 'always', 'never'):
        return policy
    return 'always'


class BgUtilHTTPPTP(PoTokenProvider):
    """PO Token Provider communicating with a bgutil-ytdlp-pot-provider HTTP server."""

    PROVIDER_NAME = 'bgutil:http'
    PROVIDER_VERSION = __version__
    BUG_REPORT_LOCATION = 'https://github.com/Brainicism/bgutil-ytdlp-pot-provider/issues'
    _SUPPORTED_EXTERNAL_REQUEST_FEATURES = (
        ExternalRequestFeature.PROXY_SCHEME_HTTP,
        ExternalRequestFeature.PROXY_SCHEME_HTTPS,
        ExternalRequestFeature.PROXY_SCHEME_SOCKS4,
        ExternalRequestFeature.PROXY_SCHEME_SOCKS4A,
        ExternalRequestFeature.PROXY_SCHEME_SOCKS5,
        ExternalRequestFeature.PROXY_SCHEME_SOCKS5H,
        ExternalRequestFeature.SOURCE_ADDRESS,
        ExternalRequestFeature.DISABLE_TLS_VERIFICATION,
    )
    _SUPPORTED_CLIENTS = WEBPO_CLIENTS
    _SUPPORTED_CONTEXTS = (
        PoTokenContext.GVS,
        PoTokenContext.PLAYER,
        PoTokenContext.SUBS,
    )
    _PING_CACHE_SECONDS = 60

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._last_server_check = 0.0
        self._server_available = True

    @functools.cached_property
    def _base_url(self) -> str:
        arg_url = self._configuration_arg('base_url', default=[None])[0]
        if arg_url:
            return str(arg_url).strip().rstrip('/')
        return youtube_pot_base_url()

    def _warn_and_raise(self, msg: str, *, once: bool = True, raise_from=None):
        self.logger.warning(msg, once=once)
        logger.warning('bgutil POT provider rejected request: %s', msg)
        raise PoTokenProviderRejectedRequest(msg) from raise_from

    def _check_version(self, got_version: str):
        def _major(version: str) -> str:
            return version.split('.', 1)[0]

        if got_version != self.PROVIDER_VERSION:
            self.logger.warning(
                f'The provider adapter and the HTTP server are on different versions '
                f'(adapter: {self.PROVIDER_VERSION}, server: {got_version or "unknown"}).',
                once=True,
            )

        if not got_version or _major(got_version) != _major(self.PROVIDER_VERSION):
            self._warn_and_raise(
                f'Provider adapter ({self.PROVIDER_VERSION}) and HTTP server '
                f'({got_version or "unknown"}) major versions are mismatched.'
            )

    def _get_attestation(self, webpage: str | None):
        if not webpage:
            return None
        raw_cd = (
            traverse_obj(
                self.ie._search_regex(
                    r'''(?sx)window\s*\.\s*ytAtN\s*\(\s*
                        (?P<js>\{.+?}\s*)
                    \s*\)\s*;''',
                    webpage,
                    'ytAtP challenge',
                    default=None,
                ),
                ({js_to_json}, {json.loads}, 'R'),
            )
            or traverse_obj(
                self.ie._search_regex(
                    r'''(?sx)window\.ytAtR\s*=\s*(?P<raw_cd>(?P<q>['"])
                        (?:
                            \\.|
                            (?!(?P=q)).
                        )*
                    (?P=q))\s*;''',
                    webpage,
                    'ytAtR challenge',
                    default=None,
                ),
                ({js_to_json}, {json.loads}),
            )
        )

        if att_txt := traverse_obj(raw_cd, ({json.loads}, 'bgChallenge')):
            return att_txt
        self.logger.warning('Failed to extract initial attestation from the webpage')
        return None

    def _check_server_availability(self) -> bool:
        if not self._base_url:
            return False

        now = time.time()
        if self._last_server_check + self._PING_CACHE_SECONDS > now:
            return self._server_available

        self._server_available = False
        ping_timeout = min(youtube_pot_timeout(), 5.0)
        try:
            self.logger.trace(f'Checking server availability at {self._base_url}/ping')
            response = json.load(
                self._request_webpage(
                    Request(
                        f'{self._base_url}/ping',
                        extensions={'timeout': ping_timeout},
                        proxies={'all': None},
                    ),
                    note=False,
                )
            )
        except TransportError as error:
            self._warn_and_raise(
                f'Error reaching GET {self._base_url}/ping (caused by {error.__class__.__name__}). '
                f'Please make sure that the bgutil HTTP server is reachable at {self._base_url}.',
                raise_from=error,
            )
        except HTTPError as error:
            self.logger.warning(f'HTTP Error reaching GET /ping (caused by {error!r})', once=True)
            return False
        except json.JSONDecodeError as error:
            self._warn_and_raise(
                f'Error parsing ping response JSON (caused by {error!r})',
                raise_from=error,
            )
        except Exception as error:
            self._warn_and_raise(
                f'Unknown error reaching GET /ping (caused by {error!r})',
                raise_from=error,
            )
        else:
            self._check_version(str(response.get('version') or ''))
            self._server_available = True
            return True
        finally:
            self._last_server_check = time.time()

    def is_available(self) -> bool:
        if not self._base_url:
            return False
        return self._server_available or self._last_server_check + self._PING_CACHE_SECONDS < int(time.time())

    def _real_request_pot(self, request: PoTokenRequest) -> PoTokenResponse:
        if not self._check_server_availability():
            raise PoTokenProviderRejectedRequest(f'{self.PROVIDER_NAME} server is not available')

        self.logger.trace('Generating POT via HTTP server')
        challenge = self._get_attestation(request.video_webpage)
        if not challenge and request.internal_client_name == 'web_music':
            self._warn_and_raise(
                'BotGuard challenges could not be obtained from the webpage, '
                'a PO Token cannot be generated for the web_music client.'
            )

        payload = {
            'bypass_cache': request.bypass_cache,
            'challenge': challenge,
            'content_binding': get_webpo_content_binding(request)[0],
            'disable_tls_verification': not request.request_verify_tls,
            'proxy': request.request_proxy,
            'innertube_context': request.innertube_context,
            'source_address': request.request_source_address,
        }

        try:
            response = self._request_webpage(
                request=Request(
                    f'{self._base_url}/get_pot',
                    data=json.dumps(payload).encode('utf-8'),
                    headers={'Content-Type': 'application/json'},
                    extensions={'timeout': youtube_pot_timeout()},
                    proxies={'all': None},
                ),
                note=(
                    f'Generating a {request.context.value} PO Token for '
                    f'{request.internal_client_name} client via bgutil HTTP server'
                ),
            )
        except Exception as error:
            logger.warning(
                'bgutil POST /get_pot failed for client=%s context=%s (%s)',
                request.internal_client_name,
                request.context.value,
                error.__class__.__name__,
            )
            raise PoTokenProviderError(f'Error reaching POST /get_pot (caused by {error!r})') from error

        raw_body = response.read()
        try:
            response_json = json.loads(raw_body.decode('utf-8'))
        except Exception as error:
            raise PoTokenProviderError(
                f'Error parsing response JSON (caused by {error!r})'
            ) from error

        if error_msg := response_json.get('error'):
            logger.warning(
                'bgutil returned error for client=%s context=%s: %s',
                request.internal_client_name,
                request.context.value,
                error_msg,
            )
            raise PoTokenProviderError(error_msg)

        po_token = response_json.get('poToken')
        if not po_token:
            raise PoTokenProviderError('Server did not respond with a poToken')

        logger.info(
            'Generated YouTube PO token via bgutil HTTP server (client=%s, context=%s)',
            request.internal_client_name,
            request.context.value,
        )
        self.logger.trace(f'Generated POT: {po_token}')
        return PoTokenResponse(po_token=po_token)


def _bgutil_http_preference(provider, request) -> int:
    return 130


def ensure_bgutil_pot_provider_registered() -> None:
    """Idempotently register the built-in bgutil HTTP PO Token provider."""
    if BgUtilHTTPPTP.PROVIDER_KEY not in _pot_providers.value:
        register_provider(BgUtilHTTPPTP)
        register_preference(BgUtilHTTPPTP)(_bgutil_http_preference)


def apply_youtube_pot_options(ydl_opts: dict, *, has_cookies: bool) -> bool:
    """Configure YouTube extractor_args for bgutil PO Token or guest visionos mode."""
    ensure_bgutil_pot_provider_registered()
    base_url = youtube_pot_base_url()

    if not base_url:
        if not has_cookies:
            ydl_opts.setdefault('extractor_args', {}).setdefault('youtube', {})['player_client'] = ['visionos']
        return False

    extractor_args = ydl_opts.setdefault('extractor_args', {})
    extractor_args['youtubepot-bgutilhttp'] = {'base_url': [base_url]}
    youtube_args = extractor_args.setdefault('youtube', {})
    youtube_args['fetch_pot'] = [youtube_pot_fetch_policy()]
    clients = youtube_pot_player_clients(has_cookies=has_cookies)
    if clients:
        youtube_args['player_client'] = clients
    return True


ensure_bgutil_pot_provider_registered()
