import { test } from 'node:test';
import assert from 'node:assert/strict';
import { FavoriteQueue } from '../src/lib/favorites.ts';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const tick = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

test('star clicks update immediately and coalesce to the last choice for each food', async () => {
  const response = deferred<boolean>();
  const calls: [string, boolean][] = [];
  const visible = new Map<string, boolean>();
  let busy = new Set<string>();
  const queue = new FavoriteQueue((id, favorite) => {
    calls.push([id, favorite]);
    return id === 'a' ? response.promise : Promise.resolve(favorite);
  }, (id, favorite) => visible.set(id, favorite), (error) => { throw error; }, (ids) => { busy = ids; });
  queue.toggle('a', false);
  assert.equal(visible.get('a'), true);
  queue.toggle('a', true);
  assert.equal(queue.pendingValue('a'), false); // False is a pending choice, not a missing value.
  queue.toggle('a', false);
  queue.toggle('b', false);
  assert.deepEqual(calls, [['a', true], ['b', true]]);
  response.resolve(true);
  await tick();
  assert.equal(visible.get('a'), true);
  assert.equal(visible.get('b'), true);
  assert.equal(busy.size, 0);
});

test('a changed choice is sent after acknowledgement and errors restore the last confirmed favourite', async () => {
  const first = deferred<boolean>();
  const second = deferred<boolean>();
  const calls: boolean[] = [];
  const visible: boolean[] = [];
  const errors: unknown[] = [];
  const queue = new FavoriteQueue((_id, favorite) => {
    calls.push(favorite);
    return calls.length === 1 ? first.promise : calls.length === 2 ? second.promise : Promise.resolve(favorite);
  }, (_id, favorite) => visible.push(favorite), (error) => errors.push(error), () => {});
  queue.toggle('a', false);
  queue.toggle('a', true);
  first.resolve(true);
  await tick();
  assert.deepEqual(calls, [true, false]);
  assert.equal(visible.at(-1), false);
  second.reject(new Error('Connection failed'));
  await tick();
  assert.equal(visible.at(-1), true);
  assert.equal(errors.length, 1);
  assert.equal(queue.pendingValue('a'), undefined);
  queue.toggle('a', true);
  await tick();
  assert.equal(visible.at(-1), false);
});

test('a stale read cannot erase an acknowledged star, but a new read can reflect another device', async () => {
  const response = deferred<boolean>();
  const queue = new FavoriteQueue(() => response.promise, () => {}, () => {}, () => {});
  const staleRead = queue.readVersion();
  queue.toggle('a', false);
  response.resolve(true);
  await tick();
  assert.equal(queue.pendingValue('a'), undefined);
  assert.equal(queue.reconcile({ id: 'a', favorite: false }, staleRead).favorite, true);
  assert.equal(queue.reconcile({ id: 'b', favorite: false }, staleRead).favorite, false);
  assert.equal(queue.reconcile({ id: 'a', favorite: false }, queue.readVersion()).favorite, false);
});

test('a stale read cannot erase a failed-save rollback or a pending unstar', async () => {
  const response = deferred<boolean>();
  const queue = new FavoriteQueue(() => response.promise, () => {}, () => {}, () => {});
  queue.toggle('a', true);
  const staleRead = queue.readVersion();
  assert.equal(queue.reconcile({ id: 'a', favorite: true }, staleRead).favorite, false);
  response.reject(new Error('offline'));
  await tick();
  assert.equal(queue.reconcile({ id: 'a', favorite: false }, staleRead).favorite, true);
});
