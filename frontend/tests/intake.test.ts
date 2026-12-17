import { test } from 'node:test';
import assert from 'node:assert/strict';
import { canonicalizePostUrl } from '../src/lib/intake.ts';
test('canonical URL strips tracking and normalizes the host', () => {
  assert.equal(
    canonicalizePostUrl(
      ' https://instagram.com/p/AbC_123-/?igsh=tracking#caption '
    ),
    'https://www.instagram.com/p/AbC_123-/'
  );
});
test('Reel captions use the same flow without processing video', () => {
  assert.equal(
    canonicalizePostUrl(
      'https://www.instagram.com/reel/DegWc-Kyccx/?utm_source=ig_web_copy_link'
    ),
    'https://www.instagram.com/reel/DegWc-Kyccx/'
  );
});
test('rejects spoofed hosts, credentials, ports, insecure links and non-posts', () => {
  for (const url of [
    'https://instagram.com.evil.test/p/abc/',
    'https://evil.test/p/abc/',
    'https://user@instagram.com/p/abc/',
    'https://instagram.com:8080/p/abc/',
    'http://instagram.com/p/abc/',
    'https://instagram.com/name/',
    'https://instagram.com/stories/abc/',
    'invalid',
  ])
    assert.throws(() => canonicalizePostUrl(url));
});
