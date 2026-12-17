import { test } from 'node:test';
import assert from 'node:assert/strict';
import { VoteQueue } from '../src/lib/voting.ts';
import type { ForumPost } from '../src/lib/forum.ts';

const post = (id: string): ForumPost => ({ id, author_id: 'owner', author_name: 'Name', title: id, body: '',
  collection: [], score: 10, my_vote: 0, comment_count: 0, created_at: '' });
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
const tick = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

test('votes update immediately, coalesce rapid clicks, and keep posts independent', async () => {
  const first = deferred<ForumPost>();
  const second = deferred<ForumPost>();
  const calls: [string, number][] = [];
  const display = new Map<string, ForumPost>();
  let busy = new Set<string>();
  const queue = new VoteQueue((id, value) => {
    calls.push([id, value]);
    if (id === 'a') return calls.filter(([key]) => key === 'a').length === 1 ? first.promise : second.promise;
    return Promise.resolve({ ...post(id), my_vote: value, score: 10 + value });
  }, (value) => display.set(value.id, value), (error) => { throw error; }, (ids) => { busy = ids; });
  queue.choose(post('a'), 1);
  assert.equal(display.get('a')?.score, 11);
  queue.choose(post('a'), 1); // Remove the upvote before the save finishes.
  queue.choose(post('a'), -1); // Latest choice is downvote.
  assert.equal(display.get('a')?.my_vote, -1);
  assert.equal(display.get('a')?.score, 9);
  assert.deepEqual(calls, [['a', 1]]);
  queue.choose(post('b'), 1);
  assert.equal(display.get('b')?.score, 11);
  first.resolve({ ...post('a'), my_vote: 1, score: 11 });
  await tick();
  assert.deepEqual(calls, [['a', 1], ['b', 1], ['a', -1]]);
  assert.equal(display.get('a')?.score, 9); // Old response must not flicker back to upvote.
  second.resolve({ ...post('a'), my_vote: -1, score: 9 });
  await tick();
  assert.equal(display.get('a')?.my_vote, -1);
  assert.equal(busy.size, 0);
});

test('failed voting restores the last confirmed vote and permits a retry', async () => {
  const response = deferred<ForumPost>();
  const display: ForumPost[] = [];
  const errors: unknown[] = [];
  let attempts = 0;
  const queue = new VoteQueue(() => ++attempts === 1 ? response.promise : Promise.resolve({ ...post('a'), my_vote: -1, score: 9 }), (value) => display.push(value), (error) => errors.push(error), () => {});
  queue.choose(post('a'), 1);
  response.reject(new Error('Connection failed'));
  await tick();
  assert.equal(display.at(-1)?.my_vote, 0);
  assert.equal(display.at(-1)?.score, 10);
  assert.equal(errors.length, 1);
  queue.choose(post('a'), -1);
  assert.equal(display.at(-1)?.score, 9);
  await tick();
  assert.equal(display.at(-1)?.my_vote, -1);
  assert.equal(errors.length, 1);
});


test('a background post read cannot erase an in-flight vote selection', async () => {
  const response = deferred<ForumPost>();
  const queue = new VoteQueue(() => response.promise, () => {}, () => {}, () => {});
  queue.choose(post('a'), 1);
  const serverRead = { ...post('a'), score: 12 };
  const visible = queue.withPendingVote(serverRead);
  assert.equal(visible.my_vote, 1);
  assert.equal(visible.score, 13);
  assert.equal(serverRead.my_vote, 0);
  response.resolve({ ...serverRead, my_vote: 1, score: 13 });
  await tick();
  assert.equal(queue.withPendingVote(serverRead), serverRead);
});
