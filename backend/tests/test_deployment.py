"""Import the API from a bundle with the same Python exclusions as Vercel."""

import fnmatch
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def test_vercel_bundle_can_import_and_start_the_api(tmp_path):
    root = Path(__file__).resolve().parents[2]
    config = json.loads((root / 'vercel.json').read_text())
    pattern = config['functions']['api/index.py']['excludeFiles']
    exclusions = pattern.removeprefix('{').removesuffix('}').split(',')
    for directory in ['api', 'backend']:
        for source in (root / directory).rglob('*.py'):
            relative = source.relative_to(root).as_posix()
            if '__pycache__' in source.parts or any(fnmatch.fnmatchcase(relative, glob) for glob in exclusions):
                continue
            target = tmp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    assert not (tmp_path / 'backend/logs/logging_config.py').exists()
    script = '''
import sys
sys.path.insert(0, sys.argv[1])
from api.index import app
from fastapi.testclient import TestClient
with TestClient(app) as client:
    assert client.get('/api/health').status_code == 200
    assert client.post('/api/auth/login', json={}).status_code == 403
'''
    result = subprocess.run([sys.executable, '-I', '-c', script, str(tmp_path)],
                            cwd=tmp_path, env={**os.environ, 'VERCEL': '1'},
                            text=True, capture_output=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / 'logs').exists()
