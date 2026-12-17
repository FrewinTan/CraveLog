import { test } from 'node:test';
import assert from 'node:assert/strict';
import { normalizeFood, normalizeNotebookResponse, normalizeSubmission } from '../src/lib/notebook.ts';

const submission = {
  id: 'submission', source_url: 'https://www.instagram.com/p/test/',
  status: 'fetching', created_at: '2026-12-11T01:00:00Z', candidates: null,
};

test('queued submissions with missing or null candidates stay renderable on intake and My Food', () => {
  for (const candidates of [undefined, null, []]) {
    const row = { ...submission, candidates };
    assert.deepEqual(normalizeSubmission(row).candidates, []);
    assert.deepEqual(normalizeNotebookResponse('/submissions', [row]), [normalizeSubmission(row)]);
    assert.deepEqual(normalizeNotebookResponse('/submissions', row, false), normalizeSubmission(row));
  }
  assert.deepEqual(normalizeNotebookResponse('/submissions', null), []);
});

test('review and saved-food details default optional arrays/evidence without changing the original response', () => {
  const candidate = { id: 'candidate', restaurant: 'Cafe', dishes: null, evidence: null };
  const reviewed = normalizeSubmission({ ...submission, status: 'review', candidates: [candidate] });
  assert.deepEqual(reviewed.candidates[0].dishes, []);
  assert.deepEqual(reviewed.candidates[0].evidence, {});
  const food = normalizeFood({ ...candidate, id: 'food', candidate_id: 'candidate',
    submission_id: submission.id, source_url: submission.source_url, saved_at: submission.created_at,
    favorite: true, saved_from_forum: { post_id: 'post', food_index: 0, author_name: 'Author' } });
  assert.equal(food.id, 'food');
  assert.equal(food.candidate_id, 'candidate');
  assert.equal(food.favorite, true);
  assert.equal(food.saved_from_forum?.post_id, 'post');
  assert.deepEqual(food.dishes, []);
  assert.equal(candidate.dishes, null);
});

test('legacy numeric prices become strings and absent evidence cannot crash the review form', () => {
  const reviewed = normalizeSubmission({ ...submission, candidates: [{ id: 'candidate', dishes: [
    { name: 'Toast', price: 5.5 }, { name: 'Coffee', price: null },
  ] }] });
  assert.deepEqual(reviewed.candidates[0].dishes, [
    { name: 'Toast', price: '5.5', currency: null, evidence: '' },
    { name: 'Coffee', price: null, currency: null, evidence: '' },
  ]);
});

test('malformed records fail before entering React state with an actionable message', () => {
  for (const value of [null, {}, { ...submission, candidates: {} },
    { ...submission, candidates: [{ id: 'candidate', dishes: [null] }] },
    { ...submission, candidates: [{ id: 'candidate', evidence: { restaurant: {} } }] }]) {
    assert.throws(() => normalizeSubmission(value), /food details could not be read/);
  }
});

test('other API responses, including favourite acknowledgements, are preserved', () => {
  const response = { id: 'food', favorite: true };
  for (const path of ['/foods/food/favorite', '/auth/me', '/forum/posts', '/analytics']) {
    assert.equal(normalizeNotebookResponse(path, response), response);
  }
});
