import os
import subprocess
import sys
import unittest
from unittest.mock import AsyncMock, patch

os.environ.update({
    'VERCEL': '1', 'PRODUCTION': 'true', 'DATABASE_URL': 'sqlite://',
    'SECRET_KEY': 'temporary-test-secret-that-is-long-enough-for-ci',
    'REDIS_URL': 'redis://localhost:6379/0',
    'BACKEND_CORS_ORIGINS': '["https://tubesavely.com", "https://www.tubesavely.com"]',
})

from fastapi.testclient import TestClient
from fastapi_limiter import http_default_callback
from redis.exceptions import ConnectionError as RedisConnectionError
from sqlalchemy import create_engine, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.main import app
from app.core.deps import get_db
from app.db.session import engine as application_engine
from app.db.session import get_db as health_db
from app.db.base_class import Base
from app.models.feedback import Feedback
from app.models.user import User
from app.services.payments.alipay import AlipayService
from fastapi.middleware.cors import CORSMiddleware


class FullBackendTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            'sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool,
            hide_parameters=application_engine.hide_parameters,
        )
        Base.metadata.create_all(self.engine)
        factory = sessionmaker(bind=self.engine)

        def database():
            with factory() as session:
                yield session

        app.dependency_overrides[get_db] = database
        app.dependency_overrides[health_db] = database
        self.redis = AsyncMock()
        self.redis.evalsha.return_value = 0
        cors = next(middleware for middleware in app.user_middleware if middleware.cls is CORSMiddleware)
        # Each test owns its CORS fixture regardless of module import order.
        app.middleware_stack = None
        self.patches = [
            patch.dict(cors.kwargs, {'allow_origins': ['https://tubesavely.com', 'https://www.tubesavely.com']}),
            patch('app.main.redis.from_url', return_value=self.redis),
            patch('app.main.FastAPILimiter.init', new=AsyncMock()),
            patch('app.main.FastAPILimiter.close', new=AsyncMock()),
            patch('app.main.FastAPILimiter.redis', self.redis),
            patch('app.main.FastAPILimiter.http_callback', http_default_callback),
        ]
        for item in self.patches:
            item.start()
        self.client = TestClient(app, base_url='https://testserver')
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for item in reversed(self.patches):
            item.stop()
        app.dependency_overrides.clear()
        app.middleware_stack = None
        self.engine.dispose()

    def test_production_disables_interactive_docs(self):
        # Settings are fixed when app.main is first imported, so other test
        # modules may already have loaded a non-production app. Check a fresh
        # interpreter instead of the shared in-process app.
        env = {**os.environ, 'PRODUCTION': 'true', 'VERCEL': '1'}
        code = 'from app.main import app; print(app.docs_url, app.redoc_url)'
        result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True,
                                cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-500:])
        self.assertEqual(result.stdout.strip().splitlines()[-1], 'None None')

    def test_openapi_exposes_only_enabled_business_routes(self):
        paths = self.client.get('/api/v1/openapi.json').json()['paths']
        for path in ['/api/v1/auth/register', '/api/v1/auth/login', '/api/v1/users/profile',
                     '/api/v1/videos/parse', '/api/v1/payments/create', '/api/v1/payments/orders',
                     '/api/v1/credits/', '/api/v1/feedback/']:
            self.assertIn(path, paths)
        self.assertNotIn('/api/v1/tasks/convert', paths)
        self.assertIn({}, paths['/api/v1/feedback/']['post']['security'])

    def test_feedback_accepts_guests_and_links_signed_in_accounts(self):
        path = '/api/v1/feedback/'
        account = {'email': 'feedback-account@example.com', 'username': 'feedback', 'password': 'test-password-123'}
        self.assertEqual(self.client.post('/api/v1/auth/register', json=account).json()['code'], 200)
        login = self.client.post('/api/v1/auth/login', json={k: account[k] for k in ['email', 'password']}).json()
        self.assertEqual(login['code'], 200)

        payload = {'name': 'Contact', 'email': 'reply@example.com', 'content': 'Guest feedback', 'type': 'other'}
        guest = self.client.post(path, json=payload)
        self.assertEqual(guest.status_code, 200)
        self.assertEqual(guest.json()['code'], 200)

        signed_in = self.client.post(
            path,
            json={**payload, 'content': 'Signed-in feedback'},
            headers={'Authorization': 'Bearer ' + login['data']['access_token']},
        )
        self.assertEqual(signed_in.status_code, 200)
        self.assertEqual(signed_in.json()['code'], 200)

        invalid = self.client.post(path, json=payload, headers={'Authorization': 'Bearer invalid-token'})
        self.assertEqual(invalid.status_code, 401)
        self.redis.evalsha.assert_awaited_once()

        with sessionmaker(bind=self.engine)() as session:
            user_id = session.scalar(select(User.id).where(User.email == account['email']))
            self.assertIsNotNone(user_id)
            records = session.execute(
                select(Feedback.content, Feedback.email, Feedback.user_id).order_by(Feedback.id)
            ).all()
            self.assertEqual(records, [
                ('Guest feedback', payload['email'], None),
                ('Signed-in feedback', payload['email'], user_id),
            ])

    def test_feedback_returns_http_error_when_storage_fails(self):
        with patch('app.api.v1.endpoints.feedback.create_feedback', side_effect=SQLAlchemyError('database details')):
            response = self.client.post('/api/v1/feedback/', json={'content': 'Feedback'})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()['msg'], 'Failed to submit feedback')

    def test_feedback_write_does_not_log_its_values(self):
        payload = {'content': 'Private feedback fixture', 'email': 'private-feedback@example.com'}
        with self.assertLogs('sqlalchemy.engine', level='INFO') as logs:
            response = self.client.post('/api/v1/feedback/', json=payload)
        self.assertEqual(response.json()['code'], 200)
        output = '\n'.join(logs.output)
        self.assertIn('INSERT INTO feedbacks', output)
        self.assertNotIn(payload['content'], output)
        self.assertNotIn(payload['email'], output)

    def test_feedback_rejects_overlong_name_without_logging_input(self):
        payload = {'name': '访' * 101, 'content': 'Feedback', 'email': 'invalid feedback fixture'}
        with self.assertLogs('app.core.exceptions', level='ERROR') as logs:
            response = self.client.post('/api/v1/feedback/', json=payload)
        data = response.json()
        self.assertEqual(data['code'], 422)
        self.assertIn(('body', 'name'), [tuple(error['loc']) for error in data['data']['errors']])
        output = '\n'.join(logs.output)
        self.assertIn('string_too_long', output)
        self.assertNotIn(payload['name'], output)
        self.assertNotIn(payload['email'], output)
        with sessionmaker(bind=self.engine)() as session:
            self.assertIsNone(session.scalar(select(Feedback.id)))

    def test_guest_feedback_is_rate_limited_before_storage(self):
        self.redis.evalsha.side_effect = [0, 3000]
        path = '/api/v1/feedback/'
        payload = {'content': 'Guest feedback'}

        self.assertEqual(self.client.post(path, json=payload).status_code, 200)
        limited = self.client.post(path, json=payload, headers={'X-Forwarded-For': '192.0.2.5'})
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.headers['retry-after'], '3')
        self.assertEqual(self.redis.evalsha.await_args_list[0], self.redis.evalsha.await_args_list[1])
        self.assertEqual(self.redis.evalsha.await_args.args[3:], ('5', '60000'))
        with sessionmaker(bind=self.engine)() as session:
            self.assertEqual(session.scalars(select(Feedback.content)).all(), ['Guest feedback'])

    def test_guest_feedback_returns_503_when_redis_is_unreachable(self):
        self.redis.evalsha.side_effect = RedisConnectionError('Redis unavailable')
        with patch('app.api.v1.endpoints.feedback.create_feedback') as create:
            response = self.client.post('/api/v1/feedback/', json={'content': 'Feedback'})
        self.assertEqual(response.status_code, 503)
        create.assert_not_called()

    def test_register_login_profile_and_payment_history(self):
        account = {'email': 'deployment@example.com', 'username': 'deployment', 'password': 'test-password-123'}
        registration = self.client.post('/api/v1/auth/register', json=account).json()
        self.assertEqual(registration['code'], 200, registration.get('msg'))
        login = self.client.post('/api/v1/auth/login', json={k: account[k] for k in ['email', 'password']}).json()
        self.assertEqual(login['code'], 200, login.get('msg'))
        headers = {'Authorization': 'Bearer ' + login['data']['access_token']}
        profile = self.client.get('/api/v1/users/profile', headers=headers).json()
        self.assertEqual(profile['data']['email'], account['email'])
        orders = self.client.get('/api/v1/payments/orders', headers=headers).json()
        self.assertEqual(orders['code'], 200)
        self.assertEqual(orders['data'], [])

    def test_refresh_cookie_rotates_access_token(self):
        account = {'email': 'refresh@example.com', 'username': 'refresh', 'password': 'test-password-123'}
        registration = self.client.post('/api/v1/auth/register', json=account)
        self.assertEqual(registration.json()['code'], 200)
        self.assertIn('refresh_token', registration.cookies)

        # Simulate a later browser request that relies on the HttpOnly cookie.
        response = self.client.post('/api/v1/auth/refresh')
        body = response.json()
        self.assertEqual(body['code'], 200, body.get('msg'))
        self.assertTrue(body['data']['access_token'])
        self.assertEqual(body['data']['user']['email'], account['email'])
        self.assertIn('refresh_token', response.cookies)

    def test_refresh_requires_valid_cookie(self):
        client = TestClient(app, base_url='https://testserver')
        client.__enter__()
        try:
            response = client.post('/api/v1/auth/refresh').json()
            self.assertEqual(response['code'], 401)
        finally:
            client.__exit__(None, None, None)


    def test_payment_checkout_is_disabled_in_free_mode(self):
        from app.core.config import settings

        with patch.object(settings, 'PAYMENTS_ENABLED', False):
            methods = self.client.get('/api/v1/payments/methods').json()
            self.assertEqual(methods['data'], [])

            account = {'email': 'free-mode@example.com', 'username': 'free-mode', 'password': 'test-password-123'}
            registration = self.client.post('/api/v1/auth/register', json=account).json()
            headers = {'Authorization': 'Bearer ' + registration['data']['access_token']}
            checkout = self.client.post(
                '/api/v1/payments/create?credit_amount_id=1&currency=USD&payment_method=stripe',
                headers=headers,
            ).json()
            self.assertEqual(checkout['code'], 410)

    def test_protected_routes_require_login(self):
        self.assertEqual(self.client.get('/api/v1/users/profile').status_code, 401)
        self.assertEqual(self.client.get('/api/v1/payments/orders').status_code, 401)

    def test_official_frontend_domains_pass_cors_preflight(self):
        for origin in ('https://tubesavely.com', 'https://www.tubesavely.com'):
            with self.subTest(origin=origin):
                response = self.client.options('/api/v1/auth/login', headers={
                    'Origin': origin,
                    'Access-Control-Request-Method': 'POST',
                    'Access-Control-Request-Headers': 'content-type,authorization',
                })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers['access-control-allow-origin'], origin)
                self.assertEqual(response.headers['access-control-allow-credentials'], 'true')

    def test_retired_frontend_domain_is_not_allowed_by_cors(self):
        response = self.client.options('/api/v1/auth/login', headers={
            'Origin': 'https://tube-savely-vue.vercel.app',
            'Access-Control-Request-Method': 'POST',
        })
        self.assertNotIn('access-control-allow-origin', response.headers)

    def test_health_checks_database_and_redis(self):
        response = self.client.get('/api/v1/health')
        self.assertEqual(response.json()['status'], 'healthy')

    def test_alipay_credentials_are_loaded_only_on_payment_use(self):
        with patch('app.services.payments.alipay.AliPay') as factory:
            service = AlipayService()
            factory.assert_not_called()
            self.assertIs(service.client, factory.return_value)
            self.assertIs(service.client, factory.return_value)
            factory.assert_called_once()


if __name__ == '__main__':
    unittest.main()
