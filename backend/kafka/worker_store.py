"""Backend-only extraction RPC access. Never use this key in the web client."""

import os
from urllib.parse import urlsplit

import httpx


class WorkerDatabaseError(RuntimeError):
    pass


class WorkerStore:
    def __init__(self, url: str, key: str, http=None):
        parsed = urlsplit(url)
        local = parsed.hostname in {'localhost', '127.0.0.1', '::1'}
        if (not parsed.hostname or parsed.username or parsed.password or parsed.query
            or parsed.fragment or parsed.path not in ('', '/')
            or (parsed.scheme != 'https' and not (local and parsed.scheme == 'http'))):
            raise ValueError('Set SUPABASE_URL to your Supabase project URL.')
        if not key.startswith('sb_secret_'):
            raise ValueError('Set SUPABASE_WORKER_KEY to a backend-only Supabase secret key.')
        self.url = url.rstrip('/')
        self.key = key
        self.http = http or httpx.Client(timeout=20, follow_redirects=False)

    @classmethod
    def from_env(cls):
        return cls(os.getenv('SUPABASE_URL', ''), os.getenv('SUPABASE_WORKER_KEY', ''))

    def close(self):
        self.http.close()

    def rpc(self, name, **body):
        try:
            response = self.http.post(
                f'{self.url}/rest/v1/rpc/cravelog_worker_{name}',
                headers={'apikey': self.key, 'Content-Type': 'application/json'}, json=body,
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            raise WorkerDatabaseError('Worker database request failed; pending work was not acknowledged.') from None

    def claim_publication(self):
        result = self.rpc('publish_claim')
        if result is not None and (not isinstance(result, dict) or not result.get('claim_token') or not isinstance(result.get('payload'), dict)):
            raise WorkerDatabaseError('Unexpected publication claim response.')
        return result

    def publication_result(self, event, error_code=None):
        result = self.rpc('publish_result', p_event_id=event['event_id'],
                          p_claim_token=event['claim_token'], p_error_code=error_code)
        if not isinstance(result, bool):
            raise WorkerDatabaseError('Unexpected publication result response.')
        return result

    def claim(self, event):
        from backend.extraction import VERSION
        result = self.rpc('claim', p_event_id=str(event.event_id),
                          p_submission_id=str(event.submission_id), p_source_url=event.source_url, p_version=VERSION)
        if not isinstance(result, dict) or result.get('action') not in {'skip', 'retry', 'process'}:
            raise WorkerDatabaseError('Unexpected extraction claim response.')
        return result

    def finish(self, event, claim_token, result=None, error_code=None, error_message=None):
        saved = self.rpc('finish', p_event_id=str(event.event_id),
                        p_submission_id=str(event.submission_id), p_claim_token=claim_token,
                        p_result=result, p_error_code=error_code, p_error_message=error_message)
        if not isinstance(saved, bool):
            raise WorkerDatabaseError('Unexpected extraction completion response.')
        return saved

    def analytics_snapshot(self, event_ids):
        result = self.rpc('analytics_snapshot', p_event_ids=event_ids)
        if not isinstance(result, list):
            raise WorkerDatabaseError('Unexpected analytics snapshot response.')
        return result

    def analytics_store(self, owner_id, revision, summary):
        result = self.rpc('analytics_store', p_owner_id=owner_id, p_revision=revision, p_summary=summary)
        if not isinstance(result, bool):
            raise WorkerDatabaseError('Unexpected analytics result response.')
        return result
