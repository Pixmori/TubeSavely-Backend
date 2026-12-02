import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.main import app
from .test_config import test_settings

client = TestClient(app)

@pytest.fixture(scope="module")
def token(client) -> str:
    """获取测试用的token"""
    # 先注册一个用户
    client.post(
        f"{test_settings.API_V1_STR}/auth/register",
        json={
            "email": "test@example.com",
            "username": "testuser",
            "password": "testpass123"
        }
    )
    
    # 然后登录获取token
    response = client.post(
        f"{test_settings.API_V1_STR}/auth/login",
        data={
            "username": "test@example.com",
            "password": "testpass123"
        }
    )
    data = response.json()
    return data["access_token"]

def test_register_new_user():
    """测试注册新用户"""
    response = client.post(
        f"{test_settings.API_V1_STR}/auth/register",
        json={
            "email": "new@example.com",
            "username": "newuser",
            "password": "newpass123"
        }
    )
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == "new@example.com"
    assert data["username"] == "newuser"
    assert "id" in data

def test_register_duplicate_email():
    """测试重复邮箱注册"""
    response = client.post(
        f"{test_settings.API_V1_STR}/auth/register",
        json={
            "email": "test@example.com",
            "username": "testuser2",
            "password": "testpass123"
        }
    )
    assert response.status_code == 400
    assert "该邮箱已被注册" in response.json()["detail"]

def test_register_duplicate_username():
    """测试重复用户名注册"""
    response = client.post(
        f"{test_settings.API_V1_STR}/auth/register",
        json={
            "email": "test2@example.com",
            "username": "testuser",
            "password": "testpass123"
        }
    )
    assert response.status_code == 400
    assert "该用户名已被使用" in response.json()["detail"]

def test_login_success():
    """测试成功登录"""
    response = client.post(
        f"{test_settings.API_V1_STR}/auth/login",
        data={
            "username": "test@example.com",
            "password": "testpass123"
        }
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert "user" in data

def test_login_invalid_credentials():
    """测试无效的登录凭证"""
    response = client.post(
        f"{test_settings.API_V1_STR}/auth/login",
        data={
            "username": "test@example.com",
            "password": "wrongpass"
        }
    )
    assert response.status_code == 401
    assert "用户名或密码错误" in response.json()["detail"]

def test_get_user_me(token):
    """测试获取当前用户信息"""
    response = client.get(
        f"{test_settings.API_V1_STR}/users/me",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == "test@example.com"
    assert data["username"] == "testuser"

def test_update_user_me(token):
    """测试更新用户信息"""
    response = client.put(
        f"{test_settings.API_V1_STR}/users/me",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "username": "updated_user"
        }
    )
    assert response.status_code == 200
    data = response.json()
    assert data["username"] == "updated_user"

def test_get_user_downloads(token):
    """测试获取用户下载历史"""
    response = client.get(
        f"{test_settings.API_V1_STR}/users/me/downloads",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert isinstance(response.json(), list)

def test_get_user_credits(token):
    """测试获取用户积分历史"""
    response = client.get(
        f"{test_settings.API_V1_STR}/users/me/credits",
        headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    assert isinstance(response.json(), list)

def test_parse_video(token):
    """测试解析视频信息"""
    response = client.post(
        f"{test_settings.API_V1_STR}/videos/parse",
        headers={"Authorization": f"Bearer {token}"},
        json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}
    )
    assert response.status_code == 200
    data = response.json()
    assert "title" in data
    assert "formats" in data

def test_parse_invalid_video(token):
    """测试解析无效的视频URL"""
    response = client.post(
        f"{test_settings.API_V1_STR}/videos/parse",
        headers={"Authorization": f"Bearer {token}"},
        json={"url": "invalid_url"}
    )
    assert response.status_code == 400

def test_download_video(token):
    """测试下载视频"""
    response = client.post(
        f"{test_settings.API_V1_STR}/videos/download",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "Test Video",
            "format": "mp4"
        }
    )
    assert response.status_code == 200
    data = response.json()
    assert "message" in data
    assert "points_deducted" in data
    assert "remaining_points" in data

if __name__ == "__main__":
    pytest.main(["-v"]) 