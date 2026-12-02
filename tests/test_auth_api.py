import httpx
import random
import string
from typing import Dict

BASE_URL = "http://localhost:8000/api/v1"

def generate_random_user():
    """Generate random user credentials"""
    random_string = ''.join(random.choices(string.ascii_letters + string.digits, k=8))
    return {
        "username": f"testuser_{random_string}",
        "email": f"test_{random_string}@example.com",
        "password": f"Password123_{random_string}"
    }

def test_register_and_login():
    """Test user registration and login flow"""
    # Generate random user credentials
    user_data = generate_random_user()
    
    print("\n1. Testing user registration...")
    url = f"{BASE_URL}/auth/register"
    print(f"Request URL: {url}")
    response = httpx.post(url, json=user_data)
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")
    
    print("\n2. Testing login with registered user...")
    login_data = {
        "username": user_data["username"],
        "password": user_data["password"]
    }
    url = f"{BASE_URL}/auth/login"
    print(f"Request URL: {url}")
    response = httpx.post(
        url,
        data=login_data,  # Note: login endpoint expects form data, not JSON
        headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")
    
    if response.status_code == 200:
        token = response.json()["access_token"]
        
        print("\n3. Testing get current user info...")
        url = f"{BASE_URL}/users/me"
        print(f"Request URL: {url}")
        response = httpx.get(
            url,
            headers={"Authorization": f"Bearer {token}"}
        )
        print(f"Status: {response.status_code}")
        print(f"Response: {response.json()}")

def test_invalid_login():
    """Test login with invalid credentials"""
    print("\nTesting login with invalid credentials...")
    login_data = {
        "username": "nonexistent_user",
        "password": "wrong_password"
    }
    url = f"{BASE_URL}/auth/login"
    print(f"Request URL: {url}")
    response = httpx.post(
        url,
        data=login_data,
        headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")

def test_duplicate_registration():
    """Test registering with existing username/email"""
    # First register a user
    user_data = generate_random_user()
    url = f"{BASE_URL}/auth/register"
    print(f"Request URL: {url}")
    response = httpx.post(url, json=user_data)
    
    print("\nTesting registration with existing username...")
    duplicate_user = generate_random_user()
    duplicate_user["username"] = user_data["username"]  # Use same username
    url = f"{BASE_URL}/auth/register"
    print(f"Request URL: {url}")
    response = httpx.post(url, json=duplicate_user)
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")
    
    print("\nTesting registration with existing email...")
    duplicate_user = generate_random_user()
    duplicate_user["email"] = user_data["email"]  # Use same email
    url = f"{BASE_URL}/auth/register"
    print(f"Request URL: {url}")
    response = httpx.post(url, json=duplicate_user)
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")

if __name__ == "__main__":
    print("=== Testing Authentication API ===")
    test_register_and_login()
    test_invalid_login()
    test_duplicate_registration()
