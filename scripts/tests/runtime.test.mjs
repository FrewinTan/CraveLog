import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { python, workerProcesses } from '../runtime.mjs';

const runtime = new URL('../runtime.mjs', import.meta.url).href;

test('workerProcesses includes kafka workers and continuous spark analytics job', () => {
  assert.deepEqual(workerProcesses(['outbox_publisher', 'extraction_worker', 'analytics']), [
    { command: python, args: ['-m', 'backend.kafka.outbox_publisher'] },
    { command: python, args: ['-m', 'backend.kafka.extraction_worker'] },
    { command: python, args: ['-m', 'backend.analytics.job', '--watch'] },
  ]);
});

test('a failing child stops its sibling and preserves the failure exit code', () => {
  const directory = mkdtempSync(path.join(tmpdir(), 'cravelog-launcher-'));
  const ready = path.join(directory, 'ready');
  const stopped = path.join(directory, 'stopped');
  const sibling = `
    const fs = require('node:fs');
    process.on('SIGTERM', () => { fs.writeFileSync(${JSON.stringify(stopped)}, 'stopped'); process.exit(0); });
    fs.writeFileSync(${JSON.stringify(ready)}, 'ready');
    setInterval(() => {}, 1000);
  `;
  const failing = `
    const fs = require('node:fs');
    setInterval(() => { if (fs.existsSync(${JSON.stringify(ready)})) process.exit(7); }, 10);
  `;
  const launcher = `
    import { runProcesses } from ${JSON.stringify(runtime)};
    runProcesses([
      { command: process.execPath, args: ['-e', ${JSON.stringify(failing)}] },
      { command: process.execPath, args: ['-e', ${JSON.stringify(sibling)}] }
    ]);
  `;
  try {
    const result = spawnSync(process.execPath, ['--input-type=module', '-e', launcher], { timeout: 5000, encoding: 'utf8' });
    assert.equal(result.error, undefined);
    assert.equal(result.status, 7, result.stderr);
    assert.equal(readFileSync(stopped, 'utf8'), 'stopped');
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
});

test('spawn errors return a failure instead of leaving the launcher running', () => {
  const launcher = `
    import { runProcesses } from ${JSON.stringify(runtime)};
    runProcesses([{ command: '/nonexistent/cravelog-test-command', args: [] }]);
  `;
  const result = spawnSync(process.execPath, ['--input-type=module', '-e', launcher], { timeout: 5000, encoding: 'utf8' });
  assert.equal(result.error, undefined);
  assert.equal(result.status, 1);
  assert.match(result.stderr, /ENOENT/);
});
