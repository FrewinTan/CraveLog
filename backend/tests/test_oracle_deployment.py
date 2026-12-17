"""Opt-in real Docker smoke test. Uses fake credentials and disposable volumes only."""
import hmac
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

import httpx
import pytest


@pytest.mark.skipif(os.getenv('CRAVELOG_DOCKER_TESTS') != '1', reason='Requires Docker and public base images')
def test_oracle_stack(tmp_path):
    root = Path(__file__).resolve().parents[2]
    project = 'cravelog-test-' + uuid4().hex[:10]
    secret = 'oracle-test-only-abcdefghijklmnopqrstuvwxyz0123456789'
    env_file = tmp_path / 'test.env'
    env_file.write_text(f'CRAVELOG_DOMAIN=localhost\nSUPABASE_URL=https://project.supabase.test\n'
                        f'SUPABASE_PUBLISHABLE_KEY=sb_publishable_test\nSUPABASE_WORKER_KEY=sb_secret_test\n'
                        f'CRAVELOG_WEBHOOK_SECRET={secret}\n')
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('CRAVELOG_', 'SUPABASE_', 'COMPOSE_'))}
    base = ['docker', 'compose', '--env-file', str(env_file), '-p', project]

    def command(args, timeout=300):
        result = subprocess.run(args, cwd=root, env=env, capture_output=True, text=True, timeout=timeout)
        assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
        return result.stdout

    config = json.loads(command(base + ['-f', 'compose.yaml', 'config', '--format', 'json']))
    config['services']['web']['ports'] = ['127.0.0.1::80', '127.0.0.1::443']
    for name, service in config['services'].items():
        assert name == 'web' or not service.get('ports'), f'{name} must stay private'
        if name == 'web':
            service['image'] = 'cravelog-oracle-smoke-web:local'
    test_compose = tmp_path / 'compose.json'
    test_compose.write_text(json.dumps(config))
    base += ['-f', str(test_compose)]
    try:
        command(base + ['up', '-d', '--build', '--wait', '--wait-timeout', '120'])
        address = command(base + ['port', 'web', '443']).strip()
        port = address.rsplit(':', 1)[-1]
        # The disposable localhost site uses Caddy's test-only internal certificate.
        with httpx.Client(base_url=f'https://localhost:{port}', verify=False, timeout=10, trust_env=False) as client:
            deadline = time.monotonic() + 15
            while True:
                try:
                    client.get('/api/health').raise_for_status()
                    break
                except httpx.HTTPError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.2)
            assert client.get('/').status_code == 200
            assert client.get('/api/health').json()['status'] == 'ok'
            assert client.get('/api/auth/me').status_code == 401
            assert client.get('/assets/missing.js').status_code == 404
            assert client.post('/webhooks/outbox', json={}).status_code == 403
            payload = json.dumps({'type': 'INSERT', 'schema': 'public', 'table': 'outbox_events',
                                  'record': {'event_id': str(uuid4()), 'event_type': 'post.ingested'}}).encode()
            stamp = str(int(time.time()))
            signature = hmac.new(secret.encode(), stamp.encode() + b'.' + payload, 'sha256').hexdigest()
            response = client.post('/webhooks/outbox', content=payload,
                                   headers={'X-CraveLog-Webhook-Timestamp': stamp,
                                            'X-CraveLog-Webhook-Signature': signature})
            assert response.status_code == 202
        assert command(base + ['exec', '-T', 'api', 'id', '-u']).strip() != '0'
        command(base + ['exec', '-T', 'api', 'python', '-c',
                        "import os, importlib.util; assert not os.getenv('SUPABASE_WORKER_KEY'); assert importlib.util.find_spec('pytest') is None"])
        command(base + ['exec', '-T', 'publisher', 'python', '-c',
                        "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health',timeout=3)"])
    finally:
        subprocess.run(base + ['down', '--volumes', '--remove-orphans'], cwd=root, env=env,
                       capture_output=True, timeout=60, check=True)
