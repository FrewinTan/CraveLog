"""Auth and Data API contracts use mocked Supabase HTTP, never real users."""

import base64
import hashlib
import json
from dataclasses import replace

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from backend.app import app
from backend.supabase.auth import ACCESS_COOKIE, REFRESH_COOKIE, PKCE_COOKIE
from backend.models import Candidate
from backend.repository import Repository
from backend.scraper import CaptionResult
from backend.supabase.supabase_client import Settings, Supabase

USER_ID = "11111111-1111-4111-8111-111111111111"
SUBMISSION_ID = "22222222-2222-4222-8222-222222222222"
USER = {
    "id": USER_ID,
    "email": "owner@example.com",
    "user_metadata": {"name": "Food Lover"},
    "created_at": "before",
}
SESSION = {
    "access_token": "access-token",
    "refresh_token": "refresh-token",
    "user": USER,
    "expires_in": 3600,
}
PASSWORD = "a memorable test password"


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAVELOG_LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("VERCEL", raising=False)
    calls = []

    def default(request):
        if request.url.path == "/auth/v1/token":
            return httpx.Response(200, json=SESSION)
        if request.url.path == "/auth/v1/user":
            if request.headers.get("Authorization") == "Bearer access-token":
                return httpx.Response(200, json=USER)
            return httpx.Response(401, json={"error_code": "bad_jwt"})
        if request.url.path == "/auth/v1/signup":
            return httpx.Response(200, json=USER)
        if request.url.path == "/auth/v1/logout":
            return httpx.Response(204)
        if request.url.path == "/auth/v1/recover":
            return httpx.Response(200, json={})
        return httpx.Response(200, json=[])

    state = {"handle": default, "calls": calls}

    def handle(request):
        calls.append(request)
        return state["handle"](request)

    with TestClient(app, headers={"X-CraveLog-Request": "1"}) as client:
        app.state.supabase.http.close()
        http = httpx.Client(transport=httpx.MockTransport(handle))
        app.state.supabase = Supabase(
            Settings(
                "https://project.supabase.test",
                "sb_publishable_test",
                "http://127.0.0.1:5173",
                False,
            ),
            http,
        )
        yield client, state


def login(client):
    return client.post(
        "/api/auth/login", json={"email": " Owner@Example.COM ", "password": PASSWORD}
    )


def test_login_keeps_tokens_in_httponly_cookies_only(service):
    client, state = service
    response = login(client)
    assert response.status_code == 200
    assert response.json() == {
        "id": USER_ID,
        "email": "owner@example.com",
        "name": "Food Lover",
        "created_at": "before",
    }
    assert "access-token" not in response.text and "refresh-token" not in response.text
    assert client.cookies.get(ACCESS_COOKIE) == "access-token"
    assert client.cookies.get(REFRESH_COOKIE) == "refresh-token"
    for cookie in response.headers.get_list("set-cookie"):
        assert (
            "HttpOnly" in cookie and "SameSite=lax" in cookie and "Path=/api" in cookie
        )
    assert response.headers["cache-control"] == "no-store"
    sent = state["calls"][0]
    assert sent.url.params["grant_type"] == "password"
    assert sent.headers["apikey"] == "sb_publishable_test"
    assert json.loads(sent.content)["email"] == "owner@example.com"
    assert client.get("/api/auth/me").json()["id"] == USER_ID


def test_signup_requires_email_confirmation_and_pkce(service):
    client, state = service
    response = client.post(
        "/api/auth/register",
        json={
            "name": " Food Lover ",
            "email": "owner@example.com",
            "password": PASSWORD,
        },
    )
    assert response.status_code == 201
    assert response.json() == {"user": None, "confirmation_required": True}
    assert not client.cookies.get(ACCESS_COOKIE)
    verifier = client.cookies.get(PKCE_COOKIE)
    sent = json.loads(state["calls"][0].content)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    assert (
        sent["code_challenge"] == challenge and sent["code_challenge_method"] == "s256"
    )
    assert sent["data"] == {"name": "Food Lover"}
    assert state["calls"][0].url.params["redirect_to"] == "http://127.0.0.1:5173/"


def test_signup_with_confirmation_disabled_and_callback(service):
    client, state = service
    state["handle"] = lambda request: httpx.Response(200, json=SESSION)
    response = client.post(
        "/api/auth/register",
        json={"name": "Test", "email": "owner@example.com", "password": PASSWORD},
    )
    assert response.json()["confirmation_required"] is False
    verifier = client.cookies.get(PKCE_COOKIE)
    assert (
        client.post("/api/auth/callback", json={"code": "one-use-code"}).json()["id"]
        == USER_ID
    )
    sent = json.loads(state["calls"][-1].content)
    assert sent == {"auth_code": "one-use-code", "code_verifier": verifier}
    assert client.cookies.get(PKCE_COOKIE) is None
    assert (
        client.post("/api/auth/callback", json={"code": "another-code"}).status_code
        == 400
    )


def test_expired_access_token_is_refreshed_before_database_access(service):
    client, state = service
    client.cookies.set(ACCESS_COOKIE, "expired", domain="testserver.local", path="/api")
    client.cookies.set(
        REFRESH_COOKIE, "refresh-token", domain="testserver.local", path="/api"
    )
    response = client.get("/api/foods")
    assert response.json() == []
    assert client.cookies.get(ACCESS_COOKIE) == "access-token"
    assert state["calls"][1].url.params["grant_type"] == "refresh_token"
    assert json.loads(state["calls"][1].content) == {"refresh_token": "refresh-token"}
    assert state["calls"][2].headers["Authorization"] == "Bearer access-token"


def test_forged_or_revoked_session_and_anonymous_data_access(service):
    client, state = service
    for path in ["/api/foods", "/api/submissions", f"/api/submissions/{SUBMISSION_ID}"]:
        assert client.get(path).status_code == 401
    assert not state["calls"]
    client.cookies.set(ACCESS_COOKIE, "forged", path="/api")
    assert client.get("/api/foods").status_code == 401
    assert len(state["calls"]) == 1
    client.cookies.set(REFRESH_COOKIE, "revoked", path="/api")
    state["handle"] = lambda request: httpx.Response(
        400, json={"error_code": "refresh_token_not_found"}
    )
    assert client.get("/api/auth/me").status_code == 401


def test_refresh_cookies_survive_route_errors_and_do_not_survive_logout(service):
    client, state = service
    client.cookies.set(ACCESS_COOKIE, "expired", domain="testserver.local", path="/api")
    client.cookies.set(
        REFRESH_COOKIE, "refresh-token", domain="testserver.local", path="/api"
    )
    assert client.get("/api/submissions/not-a-uuid").status_code == 404
    assert client.cookies.get(ACCESS_COOKIE) == "access-token"
    client.cookies.set(ACCESS_COOKIE, "expired", domain="testserver.local", path="/api")
    assert client.post("/api/auth/logout", json={}).status_code == 204
    assert not client.cookies.get(ACCESS_COOKIE) and not client.cookies.get(
        REFRESH_COOKIE
    )


def test_logout_revokes_supabase_session_and_clears_all_cookies(service):
    client, state = service
    login(client)
    assert client.post("/api/auth/logout", json={}).status_code == 204
    assert not client.cookies.get(ACCESS_COOKIE) and not client.cookies.get(
        REFRESH_COOKIE
    )
    assert state["calls"][-1].url.path == "/auth/v1/logout"
    assert state["calls"][-1].url.params["scope"] == "local"
    assert state["calls"][-1].headers["Authorization"] == "Bearer access-token"


def test_recovery_and_authenticated_password_update(service):
    client, state = service
    response = client.post("/api/auth/recover", json={"email": "owner@example.com"})
    assert (
        response.status_code == 200
        and "If an account exists" in response.json()["message"]
    )
    assert client.cookies.get(PKCE_COOKIE)
    assert (
        state["calls"][0].url.params["redirect_to"] == "http://127.0.0.1:5173/?reset=1"
    )
    assert (
        client.post("/api/auth/password", json={"password": PASSWORD}).status_code
        == 401
    )
    login(client)
    assert (
        client.post("/api/auth/password", json={"password": PASSWORD}).status_code
        == 200
    )
    assert state["calls"][-1].method == "PUT"
    assert state["calls"][-1].headers["Authorization"] == "Bearer access-token"


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": " "},
        {"email": "invalid"},
        {"password": "short"},
        {"password": "x" * 129},
    ],
)
def test_validation_never_echoes_password_or_calls_provider(service, overrides):
    client, state = service
    body = {
        "name": "Test",
        "email": "owner@example.com",
        "password": PASSWORD,
        **overrides,
    }
    response = client.post("/api/auth/register", json=body)
    assert response.status_code == 422 and body["password"] not in response.text
    assert not state["calls"]


def test_local_import_is_not_available_on_the_public_api(service):
    client, state = service
    assert (
        client.post(
            "/api/auth/register",
            json={
                "name": "Test",
                "email": "owner@example.com",
                "password": PASSWORD,
                "import_existing": True,
            },
        ).status_code
        == 422
    )
    assert client.get("/api/auth/setup").status_code == 404


def test_csrf_blocks_before_provider_and_secure_flags(service):
    client, state = service
    assert (
        client.post(
            "/api/auth/login", json={}, headers={"X-CraveLog-Request": ""}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/auth/login", json={}, headers={"Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )
    assert not state["calls"]
    app.state.supabase.settings = replace(
        app.state.supabase.settings, secure_cookies=True
    )
    assert all(
        "Secure" in cookie for cookie in login(client).headers.get_list("set-cookie")
    )


@pytest.mark.parametrize(
    "status,payload,expected",
    [
        (400, {"error_code": "invalid_credentials", "msg": PASSWORD}, 401),
        (400, {"error_code": "email_not_confirmed"}, 403),
        (429, {"msg": PASSWORD}, 429),
        (500, {"msg": PASSWORD}, 503),
    ],
)
def test_provider_failures_are_safe_and_actionable(service, status, payload, expected):
    client, state = service
    state["handle"] = lambda request: httpx.Response(status, json=payload)
    response = login(client)
    assert response.status_code == expected and PASSWORD not in response.text


def test_outages_do_not_turn_into_signed_out_sessions(service):
    client, state = service
    login(client)
    state["handle"] = lambda request: httpx.Response(503, text="private debug details")
    assert client.get("/api/auth/me").status_code == 503
    assert client.cookies.get(REFRESH_COOKIE) == "refresh-token"


def test_signup_email_limit_is_specific_and_preserves_supabase_retry_delay(service):
    client, state = service
    state["handle"] = lambda request: httpx.Response(
        429, json={"error_code": "over_email_send_rate_limit", "msg": PASSWORD},
        headers={"Retry-After": "3600"},
    )
    response = client.post('/api/auth/register', json={
        'name': 'Test User', 'email': 'test@example.com', 'password': PASSWORD,
    })
    assert response.status_code == 429
    assert response.json()['detail']['code'] == 'over_email_send_rate_limit'
    assert 'email limit' in response.json()['detail']['message']
    assert PASSWORD not in response.text
    assert response.headers['retry-after'] == '3600'
    assert len(state['calls']) == 1  # Do not retry an email-sending request automatically.


@pytest.mark.parametrize('retry_after', [None, 'not-a-delay', '-1'])
def test_unknown_rate_limit_does_not_invent_a_retry_delay(service, retry_after):
    client, state = service
    headers = {} if retry_after is None else {'Retry-After': retry_after}
    state['handle'] = lambda request: httpx.Response(429, text='private provider response', headers=headers)
    response = login(client)
    assert response.status_code == 429
    assert response.json()['detail']['code'] == 'rate_limited'
    assert 'retry-after' not in response.headers
    assert 'private provider response' not in response.text


def test_missing_configuration_fails_closed(service):
    client, state = service
    app.state.supabase.settings = Settings("", "", "http://127.0.0.1:5173", False)
    assert login(client).status_code == 503
    assert not state["calls"]


def test_vercel_forces_secure_cookies_and_rejects_http(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("CRAVELOG_SECURE_COOKIES", "0")
    assert Settings.from_env().secure_cookies is True
    for key in ["sb_secret_not-allowed", "sb_publishable_test"]:
        with pytest.raises(HTTPException):
            Settings(
                "http://127.0.0.1:54321", key, "https://cravelog.example", True
            ).require()
    with pytest.raises(HTTPException):
        Settings(
            "https://project.supabase.co",
            "sb_secret_private",
            "https://cravelog.example",
            True,
        ).require()


def test_repository_forwards_user_jwt_and_preserves_contracts(service):
    _, state = service
    repository = Repository(app.state.supabase, "verified-user-token")
    state["handle"] = lambda request: httpx.Response(
        200, json={"submission": {"id": SUBMISSION_ID}, "should_fetch": True}
    )
    assert repository.begin("https://www.instagram.com/p/abc/")[1] is True
    state["handle"] = lambda request: httpx.Response(200, json={"id": SUBMISSION_ID})
    repository.confirm(SUBMISSION_ID, [Candidate(id="candidate", restaurant="Cafe")])
    sent = json.loads(state["calls"][-1].content)
    assert sent["p_candidates"][0]["id"] == "candidate"
    assert all(
        call.headers["Authorization"] == "Bearer verified-user-token"
        for call in state["calls"]
    )
    assert all("owner_id" not in json.loads(call.content) for call in state["calls"])
    state["handle"] = lambda request: httpx.Response(
        400, json={"code": "CL404", "message": "private SQL"}
    )
    with pytest.raises(LookupError):
        repository.confirm(SUBMISSION_ID, [Candidate(id="candidate")])
    assert repository.get("invalid-uuid") is None


def test_vercel_logging_uses_console_without_creating_local_files(
    tmp_path, monkeypatch
):
    from backend.logging_config import application_logging

    monkeypatch.setenv("VERCEL", "1")
    directory = tmp_path / "must-not-be-created"
    monkeypatch.setenv("CRAVELOG_LOG_DIR", str(directory))
    with application_logging():
        pass
    assert not directory.exists()


def test_guest_processing_needs_no_session_or_database(service, monkeypatch):
    from backend import app as app_module

    client, state = service
    calls = []

    async def retrieve(url):
        calls.append(url)
        return CaptionResult("Restaurant: Guest Cafe\nToast — S$5", "", "public_page_json")

    monkeypatch.setattr(app_module, "retrieve_caption", retrieve)
    response = client.post('/api/guest/submissions', json={
        'url': 'https://www.instagram.com/p/guest123/?tracking=1',
    })
    assert response.status_code == 200
    item = response.json()
    assert item['status'] == 'review'
    assert item['candidates'][0]['restaurant'] == 'Guest Cafe'
    assert item['source_url'] == 'https://www.instagram.com/p/guest123/'
    assert item['created_at'] and item['id']
    assert calls == [item['source_url']]
    assert state['calls'] == []
    assert client.get('/api/submissions').status_code == 401
    assert client.get('/api/foods').status_code == 401
    assert client.post(f"/api/submissions/{item['id']}/confirm", json={
        'candidates': item['candidates'],
    }).status_code == 401


def test_guest_rejects_unsafe_urls_and_returns_retryable_failures(service, monkeypatch):
    from backend import app as app_module
    from backend.scraper import RetrievalError

    client, state = service
    calls = []

    async def retrieve(url):
        calls.append(url)
        raise RetrievalError('blocked', 'Instagram could not be read. Try again.')

    monkeypatch.setattr(app_module, 'retrieve_caption', retrieve)
    assert client.post('/api/guest/submissions', json={
        'url': 'https://instagram.com.evil.test/p/post/',
    }).status_code == 422
    assert not calls
    response = client.post('/api/guest/submissions', json={
        'url': 'https://www.instagram.com/p/guest123/', 'retry': True,
    })
    assert response.status_code == 200
    assert response.json()['status'] == 'failed'
    assert response.json()['error'] == 'Instagram could not be read. Try again.'
    assert state['calls'] == []
    assert client.post('/api/guest/submissions', json={
        'url': 'https://www.instagram.com/p/guest123/',
    }, headers={'X-CraveLog-Request': ''}).status_code == 403


def test_verified_session_reuses_user_lookup_but_keeps_database_jwt_and_rechecks_after_ttl(service):
    import time
    from backend.tests.test_session_cache import token

    client, state = service
    access = token(time.time() + 3600)
    ticks = [0]
    app.state.supabase.verified_users.clock = lambda: ticks[0]
    original = state['handle']

    def handle(request):
        if request.url.path == '/auth/v1/user':
            return httpx.Response(200, json=USER) if request.headers.get('Authorization') == f'Bearer {access}' else httpx.Response(401, json={'code': 'bad_jwt'})
        return original(request)

    state['handle'] = handle
    client.cookies.set(ACCESS_COOKIE, access, domain='testserver.local', path='/api')
    assert client.get('/api/auth/me').status_code == 200
    assert client.get('/api/auth/me').status_code == 200
    assert client.get('/api/foods').status_code == 200
    user_calls = lambda: [request for request in state['calls'] if request.url.path == '/auth/v1/user']
    assert len(user_calls()) == 1
    assert state['calls'][-1].headers['Authorization'] == f'Bearer {access}'
    ticks[0] = 31
    assert client.get('/api/auth/me').status_code == 200
    assert len(user_calls()) == 2
    # A different token cannot use this user's verification result.
    client.cookies.set(ACCESS_COOKIE, token(time.time() + 3600, 'another'), domain='testserver.local', path='/api')
    assert client.get('/api/auth/me').status_code == 401
    client.cookies.set(ACCESS_COOKIE, access, domain='testserver.local', path='/api')
    assert client.post('/api/auth/logout', json={}).status_code == 204
    assert app.state.supabase.verified_users.get(access) is None


def test_username_changes_are_rejected_without_updating_auth(service):
    client, state = service
    assert client.post('/api/auth/profile', json={'name': 'New name'}).status_code == 401
    login(client)
    for name in ['New name', USER['user_metadata']['name']]:
        result = client.post('/api/auth/profile', json={'name': name})
        assert result.status_code == 403
        assert 'permanent' in result.json()['detail']
    assert not any(call.method == 'PUT' and call.url.path == '/auth/v1/user' for call in state['calls'])
    assert client.get('/api/auth/me').json()['name'] == USER['user_metadata']['name']
    for body in [{'name': '   '}, {'name': 'x' * 81}, {'name': 'Valid', 'id': 'another-user'}, {'name': 'Valid', 'email': 'forged@example.com'}]:
        assert client.post('/api/auth/profile', json=body).status_code == 422


def test_favorites_require_an_authenticated_account(service):
    client, state = service
    assert client.post(f'/api/foods/{SUBMISSION_ID}/favorite', json={'favorite': True}).status_code == 401
    assert not state['calls']


@pytest.mark.parametrize('claims', [[], None, 'anon', 1, {'role': 'service_role'}])
def test_malformed_legacy_keys_fail_as_configuration_errors(claims):
    encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')
    settings = Settings('https://project.supabase.test', f'eyJhbGciOiJIUzI1NiJ9.{encoded}.signature', 'http://127.0.0.1:5173', False)
    with pytest.raises(HTTPException) as error:
        settings.require()
    assert error.value.status_code == 503


def test_default_logging_path_does_not_nest_logs_and_handlers_are_cleaned_up(tmp_path, monkeypatch):
    import logging
    from backend import logging_config

    monkeypatch.delenv('VERCEL', raising=False)
    monkeypatch.delenv('CRAVELOG_LOG_DIR', raising=False)
    directory = tmp_path / 'logs'
    monkeypatch.setattr(logging_config, '__file__', str(tmp_path / 'backend' / 'logging_config.py'))
    logger = logging.getLogger('backend')
    before = list(logger.handlers)
    with logging_config.application_logging():
        logger.info('Local logging test')
    assert 'Local logging test' in (directory / 'backend.log').read_text()
    assert not (directory / 'logs').exists()
    assert not (tmp_path / 'backend' / 'logs' / 'backend.log').exists()
    assert logger.handlers == before
