import json

import httpx
import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from backend.app import app
from backend.supabase.auth import current_user
from backend.supabase.supabase_client import Settings, Supabase

POST = '11111111-1111-4111-8111-111111111111'
FOOD = '22222222-2222-4222-8222-222222222222'
COMMENT = '33333333-3333-4333-8333-333333333333'
OWNER = '44444444-4444-4444-8444-444444444444'


@pytest.fixture
def forum(tmp_path, monkeypatch):
    monkeypatch.setenv('CRAVELOG_LOG_DIR', str(tmp_path / 'logs'))
    state = {'calls': [], 'feed': {'posts': [], 'has_more': False}, 'thread': None}
    def handle(request):
        name = request.url.path.rsplit('cravelog_forum_', 1)[-1]
        state['calls'].append((name, json.loads(request.content) if request.content else None, request.headers.get('authorization')))
        result = state[name]
        if callable(result):
            result = result(request)
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, content=json.dumps(result).encode(), headers={'content-type': 'application/json'})
    with TestClient(app, headers={'X-CraveLog-Request': '1'}) as client:
        app.state.supabase.http.close()
        app.state.supabase = Supabase(Settings('https://project.supabase.test', 'sb_publishable_test', 'http://127.0.0.1', False),
                                     httpx.Client(transport=httpx.MockTransport(handle)))
        try:
            yield client, state
        finally:
            app.dependency_overrides.pop(current_user, None)


def sign_in():
    def user(request: Request):
        request.state.access_token = 'verified-token'
        return {'id': OWNER, 'name': 'Food fan', 'email': 'private@example.com'}
    app.dependency_overrides[current_user] = user


def test_forum_can_be_browsed_without_sign_in(forum):
    client, state = forum
    assert client.get('/api/forum/posts?sort=top&q=brunch&offset=20').json() == {'posts': [], 'has_more': False}
    assert state['calls'] == [('feed', {'p_sort': 'top', 'p_query': 'brunch', 'p_offset': 20, 'p_limit': 20}, None)]
    assert client.get(f'/api/forum/posts/{POST}').status_code == 404
    assert client.get('/api/forum/posts?sort=invalid').status_code == 422
    assert client.get('/api/forum/posts?offset=-1').status_code == 422


def test_writing_and_voting_require_sign_in(forum):
    client, state = forum
    for path, body in [('/posts', {'title': 'My collection', 'food_ids': [FOOD]}),
                       (f'/posts/{POST}/comments', {'body': 'Looks good'}),
                       (f'/posts/{POST}/vote', {'value': 1}),
                       (f'/posts/{POST}/delete', {})]:
        assert client.post(f'/api/forum{path}', json=body).status_code == 401
    assert not state['calls']


def test_collection_publish_uses_ids_and_verified_session_not_client_snapshots(forum):
    client, state = forum
    sign_in()
    state['create'] = {'id': POST, 'title': 'Brunch finds'}
    response = client.post('/api/forum/posts', json={'title': '  Brunch finds  ', 'body': 'Try these', 'food_ids': [FOOD]})
    assert response.status_code == 201
    assert state['calls'][-1] == ('create', {'p_title': 'Brunch finds', 'p_body': 'Try these', 'p_food_ids': [FOOD]}, 'Bearer verified-token')
    for body in [
        {'title': 'Valid title', 'food_ids': []},
        {'title': 'Valid title', 'food_ids': [FOOD, FOOD]},
        {'title': '  ', 'food_ids': [FOOD]},
        {'title': 'Valid title', 'food_ids': [FOOD], 'author_id': OWNER},
        {'title': 'Valid title', 'food_ids': [FOOD], 'collection': [{'restaurant': 'forged'}]},
    ]:
        assert client.post('/api/forum/posts', json=body).status_code == 422


def test_comments_replies_vote_toggle_and_owner_delete(forum):
    client, state = forum
    sign_in()
    state.update(comment={'id': COMMENT}, vote={'id': POST, 'score': 1, 'my_vote': 1}, delete=True)
    assert client.post(f'/api/forum/posts/{POST}/comments', json={'body': '  Any favourites? ', 'parent_id': COMMENT}).status_code == 201
    assert state['calls'][-1][1] == {'p_post_id': POST, 'p_body': 'Any favourites?', 'p_parent_id': COMMENT}
    assert client.post(f'/api/forum/posts/{POST}/comments', json={'body': '   '}).status_code == 422
    for value in [-1, 0, 1]:
        assert client.post(f'/api/forum/posts/{POST}/vote', json={'value': value}).status_code == 200
    assert client.post(f'/api/forum/posts/{POST}/vote', json={'value': 2}).status_code == 422
    assert client.post(f'/api/forum/comments/{COMMENT}/delete', json={}).json() == {'deleted': True}
    state['delete'] = False
    assert client.post(f'/api/forum/posts/{POST}/delete', json={}).status_code == 404


def test_private_selection_errors_and_missing_schema_are_not_exposed(forum):
    client, state = forum
    sign_in()
    state['create'] = httpx.Response(400, json={'code': 'CL409', 'message': 'private SQL details'})
    result = client.post('/api/forum/posts', json={'title': 'Collection', 'food_ids': [FOOD]})
    assert result.status_code == 409 and 'private SQL' not in result.text
    state['feed'] = httpx.Response(500, json={'message': 'private SQL details'})
    result = client.get('/api/forum/posts')
    assert result.status_code == 503 and 'temporarily unavailable' in result.text
    assert 'private SQL' not in result.text
    assert client.post('/api/forum/posts', json={'title': 'Collection', 'food_ids': [FOOD]}, headers={'X-CraveLog-Request': ''}).status_code == 403


def test_save_food_uses_public_post_index_and_authenticated_user_only(forum):
    client, state = forum
    path = f'/api/forum/posts/{POST}/save'
    assert client.post(path, json={'food_index': 0}).status_code == 401
    sign_in()
    state['save'] = {'id': FOOD, 'restaurant': 'Public cafe', 'candidate_id': f'forum:{POST}:0'}
    result = client.post(path, json={'food_index': 0})
    assert result.status_code == 200
    assert state['calls'][-1] == ('save', {'p_post_id': POST, 'p_food_index': 0}, 'Bearer verified-token')
    for body in [{'food_index': -1}, {'food_index': 20}, {'food_index': 0, 'owner_id': OWNER}, {'food_index': 0, 'restaurant': 'forged'}]:
        assert client.post(path, json=body).status_code == 422
    state['save'] = httpx.Response(400, json={'code': 'CL404'})
    assert client.post(path, json={'food_index': 0}).status_code == 404


def test_post_edit_requires_author_session_and_accepts_only_post_text(forum):
    client, state = forum
    path = f'/api/forum/posts/{POST}/edit'
    assert client.post(path, json={'title': 'Updated title', 'body': 'Updated description'}).status_code == 401
    sign_in()
    state['edit'] = {'id': POST, 'title': 'Updated title', 'body': 'Updated description'}
    result = client.post(path, json={'title': '  Updated title  ', 'body': 'Updated description'})
    assert result.status_code == 200 and result.json()['title'] == 'Updated title'
    assert state['calls'][-1] == ('edit', {'p_post_id': POST, 'p_title': 'Updated title', 'p_body': 'Updated description'}, 'Bearer verified-token')
    for body in [{'title': '  '}, {'title': 'x' * 161}, {'title': 'Valid title', 'body': 'x' * 5001},
                 {'title': 'Valid title', 'author_id': OWNER}, {'title': 'Valid title', 'food_ids': [FOOD]},
                 {'title': 'Valid title', 'collection': []}]:
        assert client.post(path, json=body).status_code == 422
    state['edit'] = httpx.Response(400, json={'code': 'CL404'})
    assert client.post(path, json={'title': 'Other users post'}).status_code == 404


def test_signed_public_reads_skip_extra_auth_lookup(forum):
    from backend.supabase.auth import ACCESS_COOKIE
    client, state = forum
    client.cookies.set(ACCESS_COOKIE, 'signed-token', domain='testserver.local', path='/api')
    result = client.get('/api/forum/posts')
    assert result.status_code == 200
    assert len(state['calls']) == 1
    assert state['calls'][0][0] == 'feed'
    assert state['calls'][0][2] == 'Bearer signed-token'


def test_public_reads_refresh_only_when_database_rejects_the_token(forum):
    from backend.supabase.auth import ACCESS_COOKIE, REFRESH_COOKIE
    client, state = forum
    client.cookies.set(ACCESS_COOKIE, 'expired', domain='testserver.local', path='/api')
    client.cookies.set(REFRESH_COOKIE, 'refresh', domain='testserver.local', path='/api')
    state['feed'] = lambda request: httpx.Response(401, json={'code': 'PGRST301'}) if request.headers.get('authorization') == 'Bearer expired' else {'posts': [], 'has_more': False}
    state['/auth/v1/user'] = httpx.Response(401, json={'code': 'bad_jwt'})
    state['/auth/v1/token'] = {'access_token': 'renewed', 'refresh_token': 'rotated', 'user': {'id': OWNER, 'email': 'owner@example.com'}}
    result = client.get('/api/forum/posts')
    assert result.status_code == 200
    assert [call[0] for call in state['calls']] == ['feed', '/auth/v1/user', '/auth/v1/token', 'feed']
    assert state['calls'][-1][2] == 'Bearer renewed'
    assert client.cookies.get(ACCESS_COOKIE) == 'renewed'
    assert client.cookies.get(REFRESH_COOKIE) == 'rotated'


def test_public_reads_with_invalid_session_fall_back_to_anonymous(forum):
    from backend.supabase.auth import ACCESS_COOKIE
    client, state = forum
    client.cookies.set(ACCESS_COOKIE, 'invalid', domain='testserver.local', path='/api')
    state['feed'] = lambda request: httpx.Response(401, json={'code': 'PGRST301'}) if request.headers.get('authorization') else {'posts': [], 'has_more': False}
    state['/auth/v1/user'] = httpx.Response(401, json={'code': 'bad_jwt'})
    assert client.get('/api/forum/posts').status_code == 200
    assert state['calls'][-1][2] is None


def test_public_read_network_failure_does_not_retry_or_downgrade_session(forum):
    from backend.supabase.auth import ACCESS_COOKIE
    client, state = forum
    client.cookies.set(ACCESS_COOKIE, 'signed-token', domain='testserver.local', path='/api')
    state['feed'] = httpx.Response(503, json={'message': 'unavailable'})
    assert client.get('/api/forum/posts').status_code == 503
    assert len(state['calls']) == 1


def test_public_reads_restore_refresh_only_sessions(forum):
    from backend.supabase.auth import ACCESS_COOKIE, REFRESH_COOKIE
    client, state = forum
    client.cookies.set(REFRESH_COOKIE, 'refresh', domain='testserver.local', path='/api')
    state['/auth/v1/token'] = {'access_token': 'renewed', 'refresh_token': 'rotated', 'user': {'id': OWNER}}
    assert client.get('/api/forum/posts').status_code == 200
    assert [call[0] for call in state['calls']] == ['/auth/v1/token', 'feed']
    assert state['calls'][-1][2] == 'Bearer renewed'
    assert client.cookies.get(ACCESS_COOKIE) == 'renewed'


def test_public_read_auth_outage_is_not_treated_as_a_guest_session(forum):
    from backend.supabase.auth import ACCESS_COOKIE
    client, state = forum
    client.cookies.set(ACCESS_COOKIE, 'expired', domain='testserver.local', path='/api')
    state['feed'] = httpx.Response(401, json={'code': 'PGRST301'})
    state['/auth/v1/user'] = httpx.Response(503, json={'message': 'unavailable'})
    assert client.get('/api/forum/posts').status_code == 503
    assert [call[0] for call in state['calls']] == ['feed', '/auth/v1/user']


def test_vote_and_food_index_reject_boolean_and_string_coercion(forum):
    client, state = forum
    sign_in()
    for value in [True, False, '1', 1.0, None]:
        assert client.post(f'/api/forum/posts/{POST}/vote', json={'value': value}).status_code == 422
    for value in [True, False, '0', 0.0, None]:
        assert client.post(f'/api/forum/posts/{POST}/save', json={'food_index': value}).status_code == 422
    assert not state['calls']
