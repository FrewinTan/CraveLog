import { test } from 'node:test';
import assert from 'node:assert/strict';
import { forumPostId, forumShareLinks, threadComments, visibleThreadComments } from '../src/lib/forum.ts';
import type { ForumComment } from '../src/lib/forum.ts';

function comment(id: string, parent_id: string | null = null): ForumComment {
  return { id, parent_id, post_id: 'post', body: id, author_id: 'owner', author_name: 'Fan', created_at: '', is_deleted: false };
}

test('discussion links support deep linking without accepting arbitrary paths', () => {
  const id = '11111111-1111-4111-8111-111111111111';
  assert.equal(forumPostId(`#/forum/posts/${id}`), id);
  assert.equal(forumPostId('#/forum'), null);
  assert.equal(forumPostId('#/forum/posts/javascript:alert(1)'), null);
});

test('replies stay under their parents including deleted comment placeholders', () => {
  const root = { ...comment('root'), is_deleted: true };
  const ordered = threadComments([root, comment('other'), comment('reply', 'root'), comment('nested', 'reply')]);
  assert.deepEqual(ordered.map(({ comment, depth }) => [comment.id, depth]), [['root', 0], ['reply', 1], ['nested', 2], ['other', 0]]);
});

test('unloaded parents and malformed cycles do not lose comments or loop forever', () => {
  const ordered = threadComments([comment('orphan', 'unloaded'), comment('a', 'b'), comment('b', 'a')]);
  assert.equal(ordered.length, 3);
  assert.equal(new Set(ordered.map(({ comment }) => comment.id)).size, 3);
});


test('share destinations preserve the post hash and encode titles without adding extra parameters', () => {
  const url = 'https://cravelog.example/#/forum/posts/11111111-1111-4111-8111-111111111111';
  const title = 'Tea & toast? #brunch ☕';
  const links = forumShareLinks(url, title);
  const whatsapp = new URL(links.whatsapp);
  assert.equal(whatsapp.origin, 'https://wa.me');
  assert.equal(whatsapp.searchParams.get('text'), `${title}\n${url}`);
  const telegram = new URL(links.telegram);
  assert.equal(telegram.origin, 'https://t.me');
  assert.equal(telegram.searchParams.get('url'), url);
  assert.equal(telegram.searchParams.get('text'), title);
  assert.equal([...telegram.searchParams].length, 2);
  const email = new URL(links.email);
  assert.equal(email.searchParams.get('subject'), title);
  assert.equal(email.searchParams.get('body'), `${title}\n${url}`);
});


test('comment search preserves ancestors and sorting keeps replies in their thread', () => {
  const root = { ...comment('root'), created_at: '2026-12-01T00:00:00Z' };
  const reply = { ...comment('reply', 'root'), body: 'Excellent noodles', created_at: '2026-12-02T00:00:00Z' };
  const newer = { ...comment('newer'), created_at: '2026-12-03T00:00:00Z' };
  const comments = [root, reply, newer];
  assert.deepEqual(visibleThreadComments(comments, '', 'newest').map(({ comment }) => comment.id), ['newer', 'root', 'reply']);
  assert.deepEqual(visibleThreadComments(comments, 'NOODLES', 'oldest').map(({ comment, depth }) => [comment.id, depth]), [['root', 0], ['reply', 1]]);
  assert.equal(visibleThreadComments(comments, 'missing', 'oldest').length, 0);
  assert.deepEqual(comments.map((comment) => comment.id), ['root', 'reply', 'newer']);
});

test('overlapping comment pages and local comments merge once without losing edits or order', async () => {
  const { mergeById } = await import('../src/lib/forum.ts');
  const first = comment('a');
  const local = comment('local');
  const deleted = { ...local, is_deleted: true, body: '[deleted]' };
  const result = mergeById([first, local], [deleted, comment('next')]);
  assert.deepEqual(result.map((item) => item.id), ['a', 'local', 'next']);
  assert.equal(result[1].is_deleted, true);
  assert.equal(local.is_deleted, false);
});
