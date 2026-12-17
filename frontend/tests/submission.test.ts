import { test } from 'node:test';
import assert from 'node:assert/strict';
import { submissionFailure, submissionProgress } from '../src/lib/submission.ts';

test('unconfirmed delivery does not tell the user that extraction failed', () => {
  assert.deepEqual(submissionFailure('delivery_timeout'), {
    title: 'Delivery isn’t confirmed yet.', retryLabel: 'Retry sending',
  });
});

test('delivery failures offer a sending retry and extraction errors offer a processing retry', () => {
  assert.equal(submissionFailure('delivery_failed').retryLabel, 'Retry sending');
  assert.equal(submissionFailure('processing_failed').retryLabel, 'Retry processing');
});

test('existing caption failures and browser-only guest records retain their retry action', () => {
  for (const code of [undefined, null, 'rate_limited', 'post_unavailable']) {
    assert.equal(submissionFailure(code).retryLabel, 'Retry caption retrieval');
  }
});

test('background work shows the actual queue and delivery stage', () => {
  assert.equal(submissionProgress('queued').label, 'Queued');
  assert.equal(submissionProgress('sending').label, 'Sending');
  assert.equal(submissionProgress('extracting').label, 'Processing');
  assert.equal(submissionProgress('queued', true).label, 'Saving');
  assert.match(submissionProgress('queued').description, /saved/);
});
