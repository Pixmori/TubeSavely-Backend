import pytest
from fastapi.testclient import TestClient

def test_parse_valid_url(client: TestClient, test_video_url: str):
    response = client.get(f"/parse?url={test_video_url}")
    assert response.status_code == 200
    data = response.json()
    assert data["code"] == 200
    assert data["msg"] == "success"
    assert "data" in data

def test_parse_invalid_url(client: TestClient, invalid_url: str):
    response = client.get(f"/parse?url={invalid_url}")
    assert response.status_code == 200  # API returns 200 with error code in body
    data = response.json()
    assert data["code"] == 400
    assert "invalid" in data["msg"].lower()

def test_rate_limiting(client: TestClient, test_video_url: str):
    # First request should succeed
    response1 = client.get(f"/parse?url={test_video_url}")
    assert response1.status_code == 200
    
    # Second request within 5 seconds should be rate limited
    response2 = client.get(f"/parse?url={test_video_url}")
    assert response2.status_code == 429  # Too Many Requests
