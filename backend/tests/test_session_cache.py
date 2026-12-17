import base64
import json

from backend.supabase.session_cache import VerifiedUsers


def token(exp, identity='first'):
    # Test fixtures only; the cache must only be primed AFTER Auth verification.
    payload = base64.urlsafe_b64encode(json.dumps({'exp': exp, 'sub': identity}).encode()).decode().rstrip('=')
    return f'header.{payload}.signature'


def test_cache_is_bounded_and_expires_without_extending_token_lifetime():
    now = [0]
    cache = VerifiedUsers(clock=lambda: now[0], wall_clock=lambda: 1000 + now[0], capacity=2)
    first, second, third = token(2000), token(1005, 'second'), token(2000, 'third')
    assert cache.get(first) is None
    cache.put(first, {'id': 'first'})
    cache.put(second, {'id': 'second'})
    now[0] = 6
    assert cache.get(second) is None  # JWT expires sooner than the cache TTL.
    assert cache.get(first) == {'id': 'first'}
    cache.put(second, {'id': 'expired'})
    assert cache.get(second) is None
    cache.put(third, {'id': 'third'})
    cache.put(token(2000, 'fourth'), {'id': 'fourth'})
    assert cache.get(first) is None  # Evicted, rather than unbounded growth.
    now[0] = 37
    assert cache.get(third) is None


def test_invalid_expiries_and_tokens_are_not_cached():
    cache = VerifiedUsers(wall_clock=lambda: 1000)
    for value in ['opaque', 'a.bad.c', token(None), token(True), token('2000'), token(float('inf')), token(999)]:
        cache.put(value, {'id': 'user'})
        assert cache.get(value) is None
    valid = token(2000)
    cache.put(valid, {'id': 'user'})
    cache.discard(valid)
    assert cache.get(valid) is None
