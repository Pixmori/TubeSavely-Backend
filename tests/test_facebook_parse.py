import requests
import json

def login():
    try:
        # 先注册一个测试用户
        register_url = 'http://localhost:8000/api/v1/auth/register'
        register_data = {
            'email': 'test@example.com',
            'username': 'testuser',
            'password': 'testpass123'
        }
        requests.post(register_url, json=register_data)

        # 登录获取token
        login_url = 'http://localhost:8000/api/v1/auth/login'
        login_data = {
            'email': 'test@example.com',
            'password': 'testpass123'
        }
        response = requests.post(login_url, json=login_data)
        response_data = response.json()
        if response_data.get('code') == 200 and response_data.get('data'):
            return response_data['data']['access_token']
        return None
    except Exception as e:
        print(f'Login Error: {e}')
        return None

def test_facebook_parse():
    try:
        # 获取认证token
        token = login()
        if not token:
            print('Failed to get authentication token')
            return

        # 测试视频解析
        base_url = 'http://localhost:8000/api/v1/videos/parse'
        video_url = 'https://www.facebook.com/100000124835838/videos/329176782997696/'
        headers = {'Authorization': f'Bearer {token}'}
        # 使用GET请求，将视频URL作为查询参数
        response = requests.get(f'{base_url}?url={video_url}', headers=headers)
        print('Status Code:', response.status_code)
        print('Response:', json.dumps(response.json(), indent=2, ensure_ascii=False))
    except Exception as e:
        print(f'Error: {e}')

if __name__ == '__main__':
    test_facebook_parse()