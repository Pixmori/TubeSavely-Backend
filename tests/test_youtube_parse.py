import httpx
import json

def test_youtube_parse():
    BASE_URL = "http://localhost:9527"
    youtube_urls = [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ"
    ]
    
    print("Testing YouTube URL parsing...")
    for url in youtube_urls:
        print(f"\nTesting URL: {url}")
        try:
            response = httpx.get(f"{BASE_URL}/parse", params={"url": url})
            print(f"Status: {response.status_code}")
            print(f"Response: {json.dumps(response.json(), indent=2)}")
        except Exception as e:
            print(f"Error: {str(e)}")

if __name__ == "__main__":
    test_youtube_parse()
