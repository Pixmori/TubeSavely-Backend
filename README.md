<div align="center">

<img src="https://raw.githubusercontent.com/Pixmori/TubeSavely/dev/assets/images/ic_logo.png" width="96" alt="TubeSavely Logo"/>

# TubeSavely-Server

**The official TubeSavely backend for media parsing, task scheduling, payments, and credits, built with Python, FastAPI, and yt-dlp.**

English | [简体中文](./README.zh-CN.md)

[![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?logo=python)](https://python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi)](https://fastapi.tiangolo.com/)
[![yt-dlp](https://img.shields.io/badge/yt--dlp-2026.08.19-red?logo=youtube)](https://github.com/yt-dlp/yt-dlp)
[![MySQL](https://img.shields.io/badge/MySQL-8.0+-4479A1?logo=mysql)](https://mysql.com/)
[![Redis](https://img.shields.io/badge/Redis-6.x%2B-DC382D?logo=redis)](https://redis.io/)
[![Docker](https://img.shields.io/badge/Docker-Enabled-2496ED?logo=docker)](https://docker.com/)
[![API Docs](https://img.shields.io/badge/Docs-Swagger-black?logo=swagger)](https://tube-savely-server.vercel.app/docs)
[![Stars](https://img.shields.io/github/stars/Pixmori/TubeSavely-Server?style=social)](https://github.com/Pixmori/TubeSavely-Server)

</div>

---

> ⚠️ **Responsible use**. Download only media you own, have permission to download, or that is in the public domain. Follow platform terms and local laws.

---

## 🌐 TubeSavely Ecosystem

TubeSavely consists of three projects for parsing and downloading media across platforms.

| Project | Stack | Role | Repository | Demo or downloads |
| :--- | :--- | :--- | :--- | :--- |
| **TubeSavely** | Flutter 3 + Dart | iOS / Android / Windows / macOS / Linux native client with desktop conversion and compression | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely-02569B?logo=flutter)](https://github.com/Pixmori/TubeSavely) | [Releases](https://github.com/Pixmori/TubeSavely/releases) |
| **TubeSavely-Vue** | Vue 3 + TypeScript + Vite | Responsive web client for parsing, format selection, and downloads | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely--Vue-4FC08D?logo=vuedotjs)](https://github.com/Pixmori/TubeSavely-Vue) | [Live web app](https://tube-savely-vue.vercel.app) |
| **TubeSavely-Server** (this repository) | Python 3 + FastAPI + yt-dlp | Media extraction, task queue, payments, credits, and download API | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely--Server-3776AB?logo=python)](https://github.com/Pixmori/TubeSavely-Server) | [Swagger API docs](https://tube-savely-server.vercel.app/docs) |

---

## ✨ Features

- ⚡ **Video parsing**. Uses vendored yt-dlp and the Deno JavaScript runtime to support over 1,800 sites, including YouTube, Bilibili, and TikTok.
- 🛡️ **Authentication**. Supports OAuth2 sign-in with Google, GitHub, WeChat, and Facebook, plus JWT authentication.
- 💳 **Payments**. Integrates Alipay, WeChat Pay, PayPal, Stripe, and Airwallex.
- 💎 **Credit ledger**. Tracks atomic deductions, top-ups, and billing history.
- 🔄 **Background tasks**. Supports media downloads, FFmpeg transcoding, compression, and delivery.
- 🚦 **Rate limiting**. Uses Redis and fastapi-limiter with separate limits for anonymous requests, authenticated requests, and downloads.

---

## 🛠️ Technology Stack

- **Language** — Python 3.13
- **Web framework** — FastAPI 0.115.8, Starlette, and Pydantic v2
- **Data layer** — SQLAlchemy 2.0.38, Alembic migrations, and PyMySQL
- **Database and cache** — MySQL 8.0+ and Redis (aioredis)
- **Media extraction** — vendored yt-dlp 2026.08.19
- **JavaScript challenges and runtime** — Deno 2.9.5 and yt-dlp-ejs 0.8.0
- **Media processing** — FFmpeg and ffprobe
- **Security and authentication** — python-jose (JWT) and Passlib (Argon2 and bcrypt)
- **Payment SDKs** — PayPal, Stripe, Alipay, WeChat Pay, and Airwallex
- **Containers and deployment** — Docker and Docker Compose

---

## 📦 Maintaining Vendored yt-dlp and Extensions

The service uses yt-dlp **2026.08.19** from `app/vendor/yt_dlp`.

> Running `pip install -U yt-dlp` leaves the vendored extractor at its current version.

- **EJS and Deno**. YouTube extraction uses `yt-dlp-ejs==0.8.0` and Deno `2.9.5`, installed through `requirements.txt`. Local runs can use Deno on `PATH`. On Vercel, `scripts/prepare_runtime.py` copies Deno into `app/runtime_bin/` for the function bundle. The generated binary stays out of Git.
- **Custom extractors**. When updating the vendored source, preserve `extractor/extend/` and project-specific extensions. Convert upstream imports to relative imports as needed.
- **Cookies and proxies**
  - If YouTube asks you to sign in, mount a Netscape-format cookie file at `cookies/youtube.txt` locally or in Docker. On Vercel, set the encrypted production variable `YOUTUBE_COOKIES_BASE64` and redeploy. See the [yt-dlp cookie export guide](https://github.com/yt-dlp/yt-dlp/wiki/Extractors#exporting-youtube-cookies).
  - The service decodes `YOUTUBE_COOKIES_BASE64` into a temporary file with permissions set to 600, then deletes it after extraction, including on error. Cookie contents stay out of logs. TubeSavely login tokens do not carry YouTube sessions.
  - Set `VIDEO_PROXY` to configure the extraction proxy. If a YouTube proxy connection times out, the service tries a direct connection. Authentication, private video, and network failures have distinct errors.

On macOS, encode the cookie file and copy it to the clipboard for the Vercel environment variable.

```bash
base64 < youtube.txt | tr -d '\n' | pbcopy
```

#### Douyin and TikTok Extraction

- Accepts pasted share text, Douyin `video/POST_ID` and `jingxuan?modal_id=POST_ID` URLs, TikTok `@username/video/POST_ID` URLs, and short links from either platform. Short links follow up to five redirects and validate the platform domain at each step.
- The extractor reads embedded post data first, then tries a signed details endpoint, with yt-dlp as a fallback. Dedicated extraction has a 40-second limit and shares cookies, the Chrome 131 request profile, and the proxy across the request.
- Results include resolution, duration, a stable post ID, multiple bitrates, and alternate playback URLs. Unknown resolutions stay unset. TikTok prioritizes official playback URLs for equivalent quality. CDN URLs can expire or have regional and request-origin restrictions.
- Mount Netscape-format files at `cookies/douyin.txt` and `cookies/tiktok.txt` for local or Docker runs. On Vercel, set the encrypted `DOUYIN_COOKIES_BASE64` and `TIKTOK_COOKIES_BASE64` variables using the same encoding as YouTube, then redeploy. Keep cookie files out of Git.
- Both platforms inherit `VIDEO_PROXY` by default. Set `DOUYIN_PROXY` or `TIKTOK_PROXY` to override it. An empty value selects a direct connection. Each extraction session keeps the same network route.
- For a local anonymous Douyin session, install `playwright`, run `playwright install chromium`, then run `python scripts/refresh_douyin_cookies.py`. The script opens a fresh browser session and saves cookies to the Git-ignored `cookies/douyin.txt` with permissions set to 600. For Vercel, encode the file, update `DOUYIN_COOKIES_BASE64`, and redeploy. If the platform requires manual verification, visit it normally and export cookies manually. Playwright is a local-only dependency.
- Verification challenges, rejected signatures, network errors, and inaccessible posts have distinct messages. If an older cookie file lacks required session data, export it again. Photo albums return application code `422` without a credit charge. Full album downloads are pending.
- The signing module comes from [Evil0ctal/Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API/tree/d8f874cd5b647b0ca087a57b15a458c3864439fa/src/dtk/signing/native) at `d8f874c`. Its Apache-2.0 license and NOTICE are in `app/vendor/short_video_signing/`. The extraction design references [JoeanAmier/TikTokDownloader](https://github.com/JoeanAmier/TikTokDownloader/tree/473c90ff70c663cfb69310fff2b8d5192f200661/src/extract) without incorporating GPL source.

#### Runtime and Extractor Checks
```bash
# Check the vendored version and runtime dependencies
python -c "from app.vendor.yt_dlp.version import __version__; print(__version__)"
deno --version
ffmpeg -version

# Run yt-dlp regression tests
python -m unittest tests.test_yt_dlp_vendor -v
```

---

## 🚀 Quick Start

### 🛠️ Prerequisites
- Python 3.11+ (3.13 recommended)
- MySQL 8.0+
- Redis 6.0+
- FFmpeg and ffprobe on `PATH`
- Deno 2.9.5+

### 💻 Run Locally

```bash
# 1. Clone the repository
git clone https://github.com/Pixmori/TubeSavely-Server.git
cd TubeSavely-Server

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

Once the server is running, you can access
- Health check at `http://localhost:9527/api/v1/health`
- Swagger UI at `http://localhost:9527/docs`
- ReDoc at `http://localhost:9527/redoc`

---

## ⚙️ Environment Variables

Create `.env` in the project root, or `.env.production` for production.

```ini
# Core service settings
DATABASE_URL=mysql+pymysql://user:password@localhost/tubesavely?charset=utf8mb4
REDIS_URL=redis://localhost:6379/0
SECRET_KEY=your-secret-key-at-least-32-chars
API_V1_STR=/api/v1
ACCESS_TOKEN_EXPIRE_MINUTES=43200

# OAuth2 sign-in
GOOGLE_CLIENT_ID=your-google-client-id
GOOGLE_CLIENT_SECRET=your-google-client-secret
GITHUB_CLIENT_ID=your-github-client-id
GITHUB_CLIENT_SECRET=your-github-client-secret
WECHAT_APP_ID=your-wechat-app-id
WECHAT_APP_SECRET=your-wechat-app-secret

# Payment providers
ALIPAY_APP_ID=your-alipay-app-id
ALIPAY_PRIVATE_KEY=your-alipay-private-key
ALIPAY_PUBLIC_KEY=your-alipay-public-key
WECHAT_PAY_APP_ID=your-wechat-pay-app-id
WECHAT_PAY_MCH_ID=your-wechat-pay-mch-id
WECHAT_PAY_KEY=your-wechat-pay-key
PAYPAL_CLIENT_ID=your-paypal-client-id
PAYPAL_CLIENT_SECRET=your-paypal-client-secret
STRIPE_PUBLIC_KEY=your-stripe-public-key
STRIPE_SECRET_KEY=your-stripe-secret-key
AIRWALLEX_CLIENT_ID=your-airwallex-client-id
AIRWALLEX_API_KEY=your-airwallex-api-key

# Object storage (optional)
MINIO_ENDPOINT=localhost:9000
MINIO_ACCESS_KEY=minioadmin
MINIO_SECRET_KEY=minioadmin
MINIO_BUCKET_NAME=tubesavely
```

---

## 🐳 Docker Deployment

```bash
# 1. Build and start the container
docker compose up -d --build api

# 2. Run database migrations inside the container
docker compose exec api alembic upgrade head

# 3. Check status and logs
docker compose ps
docker compose logs -f api
```

---

## 📡 Core API Endpoints

| Module | Method | Endpoint | Description |
| :--- | :--- | :--- | :--- |
| **Authentication** | `POST` | `/api/v1/auth/register` | Register an account |
| | `POST` | `/api/v1/auth/login` | Sign in with a password and receive a JWT |
| | `POST` | `/api/v1/auth/oauth/{provider}` | Sign in with Google, GitHub, or WeChat |
| **Users** | `GET` | `/api/v1/users/profile` | Get the current user profile |
| | `PUT` | `/api/v1/users/profile` | Update the current user profile |
| **Media** | `GET` | `/api/v1/videos/parse` | Parse a URL for formats and resolutions |
| | `POST` | `/api/v1/videos` | Create a media download task |
| | `GET` | `/api/v1/videos/history` | List download history |
| **Payments** | `POST` | `/api/v1/payments/create` | Create a credit purchase order |
| | `POST` | `/api/v1/payments/webhook/{provider}` | Receive asynchronous payment notifications |
| | `GET` | `/api/v1/payments/orders` | List top-up transactions |
| **Credits** | `GET` | `/api/v1/credits` | Get the current credit balance |
| | `GET` | `/api/v1/credits/history` | List deductions and top-ups |
| **Tasks** | `POST` | `/api/v1/tasks/convert` | Submit a media conversion task |
| | `GET` | `/api/v1/tasks/{task_id}` | Get background task progress |

---

## 📁 Project Structure

```text
backend/
├── app/
│   ├── api/v1/              # API routes and controllers
│   ├── core/                # Settings, middleware, authentication, and rate limiting
│   ├── db/                  # Database connections and sessions
│   ├── models/              # SQLAlchemy models
│   ├── schemas/             # Pydantic validation and serialization
│   ├── services/            # Media, billing, credits, and transcoding logic
│   └── vendor/              # Vendored yt-dlp and custom extractors
├── alembic/                 # Database migrations
├── cookies/                 # Mount point for platform cookies
├── downloads/               # Temporary media files
├── logs/                    # Runtime, access, and error logs
└── tests/                   # Unit and end-to-end API tests
```

---

## 🧪 Testing

```bash
# Run all unit tests
pytest

# Generate a coverage report
pytest --cov=app tests/

# Run only the yt-dlp regression tests
python -m unittest tests.test_yt_dlp_vendor -v
```

---

## 📄 License

This project is licensed under the [MIT License](LICENSE).

### Downloads and Credits

A successful parse costs 3 credits. With insufficient credits, the request leaves the balance and parse history untouched. Send a bearer token and `{"url":"original post URL","format_id":"parsed format ID"}` to `POST /api/v1/videos/download` to stream a format you previously parsed. The download uses the existing charge, and the server uses the stored parse record to resolve the media URL. Error pages are returned as errors.

TikTok posts without captions use the creator's display name as the title and leave the description empty. Post ID, duration in seconds, resolution, and file size are separate fields. Only administrators can manage packages, manually adjust credits, or list users. Profile updates cannot change credits or grant administrator privileges.

### YouTube Download Sessions

Higher-quality YouTube formats often have separate video and audio streams. The download endpoint reuses the parse session's headers, cookies, and network route, downloads segments through yt-dlp, and merges them with FFmpeg. It can refresh a rejected URL. Downloading carries no additional credit charge, and `include_audio=false` keeps the video silent. Request headers and routing information stay in server-side parse records.

If `YOUTUBE_PROXY` is unset, it inherits `VIDEO_PROXY`. Set it to an empty value for a direct connection or configure it independently of Douyin and TikTok. FFmpeg is provided by `imageio-ffmpeg==0.6.0`. Login challenges may still require a valid platform session or network route, and successful parsing does not guarantee CDN access. The design references [YoutubeDownloader's stream merging](https://github.com/Tyrrrz/YoutubeDownloader/blob/prime/YoutubeDownloader.Core/Downloading/VideoDownloader.cs) and [YoutubeExplode's segmented downloads](https://github.com/Tyrrrz/YoutubeExplode/blob/5d7f8343e73ee8361474a9113e983dce2e8af2f3/YoutubeExplode/Videos/Streams/MediaStream.cs) without copying source.
