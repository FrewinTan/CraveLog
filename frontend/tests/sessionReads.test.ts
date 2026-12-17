import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SessionReads } from '../src/lib/sessionReads.ts';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

test('simultaneous session checks share a request and later checks can revalidate', async () => {
  const reads = new SessionReads<string>();
  const response = deferred<string>();
  let calls = 0;
  const load = () => { calls++; return response.promise; };
  const first = reads.read(load);
  const second = reads.read(load);
  assert.equal(calls, 1);
  response.resolve('alice');
  assert.deepEqual(await first, { current: true, value: 'alice' });
  assert.deepEqual(await second, { current: true, value: 'alice' });
  await reads.read(load);
  assert.equal(calls, 2);
});

test('a late check cannot undo login or logout or clear a newer check', async () => {
  const reads = new SessionReads<string>();
  const beforeLogin = deferred<string>();
  const stale = reads.read(() => beforeLogin.promise);
  reads.invalidate();
  const afterLogin = deferred<string>();
  const current = reads.read(() => afterLogin.promise);
  beforeLogin.reject(new Error('old session expired'));
  assert.equal((await stale).current, false);
  const shared = reads.read(() => { throw new Error('New request should still be pending'); });
  afterLogin.resolve('new account');
  assert.deepEqual(await current, { current: true, value: 'new account' });
  assert.equal((await shared).current, true);
  const beforeLogout = deferred<string>();
  const oldUser = reads.read(() => beforeLogout.promise);
  reads.invalidate();
  beforeLogout.resolve('old account');
  assert.equal((await oldUser).current, false);
});
