<div align="center">

<img src="https://raw.githubusercontent.com/Pixmori/TubeSavely/dev/assets/images/ic_logo.png" width="96" alt="TubeSavely Logo"/>

# TubeSavely-Backend

**The official TubeSavely backend for multi-platform media extraction, download orchestration, and processing, built with Python, FastAPI, and yt-dlp.**

English | [简体中文](./README.zh-CN.md)

[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python)](https://python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi)](https://fastapi.tiangolo.com/)
[![yt-dlp](https://img.shields.io/badge/yt--dlp-2026.11.23-red?logo=youtube)](https://github.com/yt-dlp/yt-dlp)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-15+-4169E1?logo=postgresql)](https://www.postgresql.org/)
[![MySQL](https://img.shields.io/badge/MySQL-8.0+-4479A1?logo=mysql)](https://mysql.com/)
[![Redis](https://img.shields.io/badge/Redis-6.x%2B-DC382D?logo=redis)](https://redis.io/)
[![Docker](https://img.shields.io/badge/Docker-Enabled-2496ED?logo=docker)](https://docker.com/)
[![Stars](https://img.shields.io/github/stars/Pixmori/TubeSavely-Server?style=social)](https://github.com/Pixmori/TubeSavely-Server)

</div>

---

> ⚠️ **Responsible use**. Download only media you own, have permission to download, or that is in the public domain. Follow platform terms and local laws.

---

## 🌐 TubeSavely Ecosystem

| Project | Stack | Role | Repository | Links |
| :--- | :--- | :--- | :--- | :--- |
| **TubeSavely** | Flutter 3 + Dart | iOS / Android / Windows / macOS / Linux client with desktop conversion & compression | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely-02569B?logo=flutter)](https://github.com/Pixmori/TubeSavely) | [Releases](https://github.com/Pixmori/TubeSavely/releases) |
| **TubeSavely-Web** | Vue 3 + TypeScript + Vite | Responsive web client for parsing, format selection, and downloads | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely--Web-4FC08D?logo=vuedotjs)](https://github.com/Pixmori/TubeSavely-Vue) | [Official website](https://tubesavely.com) |
| **TubeSavely-Backend** (this repository) | Python 3 + FastAPI + yt-dlp | Multi-platform media extraction, download proxy, and user/API backend | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely--Backend-3776AB?logo=python)](https://github.com/Pixmori/TubeSavely-Server) | — |

---

## ✨ Features

- ⚡ **Layered Video Parsing**: Uses vendored `yt-dlp` (`2026.11.23`) with Deno JS runtime first, automatically falling back to unified custom platform parsers (`app/services/video/platforms/`), `parse-video-py` (25+ domestic/short-video platforms), and optional remote APIs.
- 🎬 **Dedicated Douyin / TikTok Pipeline**: Local extraction with `curl_cffi` TLS impersonation, `short_video_signing`, per-platform cookies/proxies, `yt-dlp` fallback, and multi-node DTK failover.
- 🛡️ **Authentication & Limits**: JWT auth, OAuth2 sign-in (Google, GitHub, WeChat, Facebook), and Redis + `fastapi-limiter` rate limiting for guests, authenticated users, and downloads.
- 🆓 **Free-Use Parsing & Streaming**: Parses and streams formats (including FFmpeg HLS/DASH remuxing and YouTube audio+video merging) without credit deductions.
- 🗂️ **Account-Linked History**: Authenticated users can manage their own parsing and download records.

---

## 🛠️ Parser Architecture & Contributing

### Parsing Fallback Chain

For general URLs, `dispatch` in `app/services/video/__init__.py` executes in order:

1. **Vendored `yt-dlp`** (`app/vendor/yt_dlp`, kept clean for easy upstream upgrades)
2. **Custom Platform Parsers** (`app/services/video/platforms/*.py`, e.g., `bilibili.py`, `tencent.py`, `xiaohongshu.py`)
3. **`parse-video-py`** (25+ short-video / domestic platforms)
4. **Optional Remote Fallbacks** (`PARSE_VIDEO_BASE_URL` sidecar → `EXTERNAL_PARSE_TOKEN` OpenAPI)

> Douyin and TikTok use a dedicated pipeline (`app/services/video/platforms/douyin_tiktok/`) with cookie management, `yt-dlp`, and DTK failover.

### Adding a New Platform Parser (PR Guide)

All custom parsers follow the unified contract in `app/services/video/platforms/base.py` and `registry.py`. To add a platform, create a single file `app/services/video/platforms/<name>.py`:

```python
from app.services.video.platforms.base import ParsedFormat, ParsedVideo, ParserError, PlatformParser
from app.services.video.platforms.registry import register


@register
class ExampleParser(PlatformParser):
    name = 'example'
    hosts = frozenset({'example.com', 'www.example.com'})
    referer = 'https://example.com/'

    async def parse(self, url: str) -> ParsedVideo:
        async with self.client() as client:
            resp = await client.get(url)
            resp.raise_for_status()
            ...
        return ParsedVideo(
            video_id='...',
            title='...',
            formats=[ParsedFormat(format_id='example-720p', url='https://...', height=720)],
        )
```

The framework automatically discovers the module and handles host matching, `VIDEO_PROXY` / headers, response shaping (HTTPS thumbnails, format sorting/deduplication, download headers), and uniform error translation (`ParserError`, network `503`, upstream `502`).

---

## 🚀 Quick Start (Local)

### Prerequisites

- Python 3.13+
- PostgreSQL 15+ or MySQL 8.0+
- Redis 6.0+
- `ffmpeg` and `ffprobe` on `PATH` (optional if relying on `imageio-ffmpeg`)
- Deno 2.9.5+ (installed via `requirements.txt` or on `PATH`)

### Run Locally

```bash
# 1. Clone the repository
git clone https://github.com/Pixmori/TubeSavely-Server.git TubeSavely-Backend
cd TubeSavely-Backend

# 2. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure environment variables
cp .env.example .env

# 5. Run database migrations
alembic upgrade head

# 6. Start the development server
python -m uvicorn app.main:app --host 127.0.0.1 --port 9527 --reload
```

Once running:
- Health check: `http://localhost:9527/api/v1/health`
- Swagger UI: `http://localhost:9527/docs` (disabled automatically when `PRODUCTION=true`)
- ReDoc: `http://localhost:9527/redoc`

---

## 🐳 Docker Deployment

`docker-compose.yml` runs the `api` container alongside `bgutil-provider` (`brainicism/bgutil-ytdlp-pot-provider:2.0.2`) for YouTube PO Token generation. PostgreSQL and Redis are expected to be provided externally (managed DB/Redis or your host network).

### 1. Prepare `.env.production`

```bash
cp .env.example .env.production
```

When `PRODUCTION=true` (set by default in `Dockerfile`), the app strictly requires:
- `SECRET_KEY` (at least 32 characters)
- `DATABASE_URL` (e.g. `postgresql+psycopg://...` or `mysql+pymysql://...`)
- `REDIS_URL` (e.g. `redis://...` or `rediss://...`)

### 2. Start Services

The `Dockerfile` entrypoint runs `alembic upgrade head` automatically before starting `uvicorn` on port `9527`.

```bash
# Build and start api + bgutil-provider
docker compose up -d --build

# Check status and logs
docker compose ps
docker compose logs -f api
```

### 3. Cookies & Proxies

- **Cookies**: Mount Netscape-format cookie files into `./cookies/` (`youtube.txt`, `douyin.txt`, `tiktok.txt`), which is mounted to `/app/cookies` in `docker-compose.yml`. Alternatively, set `YOUTUBE_COOKIES_BASE64`, `DOUYIN_COOKIES_BASE64`, or `TIKTOK_COOKIES_BASE64`.
  - For a local anonymous Douyin cookie file: install `playwright`, run `playwright install chromium`, and execute `python scripts/refresh_douyin_cookies.py`.
- **Proxies**: Set `VIDEO_PROXY` as the default egress proxy. `YOUTUBE_PROXY`, `DOUYIN_PROXY`, and `TIKTOK_PROXY` inherit `VIDEO_PROXY` when unset, or use a direct connection when set to empty string.
- **YouTube PO Token**: Configured automatically in `docker-compose.yml` via `YOUTUBE_POT_BASE_URL=http://bgutil-provider:4416`.

---

## ⚙️ Environment Variables

See [`.env.example`](./.env.example) for the complete template. Key groups:

| Category | Key Variables |
| :--- | :--- |
| **Core** | `PRODUCTION`, `SECRET_KEY`, `DATABASE_URL`, `REDIS_URL`, `BACKEND_CORS_ORIGINS`, `API_V1_STR` |
| **Proxies & Cookies** | `VIDEO_PROXY`, `YOUTUBE_PROXY`, `DOUYIN_PROXY`, `TIKTOK_PROXY`, `YOUTUBE_COOKIES_BASE64`, `DOUYIN_COOKIES_BASE64`, `TIKTOK_COOKIES_BASE64` |
| **YouTube PO Token & Limits** | `YOUTUBE_POT_BASE_URL`, `YOUTUBE_POT_TIMEOUT`, `YOUTUBE_POT_PLAYER_CLIENTS`, `YOUTUBE_POT_FETCH_POLICY`, `YOUTUBE_DOWNLOAD_MAX_CONCURRENCY`, `YOUTUBE_MAX_DURATION_SECONDS`, `YOUTUBE_MAX_FILE_MB` |
| **Fallback APIs** | `DTK_API_BASE_URL`, `DTK_API_KEY`, `PARSE_VIDEO_BASE_URL`, `EXTERNAL_PARSE_TOKEN` |
| **OAuth2 & Payments** | `GOOGLE_CLIENT_ID/SECRET`, `ALIPAY_*`, `STRIPE_*`, `PAYPAL_*`, `CREEM_*`, `AIRWALLEX_*` |
| **Object Storage** | `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_BUCKET_NAME`, `MINIO_SECURE` |

---

## 📦 Third-Party Libraries & Credits

### Core Dependencies (`requirements.txt`)

| Category | Packages |
| :--- | :--- |
| **Web & Validation** | `fastapi==0.165.1`, `uvicorn==0.55.0`, `pydantic==2.14.4`, `pydantic-settings==2.8.0`, `python-multipart==0.0.20`, `email-validator==2.2.0`, `python-dotenv==1.0.1` |
| **Database & Cache** | `SQLAlchemy==2.1.9`, `alembic==1.14.1`, `psycopg[binary]==3.2.6`, `PyMySQL==1.1.1`, `redis==8.2.0`, `fastapi-limiter==0.1.6` |
| **Security & Auth** | `python-jose[cryptography]==3.4.0`, `passlib==1.7.4`, `bcrypt==4.2.1`, `cryptography==44.0.1`, `pyOpenSSL==25.0.0` |
| **Media Extraction & Transport** | `yt-dlp` (`2026.11.23`, vendored in `app/vendor/yt_dlp`), `yt-dlp-ejs==0.8.0`, `deno==2.9.5`, `parse-video-py` (`0.0.3`), `curl_cffi==0.17.0`, `httpx==0.28.1`, `requests==2.32.3`, `imageio-ffmpeg==0.6.0`, `parsel==1.10.0`, `lxml==5.3.1`, `fake-useragent==1.5.1`, `mutagen==1.47.0`, `pycryptodomex==3.21.0`, `Brotli==1.1.0`, `websockets==15.0`, `Pillow==11.1.0`, `PyYAML==6.0.2` |
| **Payments & Storage** | `stripe==7.11.0`, `paypalrestsdk==1.13.2`, `python-alipay-sdk==3.3.0`, `wechatpayv3==1.3.8`, `minio==7.1.11`, `qrcode[pil]==8.0` |

### Open-Source Projects & Sidecars

- **[yt-dlp](https://github.com/yt-dlp/yt-dlp)** — Core multi-site extraction engine (`app/vendor/yt_dlp`, version `2026.11.23`).
- **[wujunwei928/parse-video-py](https://github.com/wujunwei928/parse-video-py)** (MIT) — Python fallback parser library supporting 25+ domestic and short-video platforms.
- **[Brainicism/bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider)** — Docker sidecar (`brainicism/bgutil-ytdlp-pot-provider:2.0.2`) for YouTube PO Token generation.
- **[Evil0ctal/Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API)** (Apache-2.0) — Signing module in `app/vendor/short_video_signing/` (Apache-2.0 LICENSE and NOTICE included).
- **[JoeanAmier/TikTokDownloader](https://github.com/JoeanAmier/TikTokDownloader)** — Design reference for Douyin/TikTok extraction.
- **[Tyrrrz/YoutubeDownloader](https://github.com/Tyrrrz/YoutubeDownloader)** & **[Tyrrrz/YoutubeExplode](https://github.com/Tyrrrz/YoutubeExplode)** — Design references for YouTube stream merging and segmented downloads.

---

## 📁 Project Structure

```text
TubeSavely-Backend/
├── app/
│   ├── api/v1/                     # API routes and controllers
│   ├── core/                       # Settings, middleware, auth, and rate limiting
│   ├── db/                         # Database connections and sessions
│   ├── models/                     # SQLAlchemy models
│   ├── schemas/                    # Pydantic validation and serialization
│   ├── services/
│   │   ├── video/
│   │   │   ├── __init__.py         # Dispatch, yt-dlp, parse-video-py & remote fallbacks
│   │   │   ├── download.py         # SSRF-safe proxy, HLS/DASH remuxing, streaming
│   │   │   ├── runtime.py          # Deno, YouTube cookies, proxy pool rotation
│   │   │   ├── urls.py             # URL normalization & platform detection
│   │   │   └── platforms/          # Unified custom parser framework & platform plugins
│   │   │       ├── base.py         # PlatformParser contract & ParsedVideo/ParsedFormat
│   │   │       ├── registry.py     # Auto-discovery, response shaping, error translation
│   │   │       ├── bilibili.py     # Bilibili guest buvid parser
│   │   │       ├── tencent.py      # Tencent Video getinfo parser
│   │   │       ├── xiaohongshu.py  # Xiaohongshu SSR state parser
│   │   │       ├── douyin_tiktok/  # Dedicated Douyin & TikTok extractor + DTK
│   │   │       └── youtube/        # YouTube download merging & PO token integration
│   │   └── ...                     # Auth, credits, payments, tasks
│   └── vendor/
│       ├── yt_dlp/                 # Clean vendored yt-dlp (2026.11.23)
│       └── short_video_signing/    # Douyin/TikTok signing (Apache-2.0)
├── alembic/                        # Database migrations
├── cookies/                        # Cookie mount point (git-ignored)
├── scripts/                        # Helper scripts (e.g. refresh_douyin_cookies.py)
├── tests/                          # Unit and API tests
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```

---

## 🧪 Testing

The test suite uses Python's built-in `unittest`:

```bash
# Run all tests
PYTHONPATH=tests:. python -m unittest tests/test_*.py

# Run vendored yt-dlp regression checks
python -m unittest tests.test_yt_dlp_vendor -v

# Run custom parser framework & platform tests
PYTHONPATH=tests:. python -m unittest tests.test_platform_parsers -v
```

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).
