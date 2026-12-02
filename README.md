# TubeSavely Backend

基于 FastAPI 构建的视频下载和管理系统后端服务。

## 技术栈

- Python 3.12+
- FastAPI 0.109.0
- SQLAlchemy 1.4.51
- MySQL 8.0+
- Redis (通过 aioredis 2.0.1)
- JWT Authentication (python-jose 3.3.0)
- OAuth2 (Google, GitHub)
- Rate Limiting (fastapi-limiter 0.1.6)
- Web Scraping (parsel 1.9.0)
- yt-dlp: 视频解析下载
- FFmpeg: 视频处理
- PayPal SDK: PayPal 支付集成
- Stripe SDK: 信用卡支付集成
- Alipay SDK: 支付宝集成
- WeChat Pay SDK: 微信支付集成
- MinIO: 对象存储服务

## 项目结构

```
backend/
├── app/                         # 主应用目录
│   ├── api/                     # API 路由
│   │   └── v1/                  # API v1 版本
│   ├── core/                    # 核心配置
│   │   ├── config.py            # 配置文件
│   │   ├── auth.py              # 鉴权
│   │   ├── oauth.py             # 三方鉴权
│   │   ├── deps.py              # 数据库实例
│   │   ├── exception.py         # 异常处理
│   │   ├── logger.py            # 日志
│   │   ├── middleware.py        # 中间件
│   │   └── security.py          # 安全相关
│   ├── db/                      # 数据库相关
│   ├── models/                  # 数据库模型
│   ├── schemas/                 # Pydantic 模型
│   ├── services/                # 业务逻辑
│   │   ├── video.py             # 视频服务
│   │   ├── payment.py           # 支付服务
│   │   ├── payments/            # 支付渠道服务
│   │   │   ├── alipay.py        # 支付宝服务
│   │   │   ├── wechat.py        # 微信支付服务
│   │   │   ├── paypal.py        # PayPal服务
│   │   │   ├── stripe.py        # Stripe服务
│   │   │   └── airwallex.py     # Airwallex服务
│   │   ├── video_transaction.py # 视频交易服务
│   │   └── task.py              # 任务服务
│   └─── vendor                  # 第三方解析服务
├── alembic/                     # 数据库迁移
├── downloads/                   # 下载文件存储
├── logs/                        # 日志文件
├── tests/                       # 测试用例
├── supportedsites.md            # 支持的视频网站列表
└── urls.md                      # API 文档
```

## 主要功能模块

1. 用户管理
   - 用户注册和登录
   - OAuth2 社交账号登录 (Google, GitHub, WeChat, Facebook)
   - 用户资料管理
   - JWT 认证和授权

2. 视频管理
   - 视频链接解析
   - 视频下载
   - 下载历史记录
   - 格式转换

3. 支付系统
   - 多渠道支付集成
     - 支付宝 (AliPay)
     - 微信支付 (WeChat Pay)
     - PayPal
     - Stripe (信用卡)
     - Airwallex
   - 积分充值管理
   - 支付订单处理
   - 支付回调处理

4. 任务系统
   - 视频格式转换
   - AI 视频生成
   - 任务队列管理
   - 进度追踪

5. 反馈系统
   - 用户反馈提交
   - 反馈记录管理

6. 积分系统
   - 用户积分管理
   - 积分历史记录

## API 端点

1. 认证相关
   ```
   POST /api/v1/auth/register         # 用户注册
   POST /api/v1/auth/login            # 用户登录
   POST /api/v1/auth/oauth/google     # Google OAuth 登录
   POST /api/v1/auth/oauth/github     # GitHub OAuth 登录
   POST /api/v1/auth/oauth/facebook   # Facebook OAuth 登录
   POST /api/v1/auth/oauth/wechat     # 微信 OAuth 登录
   ```

2. 用户相关
   ```
   GET  /api/v1/users/profile         # 获取用户资料
   PUT  /api/v1/users/profile         # 更新用户资料
   GET  /api/v1/users                 # 获取用户列表
   POST /api/v1/users                 # 创建新用户
   POST /api/v1/users/avatar          # 上传头像
   ```

3. 视频相关
   ```
   GET  /api/v1/videos/parse          # 解析视频链接
   POST /api/v1/videos                # 创建视频记录
   GET  /api/v1/videos/history        # 获取下载历史
   DELETE /api/v1/videos/{id}         # 删除视频
   ```

4. 支付相关
   ```
   POST /api/v1/payments/create             # 购买积分
   POST /api/v1/payments/webhook/{provider} # 支付回调
   GET  /api/v1/payments/orders             # 获取支付订单列表
   GET  /api/v1/payments/status/{order_id}  # 获取订单状态
   ```

5. 任务相关
   ```
   POST /api/v1/tasks/convert              # 创建转换任务
   POST /api/v1/tasks/generate             # 创建生成任务
   GET  /api/v1/tasks/list                 # 获取任务列表
   GET  /api/v1/tasks/{task_id}            # 获取任务详情
   DELETE /api/v1/tasks/{task_id}          # 取消任务
   ```

6. 积分相关
   ```
   GET  /api/v1/credits                     # 获取积分余额
   GET  /api/v1/credits/history             # 获取积分历史
   POST /api/v1/credits/add                 # 增加积分
   POST /api/v1/credits/deduct              # 扣除积分
   ```

## 环境配置

### 1. 创建并激活虚拟环境

Windows:
```bash
python -m venv .venv
.venv\Scripts\activate
```

Linux/Mac:
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

### 3. 环境变量配置

创建 `.env` 文件并配置以下环境变量：
```
PYTHONPATH=/path/to/your/project/backend/app
DATABASE_URL=mysql+pymysql://user:password@localhost/tubesavely?charset=utf8mb4
REDIS_URL=redis://localhost:6379/0
SECRET_KEY=your-secret-key
API_V1_STR=/api/v1
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30

# OAuth2 配置
GOOGLE_CLIENT_ID=your-google-client-id
GOOGLE_CLIENT_SECRET=your-google-client-secret
GITHUB_CLIENT_ID=your-github-client-id
GITHUB_CLIENT_SECRET=your-github-client-secret
FACEBOOK_CLIENT_ID=your-facebook-client-id
FACEBOOK_CLIENT_SECRET=your-facebook-client-secret
WECHAT_APP_ID=your-wechat-app-id
WECHAT_APP_SECRET=your-wechat-app-secret

# MinIO配置
MINIO_ENDPOINT=your-minio-endpoint
MINIO_ACCESS_KEY=your-minio-access-key
MINIO_SECRET_KEY=your-minio-secret-key
MINIO_BUCKET_NAME=your-minio-bucket-name
MINIO_SECURE=true

# 支付相关配置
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
CREEM_API_KEY=your-creem-api-key
```

### 4. 数据库配置

1. 确保 MySQL 8.0+ 已安装并运行
2. 创建数据库：
```sql
CREATE DATABASE tubesavely CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```
3. 运行数据库迁移：
```bash
alembic upgrade head
```

### 5. Redis 配置

确保 Redis 服务器已安装并运行在默认端口 (6379)。Redis 用于：
- API 速率限制
- 缓存管理
- 任务队列

### 6. 启动项目

确保你已经完成了上述所有配置步骤，然后按照以下步骤启动项目：

1. 激活虚拟环境（如果尚未激活）：
```bash
source .venv/bin/activate  # Linux/Mac
# 或
.venv\bin\activate    # Windows
```

2. 启动后端服务：
```bash
# 开发模式（带有自动重载）
python -m uvicorn app.main:app --host 127.0.0.1 --port 9527 --reload

# 生产模式
python -m uvicorn app.main:app --host 127.0.0.1 --port 9527
```

启动后，可以通过以下地址访问：
- 检查：http://localhost:9527/api/v1/health
- API 文档：http://localhost:9527/docs
- ReDoc 文档：http://localhost:9527/redoc
- API 根路径：http://localhost:9527/api/v1

## 部署说明

### Docker 部署

项目提供了 Docker 部署支持，包含以下服务：
- FastAPI 应用服务
- MySQL 8.0 数据库
- Redis 7.0 缓存服务

#### 前置要求
- Docker 20.10+
- Docker Compose v2.0+

#### 部署步骤

1. 构建并启动服务
```bash
# 在项目根目录下运行
docker-compose up -d
```

2. 执行数据库迁移
```bash
# 进入 API 容器
docker-compose exec api bash

# 执行迁移
alembic upgrade head

# 退出容器
exit
```

3. 验证服务状态
```bash
# 检查容器状态
docker-compose ps

# 查看应用日志
docker-compose logs -f api
```

#### 常用操作

- 停止服务：`docker-compose down`
- 重启服务：`docker-compose restart`
- 查看日志：`docker-compose logs -f [service_name]`
- 进入容器：`docker-compose exec [service_name] bash`

#### 数据持久化
- MySQL 数据存储在 `mysql_data` 卷中
- Redis 数据存储在 `redis_data` 卷中
- 下载文件存储在 `./downloads` 目录
- 日志文件存储在 `./logs` 目录

## 速率限制配置

API 默认限制：
- 未认证用户：10 请求/分钟
- 已认证用户：60 请求/分钟
- 下载请求：3 请求/分钟

可在 `app/core/config.py` 中调整这些限制。

## 日志配置

日志文件位于 `logs/` 目录：
- `app.log`: 应用程序日志
- `access.log`: 访问日志
- `error.log`: 错误日志

## 下载配置

下载的视频文件将保存在 `downloads/` 目录中，按用户ID和日期组织：
```
downloads/
├── user_1/
│   ├── 2024-03/
│   └── 2024-02/
└── user_2/
    └── 2024-03/
```

## 支持的视频网站

详见 `supportedsites.md` 文件，包括但不限于：
- YouTube
- Bilibili
- Twitter
- TikTok

## 测试

运行测试：
```bash
pytest
```

生成测试覆盖率报告：
```bash
pytest --cov=app tests/
```

## 贡献

1. Fork 项目
2. 创建特性分支
3. 提交代码
4. 发起 Pull Request

## 许可证

MIT License
