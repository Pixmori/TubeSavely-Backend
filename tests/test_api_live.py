import httpx
import pytest
import asyncio

BASE_URL = "http://localhost:9527"

def test_test_endpoint():
    """Test the /test endpoint"""
    params = "hello"
    response = httpx.get(f"{BASE_URL}/test", params={"params": params})
    assert response.status_code == 200
    data = response.json()
    assert data["hi"] == params

def test_parse_valid_youtube():
    """Test parsing a valid YouTube URL"""
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    response = httpx.get(f"{BASE_URL}/parse", params={"url": url})
    assert response.status_code == 200
    data = response.json()
    assert data["code"] == 200
    assert data["msg"] == "success"
    assert "data" in data

def test_parse_invalid_url():
    """Test parsing an invalid URL"""
    url = "not_a_valid_url"
    response = httpx.get(f"{BASE_URL}/parse", params={"url": url})
    assert response.status_code == 200
    data = response.json()
    assert data["code"] == 400
    assert "invalid" in data["msg"].lower()

def test_rate_limiting():
    """Test rate limiting functionality"""
    # First request should succeed
    response1 = httpx.get(f"{BASE_URL}/test", params={"params": "test1"})
    assert response1.status_code == 200
    
    # Second request within 5 seconds should be rate limited
    response2 = httpx.get(f"{BASE_URL}/test", params={"params": "test2"})
    assert response2.status_code == 429  # Too Many Requests

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
