<div align="center">

<img src="https://raw.githubusercontent.com/Pixmori/TubeSavely/dev/assets/images/ic_logo.png" width="96" alt="TubeSavely Logo"/>

# TubeSavely-Backend

**TubeSavely 官方后端服务 — 基于 Python 3 + FastAPI + yt-dlp 构建的多平台音视频解析、下载调度与媒体处理引擎**

[English](./README.md) | 简体中文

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

> ⚠️ **合规提示**：请仅下载您拥有版权、获得正规授权或属于公有领域的音视频内容，并严格遵守各主流平台的服务条款与当地法律法规。

---

## 🌐 TubeSavely 系列项目生态

| 项目 / 客户端 | 技术栈 | 职责与定位 | 仓库地址 | 链接 |
| :--- | :--- | :--- | :--- | :--- |
| **TubeSavely** | Flutter 3 + Dart | iOS / Android / Windows / macOS / Linux 客户端，提供原生交互与桌面端转码压缩 | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely-02569B?logo=flutter)](https://github.com/Pixmori/TubeSavely) | [Releases 下载](https://github.com/Pixmori/TubeSavely/releases) |
| **TubeSavely-Web** | Vue 3 + TypeScript + Vite | 现代化响应式 Web 端，支持在线解析、格式筛选与下载 | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely--Web-4FC08D?logo=vuedotjs)](https://github.com/Pixmori/TubeSavely-Vue) | [官方网站](https://tubesavely.com) |
| **TubeSavely-Backend**（当前仓库） | Python 3 + FastAPI + yt-dlp | 多平台音视频解析、下载代理与用户/API 后端 | [![GitHub](https://img.shields.io/badge/GitHub-TubeSavely--Backend-3776AB?logo=python)](https://github.com/Pixmori/TubeSavely-Server) | — |

---

## ✨ 功能特性

- ⚡ **分层视频解析**：优先使用内置 `yt-dlp`（`2026.11.23` + Deno JS 运行时），失败时自动降级到统一标准的自定义平台解析器（`app/services/video/platforms/`）、`parse-video-py`（覆盖 25+ 国内/短视频平台）以及可选外部兜底接口。
- 🎬 **抖音 / TikTok 专属链路**：基于 `curl_cffi` 浏览器 TLS 指纹与 `short_video_signing` 本地签名提取，支持独立 Cookie / 代理、`yt-dlp` 回退及多节点 DTK 故障转移。
- 🛡️ **账号认证与限流**：支持 JWT 鉴权、OAuth2（Google / GitHub / 微信 / Facebook）登录，以及基于 Redis + `fastapi-limiter` 的游客/登录/下载分级限流。
- 🆓 **免费解析与流式下载**：支持直链流式代理、FFmpeg HLS/DASH 混流及 YouTube 音视频合并，解析与下载不扣减积分。
- 🗂️ **历史记录**：登录用户可查看和管理自己的解析与下载记录。

---

## 🛠️ 解析架构与扩展规范

### 解析降级链路

对于通用视频链接，`app/services/video/__init__.py` 中的 `dispatch` 按以下顺序执行：

1. **内置 `yt-dlp`**（`app/vendor/yt_dlp`，保持纯净，方便随时跟随上游升级）
2. **自定义平台解析器**（`app/services/video/platforms/*.py`，目前包含 `bilibili.py`、`tencent.py`、`xiaohongshu.py`）
3. **`parse-video-py`**（集成的 Python 开源库，兜底 25+ 国内及短视频平台）
4. **可选远程兜底**（`PARSE_VIDEO_BASE_URL` 侧车服务 → `EXTERNAL_PARSE_TOKEN` 第三方接口）

> 抖音和 TikTok 走独立的 `app/services/video/platforms/douyin_tiktok/` 链路（本地签名提取 → `yt-dlp` → DTK 多节点兜底）。

### 新增平台解析器（PR 贡献指南）

所有自定义解析器遵循 `app/services/video/platforms/base.py` 与 `registry.py` 的统一标准。新增一个平台只需在 `app/services/video/platforms/` 下新建一个单文件 `<name>.py`：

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

框架会自动发现模块，并统一处理域名匹配、`VIDEO_PROXY` 代理与请求头、响应体包装（封面转 HTTPS、格式排序去重、下载请求头透传）以及异常翻译（`ParserError`、网络错误 `503`、上游变更 `502`）。

---

## 🚀 快速开始（本地开发）

### 环境要求

- Python 3.13+
- PostgreSQL 15+ 或 MySQL 8.0+
- Redis 6.0+
- `ffmpeg` 与 `ffprobe`（或在容器/依赖中使用 `imageio-ffmpeg`）
- Deno 2.9.5+（通过 `requirements.txt` 安装或配置在 `PATH` 中）

### 本地运行

```bash
# 1. 克隆仓库
git clone https://github.com/Pixmori/TubeSavely-Server.git TubeSavely-Backend
cd TubeSavely-Backend

# 2. 创建并激活虚拟环境
python3 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# 3. 安装依赖
pip install -r requirements.txt

# 4. 配置环境变量
cp .env.example .env

# 5. 执行数据库迁移
alembic upgrade head

# 6. 启动开发服务器
python -m uvicorn app.main:app --host 127.0.0.1 --port 9527 --reload
```

启动后可访问：
- 健康检查：`http://localhost:9527/api/v1/health`
- Swagger UI：`http://localhost:9527/docs`（`PRODUCTION=true` 时自动关闭）
- ReDoc：`http://localhost:9527/redoc`

---

## 🐳 Docker 部署

`docker-compose.yml` 包含 `api` 主服务和 `bgutil-provider`（`brainicism/bgutil-ytdlp-pot-provider:2.0.2`，用于生成 YouTube PO Token）。PostgreSQL 与 Redis 需由外部提供（云数据库或宿主机服务）。

### 1. 准备 `.env.production`

```bash
cp .env.example .env.production
```

`Dockerfile` 默认设置 `PRODUCTION=true`，生产模式下会强制校验以下环境变量：
- `SECRET_KEY`（长度至少 32 位）
- `DATABASE_URL`（如 `postgresql+psycopg://...` 或 `mysql+pymysql://...`）
- `REDIS_URL`（如 `redis://...` 或 `rediss://...`）

### 2. 启动服务

`Dockerfile` 启动命令已内置 `alembic upgrade head`，容器启动时会自动完成迁移并监听 `9527` 端口：

```bash
# 构建并启动 api 与 bgutil-provider
docker compose up -d --build

# 查看状态与日志
docker compose ps
docker compose logs -f api
```

### 3. Cookies 与代理配置

- **Cookies**：将 Netscape 格式的 Cookie 文件放入 `./cookies/` 目录（如 `youtube.txt`、`douyin.txt`、`tiktok.txt`），`docker-compose.yml` 会自动挂载到 `/app/cookies`；也可通过 `YOUTUBE_COOKIES_BASE64`、`DOUYIN_COOKIES_BASE64`、`TIKTOK_COOKIES_BASE64` 环境变量传入。
  - 本地获取匿名抖音 Cookie：安装 `playwright` 并执行 `playwright install chromium`，随后运行 `python scripts/refresh_douyin_cookies.py`。
- **代理**：设置 `VIDEO_PROXY` 作为全局默认出口代理。`YOUTUBE_PROXY`、`DOUYIN_PROXY`、`TIKTOK_PROXY` 未设置时默认继承 `VIDEO_PROXY`，设为空字符串则强制直连。
- **YouTube PO Token**：`docker-compose.yml` 默认已注入 `YOUTUBE_POT_BASE_URL=http://bgutil-provider:4416`。

---

## ⚙️ 环境变量说明

完整模板请参考 [`.env.example`](./.env.example)，主要配置项如下：

| 分类 | 核心变量 |
| :--- | :--- |
| **核心配置** | `PRODUCTION`, `SECRET_KEY`, `DATABASE_URL`, `REDIS_URL`, `BACKEND_CORS_ORIGINS`, `API_V1_STR` |
| **代理与 Cookies** | `VIDEO_PROXY`, `YOUTUBE_PROXY`, `DOUYIN_PROXY`, `TIKTOK_PROXY`, `YOUTUBE_COOKIES_BASE64`, `DOUYIN_COOKIES_BASE64`, `TIKTOK_COOKIES_BASE64` |
| **YouTube PO Token 与限制** | `YOUTUBE_POT_BASE_URL`, `YOUTUBE_POT_TIMEOUT`, `YOUTUBE_POT_PLAYER_CLIENTS`, `YOUTUBE_POT_FETCH_POLICY`, `YOUTUBE_DOWNLOAD_MAX_CONCURRENCY`, `YOUTUBE_MAX_DURATION_SECONDS`, `YOUTUBE_MAX_FILE_MB` |
| **兜底解析接口** | `DTK_API_BASE_URL`, `DTK_API_KEY`, `PARSE_VIDEO_BASE_URL`, `EXTERNAL_PARSE_TOKEN` |
| **OAuth2 与支付** | `GOOGLE_CLIENT_ID/SECRET`, `ALIPAY_*`, `STRIPE_*`, `PAYPAL_*`, `CREEM_*`, `AIRWALLEX_*` |
| **对象存储** | `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_BUCKET_NAME`, `MINIO_SECURE` |

---

## 📦 第三方库与开源致谢

### 核心 Python 依赖（`requirements.txt`）

| 分类 | 依赖包 |
| :--- | :--- |
| **Web 与数据校验** | `fastapi==0.165.1`, `uvicorn==0.55.0`, `pydantic==2.14.4`, `pydantic-settings==2.8.0`, `python-multipart==0.0.20`, `email-validator==2.2.0`, `python-dotenv==1.0.1` |
| **数据库与缓存** | `SQLAlchemy==2.1.9`, `alembic==1.14.1`, `psycopg[binary]==3.2.6`, `PyMySQL==1.1.1`, `redis==8.2.0`, `fastapi-limiter==0.1.6` |
| **安全与鉴权** | `python-jose[cryptography]==3.4.0`, `passlib==1.7.4`, `bcrypt==4.2.1`, `cryptography==44.0.1`, `pyOpenSSL==25.0.0` |
| **视频解析与传输** | `yt-dlp`（`2026.11.23`，内置于 `app/vendor/yt_dlp`）, `yt-dlp-ejs==0.8.0`, `deno==2.9.5`, `parse-video-py`（`0.0.3`）, `curl_cffi==0.17.0`, `httpx==0.28.1`, `requests==2.32.3`, `imageio-ffmpeg==0.6.0`, `parsel==1.10.0`, `lxml==5.3.1`, `fake-useragent==1.5.1`, `mutagen==1.47.0`, `pycryptodomex==3.21.0`, `Brotli==1.1.0`, `websockets==15.0`, `Pillow==11.1.0`, `PyYAML==6.0.2` |
| **支付与对象存储** | `stripe==7.11.0`, `paypalrestsdk==1.13.2`, `python-alipay-sdk==3.3.0`, `wechatpayv3==1.3.8`, `minio==7.1.11`, `qrcode[pil]==8.0` |

### 引用的开源项目与辅助服务

- **[yt-dlp](https://github.com/yt-dlp/yt-dlp)** — 核心多站点视频解析引擎（内置于 `app/vendor/yt_dlp`，版本 `2026.11.23`）。
- **[wujunwei928/parse-video-py](https://github.com/wujunwei928/parse-video-py)**（MIT）— Python 版多平台去水印解析库，兜底 25+ 国内及短视频平台。
- **[Brainicism/bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider)** — Docker 辅助容器（`brainicism/bgutil-ytdlp-pot-provider:2.0.2`），提供 YouTube PO Token 生成服务。
- **[Evil0ctal/Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API)**（Apache-2.0）— `app/vendor/short_video_signing/` 签名模块来源（已保留 Apache-2.0 LICENSE 与 NOTICE）。
- **[JoeanAmier/TikTokDownloader](https://github.com/JoeanAmier/TikTokDownloader)** — 抖音/TikTok 解析流程设计参考。
- **[Tyrrrz/YoutubeDownloader](https://github.com/Tyrrrz/YoutubeDownloader)** 与 **[Tyrrrz/YoutubeExplode](https://github.com/Tyrrrz/YoutubeExplode)** — YouTube 音视频流合并与分段下载设计参考。

---

## 📁 目录结构

```text
TubeSavely-Backend/
├── app/
│   ├── api/v1/                     # API 路由与控制器
│   ├── core/                       # 配置、中间件、鉴权与限流
│   ├── db/                         # 数据库连接与会话
│   ├── models/                     # SQLAlchemy 数据模型
│   ├── schemas/                    # Pydantic 请求与响应模型
│   ├── services/
│   │   ├── video/
│   │   │   ├── __init__.py         # 解析调度、yt-dlp、parse-video-py 与远程兜底
│   │   │   ├── download.py         # SSRF 防护代理、HLS/DASH 混流、流式下载
│   │   │   ├── runtime.py          # Deno 运行时、YouTube Cookie 与代理池轮换
│   │   │   ├── urls.py             # URL 提取与平台识别
│   │   │   └── platforms/          # 统一标准自定义解析框架与平台插件
│   │   │       ├── base.py         # PlatformParser 基类与数据结构
│   │   │       ├── registry.py     # 自动注册、响应包装与错误翻译
│   │   │       ├── bilibili.py     # B 站游客 buvid 解析器
│   │   │       ├── tencent.py      # 腾讯视频 getinfo 解析器
│   │   │       ├── xiaohongshu.py  # 小红书 SSR 状态解析器
│   │   │       ├── douyin_tiktok/  # 抖音与 TikTok 独立解析与 DTK 兜底
│   │   │       └── youtube/        # YouTube 下载合并与 PO Token 集成
│   │   └── ...                     # 鉴权、积分、支付、任务服务
│   └── vendor/
│       ├── yt_dlp/                 # 纯净内置 yt-dlp（2026.11.23）
│       └── short_video_signing/    # 抖音/TikTok 签名模块（Apache-2.0）
├── alembic/                        # 数据库迁移脚本
├── cookies/                        # Cookie 挂载目录（Git 忽略）
├── scripts/                        # 辅助脚本（如 refresh_douyin_cookies.py）
├── tests/                          # 单元测试与接口测试
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```

---

## 🧪 测试

测试套件基于 Python 标准库 `unittest`：

```bash
# 运行全量测试
PYTHONPATH=tests:. python -m unittest tests/test_*.py

# 运行内置 yt-dlp 回归检查
python -m unittest tests.test_yt_dlp_vendor -v

# 运行自定义解析器框架与平台测试
PYTHONPATH=tests:. python -m unittest tests.test_platform_parsers -v
```

---

## 📄 开源协议

本项目基于 [MIT License](LICENSE) 开源。
