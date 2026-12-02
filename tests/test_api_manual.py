import httpx
import time

BASE_URL = "http://localhost:9527"

def test_endpoints():
    # Test the /test endpoint
    print("\nTesting /test endpoint...")
    params = "hello"
    response = httpx.get(f"{BASE_URL}/test", params={"params": params})
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")

    # Test parsing a valid YouTube URL
    print("\nTesting /parse endpoint with YouTube URL...")
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    response = httpx.get(f"{BASE_URL}/parse", params={"url": url})
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")

    # Test parsing an invalid URL
    print("\nTesting /parse endpoint with invalid URL...")
    url = "not_a_valid_url"
    response = httpx.get(f"{BASE_URL}/parse", params={"url": url})
    print(f"Status: {response.status_code}")
    print(f"Response: {response.json()}")

    # Test rate limiting
    print("\nTesting rate limiting...")
    print("First request:")
    response1 = httpx.get(f"{BASE_URL}/test", params={"params": "test1"})
    print(f"Status: {response1.status_code}")
    print(f"Response: {response1.json()}")
    
    print("\nSecond request (should be rate limited):")
    response2 = httpx.get(f"{BASE_URL}/test", params={"params": "test2"})
    print(f"Status: {response2.status_code}")
    if response2.status_code == 429:
        print("Rate limiting working as expected")
    else:
        print(f"Response: {response2.json()}")

if __name__ == "__main__":
    test_endpoints()
