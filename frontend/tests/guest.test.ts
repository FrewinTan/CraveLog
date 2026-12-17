import { test } from 'node:test';
import assert from 'node:assert/strict';
import { confirmGuest, readGuestNotebook, writeGuestNotebook } from '../src/lib/guest.ts';
import type { Submission } from '../src/lib/api.ts';

const submission: Submission = {
  id: 'guest-post', source_url: 'https://www.instagram.com/p/test/', status: 'review',
  caption: 'Restaurant: Cafe', error: null, created_at: '2026-11-29', retrieval_method: 'public_page_json',
  candidates: [{ id: 'candidate', restaurant: 'Cafe', cuisine: null, location: null, dishes: [], evidence: {} }],
};

test('guest review saves edited options and replaces earlier saved options for the same post', () => {
  const first = confirmGuest(submission, submission.candidates, []);
  assert.equal(first.saved.status, 'saved');
  assert.equal(first.foods[0].source_url, submission.source_url);
  const edits = [{ ...submission.candidates[0], restaurant: 'Corrected Cafe' }];
  const second = confirmGuest(submission, edits, first.foods);
  assert.equal(second.foods.length, 1);
  assert.equal(second.foods[0].restaurant, 'Corrected Cafe');
  assert.equal(submission.status, 'review');
  assert.equal(submission.candidates[0].restaurant, 'Cafe');
});

test('guest notebook round trips through browser storage and tolerates corrupt or blocked storage', () => {
  let value: string | null = null;
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem() { return value; }, setItem(_key: string, data: string) { value = data; },
  } });
  try {
    assert.deepEqual(readGuestNotebook(), { submissions: [], foods: [] });
    const saved = confirmGuest(submission, submission.candidates, []).foods[0];
    const data = { submissions: [submission], foods: [{ ...saved, favorite: true }] };
    assert.equal(writeGuestNotebook(data), true);
    assert.deepEqual(readGuestNotebook(), data);
    value = '{broken';
    assert.deepEqual(readGuestNotebook(), { submissions: [], foods: [] });
    Object.defineProperty(globalThis, 'localStorage', { configurable: true, get() { throw new Error('Blocked'); } });
    assert.deepEqual(readGuestNotebook(), { submissions: [], foods: [] });
    assert.equal(writeGuestNotebook(data), false);
  } finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else Reflect.deleteProperty(globalThis, 'localStorage');
  }
});

test('guest storage recovers valid entries when one record has malformed nested data', () => {
  const valid = confirmGuest(submission, submission.candidates, []).foods[0];
  const data = { submissions: [submission, null, { ...submission, candidates: [null] }, { ...submission, status: { toString: 3 } }],
    foods: [valid, null, { ...valid, dishes: null }, { ...valid, dishes: [{ name: null }] }, { ...valid, favorite: 'yes' }] };
  const previous = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem() { return JSON.stringify(data); },
  } });
  try { assert.deepEqual(readGuestNotebook(), { submissions: [submission], foods: [valid] }); }
  finally {
    if (previous) Object.defineProperty(globalThis, 'localStorage', previous);
    else Reflect.deleteProperty(globalThis, 'localStorage');
  }
});

test('re-reviewing guest food retains its favourite and original save time', () => {
  const first = confirmGuest(submission, submission.candidates, []);
  const starred = { ...first.foods[0], favorite: true, saved_at: '2026-01-01T00:00:00Z' };
  const result = confirmGuest(submission, [{ ...submission.candidates[0], restaurant: 'Edited' }], [starred]);
  assert.equal(result.foods[0].favorite, true);
  assert.equal(result.foods[0].saved_at, starred.saved_at);
  assert.equal(result.foods[0].restaurant, 'Edited');
});
