import asyncio
import json
import socket
import httpx
import pytest
from fastapi.testclient import TestClient
from fastapi import Request
from backend import app as app_module
from backend.app import app
from backend.extraction import extract_caption
from backend.supabase.supabase_client import Settings, Supabase
from backend.supabase.auth import current_user
from backend.scraper import (
    CaptionResult,
    RetrievalError,
    canonicalize_url,
    parse_caption,
    retrieve_caption,
)

URL = "https://www.instagram.com/reel/DegWc-Kyccx/"
CAPTION = "📍MSCHV\n284 Lavender St., Singapore 338802\n\nOther Must-Haves:\n- Mac & MF Cheese\n- S.N.V. Fries"


def html(caption, code="DegWc-Kyccx"):
    return (
        '<link rel="canonical" href="'
        + URL
        + '"><script type="application/json">'
        + json.dumps({"shortcode": code, "caption": {"text": caption}})
        + "</script>"
    )


SUBMISSION_ID = "22222222-2222-4222-8222-222222222222"
RETRY_SUBMISSION_ID = "55555555-5555-4555-8555-555555555555"


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("CRAVELOG_LOG_DIR", str(tmp_path / "logs"))
    state = {"calls": []}

    def handle(request):
        assert request.headers["Authorization"] == "Bearer verified-test-token"
        name = request.url.path.rsplit("cravelog_", 1)[-1]
        body = json.loads(request.content)
        state["calls"].append((name, body))
        result = state[name]
        if callable(result):
            result = result(body)
        if result is None:
            return httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"})
        return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

    def signed_user(request: Request):
        request.state.access_token = "verified-test-token"
        return {"id": "test-owner", "email": "test@example.com", "name": "Test User", "created_at": "before"}

    with TestClient(app, headers={"X-CraveLog-Request": "1"}) as client:
        app.state.supabase.http.close()
        app.state.supabase = Supabase(
            Settings("https://project.supabase.test", "sb_publishable_test", "http://127.0.0.1:5173", False),
            httpx.Client(transport=httpx.MockTransport(handle)),
        )
        app.dependency_overrides[current_user] = signed_user
        try:
            yield client, state
        finally:
            app.dependency_overrides.pop(current_user, None)


def fetching(sid=SUBMISSION_ID):
    return {"id": sid, "source_url": URL, "status": "fetching", "caption": None,
            "candidates": [], "error": None}


def ready_response(body):
    return {**fetching(body["p_id"]), "status": "review", "caption": body["p_caption"], "candidates": body["p_candidates"]}


def test_realistic_reel_caption_metadata():
    from html import escape

    page = (
        '<link rel="canonical" href="'
        + URL
        + '"><meta property="og:description" content="'
        + escape(
            '4672 likes, 43 comments - ericnyker on October 14, 2026: "'
            + CAPTION
            + '". ',
            quote=True,
        )
        + '">'
    )
    result = parse_caption(page, URL)
    assert result.caption == CAPTION
    assert result.method == "public_caption_metadata"
    candidate = extract_caption(result.caption)[0]
    assert candidate.restaurant == "MSCHV"
    assert candidate.location == "284 Lavender St., Singapore 338802"
    assert [d.name for d in candidate.dishes] == ["Mac & MF Cheese", "S.N.V. Fries"]
    assert candidate.cuisine is None
    assert all(d.price is None for d in candidate.dishes)


def test_source_bound_json_and_unrelated_captions():
    assert parse_caption(html(CAPTION), URL).caption == CAPTION
    with pytest.raises(RetrievalError):
        parse_caption(html("Unrelated recommendation", code="different"), URL)
    with pytest.raises(RetrievalError):
        parse_caption(
            '<script type="application/json">{"caption":"Unbound text"}</script>', URL
        )
    with pytest.raises(RetrievalError):
        parse_caption(
            '<link rel="canonical" href="https://www.instagram.com/accounts/login/"><p>Log in</p>',
            URL,
        )
    with pytest.raises(RetrievalError):
        parse_caption('<script type="application/json">broken</script>', URL)


def test_canonical_urls():
    assert canonicalize_url(URL + "?utm_source=test") == URL
    assert (
        canonicalize_url(" https://instagram.com/p/abc_-/ ")
        == "https://www.instagram.com/p/abc_-/"
    )
    for value in [
        "http://instagram.com/p/abc/",
        "https://instagram.com.evil.test/p/abc/",
        "https://instagram.com:443/p/abc/",
        "https://user@instagram.com/p/abc/",
        "https://127.0.0.1/p/abc/",
        "https://www.instagram.com/stories/abc/",
    ]:
        with pytest.raises(RetrievalError):
            canonicalize_url(value)


def test_multiple_restaurants_item_prices_and_unknown_currency():
    cs = extract_caption(
        "Restaurant: Alpha\nAddress: 1 Food Road\nCuisine: Thai\nNoodles — S$12.90\nRestaurant: Beta\nCurry — $9.50"
    )
    assert len(cs) == 2
    assert cs[0].restaurant == "Alpha" and cs[1].restaurant == "Beta"
    assert cs[0].dishes[0].currency == "SGD"
    assert cs[1].dishes[0].currency is None
    assert str(cs[0].dishes[0].price) == "12.90"
    assert cs[0].evidence["restaurant"] == "Restaurant: Alpha"
    assert not extract_caption("Prices from S$10\nSave $5")[0].dishes
    assert extract_caption("Address: A\nAddress: B")[0].location is None


def test_submission_review_and_confirmation_use_supabase(pipeline, monkeypatch):
    client, upstream = pipeline
    calls = []

    async def retrieve(url):
        calls.append(url)
        return CaptionResult(CAPTION, html(CAPTION), "public_page_json")

    monkeypatch.setattr(app_module, "retrieve_caption", retrieve)
    upstream.update(begin={"submission": fetching(), "should_fetch": True}, ready=ready_response, foods=[])
    response = client.post("/api/submissions", json={"url": URL + "?tracking=1"})
    assert response.status_code == 202
    first = response.json()
    assert first["status"] == "fetching" and first["caption"] is None
    assert calls == []  # Extraction now belongs to the Kafka consumer.
    assert upstream["calls"][0] == ("begin", {"p_url": URL, "p_retry": False})
    assert not any(name == 'ready' for name, _ in upstream['calls'])
    # Simulate the durable worker outcome returned by the database read API.
    first = {**fetching(), 'status': 'review', 'caption': CAPTION,
             'candidates': [c.model_dump(mode='json') for c in extract_caption(CAPTION)]}
    upstream['get'] = first
    assert client.get(f'/api/submissions/{SUBMISSION_ID}').json() == first
    upstream["begin"] = {"submission": first, "should_fetch": False}
    for url in (URL, URL.replace("/reel/", "/p/")):
        assert client.post("/api/submissions", json={"url": url}).json()["id"] == SUBMISSION_ID
    assert calls == []

    candidates = first["candidates"]
    candidates[0]["restaurant"] = "MSCHV (reviewed)"
    upstream["confirm"] = {**first, "status": "saved"}
    response = client.post(f"/api/submissions/{SUBMISSION_ID}/confirm", json={"candidates": candidates})
    assert response.status_code == 200 and response.json()["status"] == "saved"
    name, sent = upstream["calls"][-1]
    assert name == "confirm" and sent["p_id"] == SUBMISSION_ID
    assert sent["p_candidates"][0]["restaurant"] == "MSCHV (reviewed)"
    upstream["foods"] = [{**candidates[0], "source_url": URL}]
    assert client.get("/api/foods").json()[0]["restaurant"] == "MSCHV (reviewed)"


def test_failure_retry_and_input_validation(pipeline, monkeypatch):
    client, upstream = pipeline
    failed = {**fetching(), "status": "failed", "error_code": "rate_limited", "error": "Wait before retrying."}
    upstream.update(begin={"submission": fetching(), "should_fetch": True}, fail=failed, foods=[])

    upstream['begin'] = {'submission': failed, 'should_fetch': False}
    assert client.post('/api/submissions', json={'url': URL}).json()['status'] == 'failed'
    upstream['begin'] = {'submission': fetching(RETRY_SUBMISSION_ID), 'should_fetch': True}
    upstream['delivery_result'] = lambda body: {**fetching(RETRY_SUBMISSION_ID), 'delivery_recorded': True}
    retried = client.post('/api/submissions', json={'url': URL, 'retry': True, 'retry_of': SUBMISSION_ID}).json()
    assert retried['id'] == RETRY_SUBMISSION_ID and retried['status'] == 'fetching'
    assert ('begin', {'p_url': URL, 'p_retry': True, 'p_retry_of': SUBMISSION_ID}) in upstream['calls']
    retried['candidates'] = [c.model_dump(mode='json') for c in extract_caption(CAPTION)]

    upstream["confirm"] = httpx.Response(400, json={"code": "CL409"})
    bad = retried["candidates"]
    bad[0]["restaurant"] = ""
    assert client.post(f"/api/submissions/{SUBMISSION_ID}/confirm", json={"candidates": bad}).status_code == 409
    assert client.post(f"/api/submissions/{SUBMISSION_ID}/confirm", json={"candidates": []}).status_code == 422
    assert client.post("/api/submissions", json={"url": "https://localhost/p/abc/"}).status_code == 422
    assert client.get("/api/submissions/missing").status_code == 404


def test_submit_returns_after_database_save_without_kafka_or_extraction(pipeline, monkeypatch):
    client, upstream = pipeline
    upstream['begin'] = {'submission': {**fetching(), 'processing_stage': 'queued'}, 'should_fetch': True}
    async def forbidden(url):
        raise AssertionError('Queued API request performed extraction')
    monkeypatch.setattr(app_module, 'retrieve_caption', forbidden)
    response = client.post('/api/submissions', json={'url': URL})
    assert response.status_code == 202
    assert response.json()['processing_stage'] == 'queued'
    assert [name for name, _ in upstream['calls']] == ['begin']


def test_polled_delivery_failure_and_new_user_retry(pipeline):
    client, upstream = pipeline
    upstream['begin'] = {'submission': fetching(), 'should_fetch': True}
    assert client.post('/api/submissions', json={'url': URL}).status_code == 202
    upstream['get'] = {**fetching(), 'status': 'failed', 'error_code': 'delivery_timeout', 'error': 'Retry sending.'}
    assert client.get(f'/api/submissions/{SUBMISSION_ID}').json()['error_code'] == 'delivery_timeout'
    upstream['begin'] = {'submission': fetching(RETRY_SUBMISSION_ID), 'should_fetch': True}
    response = client.post('/api/submissions', json={'url': URL, 'retry': True, 'retry_of': SUBMISSION_ID})
    assert response.status_code == 202
    assert response.json()['id'] == RETRY_SUBMISSION_ID
    assert upstream['calls'][-1] == ('begin', {'p_url': URL, 'p_retry': True, 'p_retry_of': SUBMISSION_ID})


@pytest.mark.parametrize(
    "status,headers,content,code",
    [
        (429, {}, b"", "rate_limited"),
        (302, {"location": "http://127.0.0.1"}, b"", "post_unavailable"),
        (200, {"content-type": "application/json"}, b"{}", "unexpected_response"),
        (
            200,
            {"content-type": "text/html"},
            b"x" * (2 * 1024 * 1024 + 1),
            "response_too_large",
        ),
    ],
)
def test_network_failure_contracts(monkeypatch, status, headers, content, code):
    import backend.scraper as scraper

    real_client = httpx.AsyncClient
    requests = []

    def handle(request):
        requests.append(request)
        return httpx.Response(status, headers=headers, content=content)

    monkeypatch.setattr(
        scraper.httpx,
        "AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handle), **kwargs),
    )
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("157.240.1.1", 443))
        ],
    )
    with pytest.raises(RetrievalError) as exc:
        asyncio.run(retrieve_caption(URL))
    assert exc.value.code == code
    assert len(requests) == 1


def test_edit_food_saves_validated_fields(pipeline):
    client, state = pipeline
    candidate = {"id": "c1", "restaurant": "Edited Cafe", "location": None, "cuisine": None,
                 "dishes": [{"name": "Tea", "price": "4.50", "currency": "SGD", "evidence": ""}], "evidence": {}}
    state["edit_food"] = {"id": SUBMISSION_ID, **candidate}
    response = client.post(f"/api/foods/{SUBMISSION_ID}/edit", json={"candidate": candidate})
    assert response.status_code == 200
    assert state["calls"][-1] == ("edit_food", {"p_id": SUBMISSION_ID, "p_candidate": candidate})
    assert client.post("/api/foods/invalid/edit", json={"candidate": candidate}).status_code == 404
    assert client.post(f"/api/foods/{SUBMISSION_ID}/edit", json={"candidate": {**candidate, "owner_id": "forged"}}).status_code == 422
    assert client.post(f"/api/foods/{SUBMISSION_ID}/edit", json={"candidate": {**candidate, "dishes": [{"name": "Tea", "price": "-1"}]}}).status_code == 422


def test_favorite_food_sets_explicit_private_flag(pipeline):
    client, state = pipeline
    for favorite in [True, False]:
        state['favorite_food'] = {'id': SUBMISSION_ID, 'favorite': favorite}
        result = client.post(f'/api/foods/{SUBMISSION_ID}/favorite', json={'favorite': favorite})
        assert result.status_code == 200 and result.json()['favorite'] is favorite
        assert state['calls'][-1] == ('favorite_food', {'p_id': SUBMISSION_ID, 'p_favorite': favorite})
    for body in [{'favorite': None}, {'favorite': 'true'}, {'favorite': 1}, {'favorite': True, 'owner_id': 'forged'}]:
        assert client.post(f'/api/foods/{SUBMISSION_ID}/favorite', json=body).status_code == 422
    assert client.post('/api/foods/invalid/favorite', json={'favorite': True}).status_code == 404
    state['favorite_food'] = httpx.Response(400, json={'code': 'CL404'})
    assert client.post(f'/api/foods/{SUBMISSION_ID}/favorite', json={'favorite': True}).status_code == 404


def test_oversized_prices_do_not_fail_other_extraction_details():
    candidates = extract_caption('Restaurant: Cafe\nLuxury toast — SGD 1000001\nSoup — SGD 8.50\nBoundary — SGD 1000000')
    assert candidates[0].restaurant == 'Cafe'
    assert [dish.name for dish in candidates[0].dishes] == ['Soup', 'Boundary']
    assert str(candidates[0].dishes[0].price) == '8.50'


def test_submission_rejects_ambiguous_retry_and_unknown_fields_before_database_access(pipeline):
    client, state = pipeline
    for body in [
        {'url': URL, 'retry': 'false'}, {'url': URL, 'retry': 1},
        {'url': URL, 'owner_id': 'forged'},
    ]:
        assert client.post('/api/submissions', json=body).status_code == 422
        assert client.post('/api/guest/submissions', json=body).status_code == 422
    assert client.post(f'/api/submissions/{SUBMISSION_ID}/confirm', json={
        'candidates': [{'id': 'candidate', 'restaurant': 'Cafe'}], 'owner_id': 'forged',
    }).status_code == 422
    assert not state['calls']


def test_analytics_returns_only_authenticated_user_scoped_rpc(pipeline):
    client, state = pipeline
    state['analytics'] = {'pending': True, 'updated_at': None, 'summary': {'saved_foods': 0}}
    assert client.get('/api/analytics').json() == state['analytics']
    assert state['calls'] == [('analytics', {})]
