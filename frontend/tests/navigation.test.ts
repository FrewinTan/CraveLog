import { test } from 'node:test';
import assert from 'node:assert/strict';
import { viewFromHash } from '../src/lib/navigation.ts';

test('Insights has a direct route and browser navigation leaves other linked pages correctly', () => {
  assert.equal(viewFromHash('#/insights'), 'insights');
  assert.equal(viewFromHash('#/insights', 'food'), 'insights');
  assert.equal(viewFromHash('#/forum/posts/post', 'insights'), 'forum');
  assert.equal(viewFromHash('#/settings', 'insights'), 'settings');
  assert.equal(viewFromHash('', 'insights'), 'new');
});

test('unlinked My Food navigation remains selected without taking over account callbacks', () => {
  assert.equal(viewFromHash('', 'food'), 'food');
  assert.equal(viewFromHash('#access_token=callback', 'new'), 'new');
  assert.equal(viewFromHash('#/unknown'), 'new');
});
