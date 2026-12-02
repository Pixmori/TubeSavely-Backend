from pydantic_settings import BaseSettings
from typing import Optional, List

class TestSettings(BaseSettings):
    # 基本配置
    API_V1_STR: str = "/api/v1"
    PROJECT_NAME: str = "TubeSavely API Test"
    
    # JWT配置
    SECRET_KEY: str = "your-secret-key-here"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    
    # 数据库配置
    DATABASE_URL: str = "sqlite:///./test.db"
    
    # 测试用户配置
    FIRST_SUPERUSER_EMAIL: str = "admin@test.com"
    FIRST_SUPERUSER_USERNAME: str = "admin"
    FIRST_SUPERUSER_PASSWORD: str = "admin123"
    
    class Config:
        case_sensitive = True

test_settings = TestSettings() 