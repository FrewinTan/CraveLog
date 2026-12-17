import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PendingRequests } from '../src/lib/pendingRequests.ts';

test('concurrent reads share one request, then a later read can refresh', async () => {
  const requests = new PendingRequests();
  let calls = 0;
  let resolve!: (value: string) => void;
  const load = () => { calls++; return new Promise<string>((done) => { resolve = done; }); };
  const first = requests.read('/feed', load);
  const second = requests.read('/feed', load);
  assert.equal(first, second);
  assert.equal(calls, 1);
  resolve('posts');
  assert.equal(await first, 'posts');
  const third = requests.read('/feed', load);
  assert.notEqual(third, first);
  assert.equal(calls, 2);
  resolve('refreshed');
  assert.equal(await third, 'refreshed');
});

test('failures are not retained and request maps do not leak between viewers', async () => {
  const firstViewer = new PendingRequests();
  const secondViewer = new PendingRequests();
  const a = firstViewer.read('/feed', () => Promise.resolve('first viewer votes'));
  const b = secondViewer.read('/feed', () => Promise.resolve('second viewer votes'));
  assert.equal(await a, 'first viewer votes');
  assert.equal(await b, 'second viewer votes');
  await assert.rejects(firstViewer.read('/failed', () => Promise.reject(new Error('Offline'))), /Offline/);
  assert.equal(await firstViewer.read('/failed', () => Promise.resolve('Recovered')), 'Recovered');
});
