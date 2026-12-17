import { test } from 'node:test';
import assert from 'node:assert/strict';
import { pollWhileVisible } from '../src/lib/polling.ts';

function harness(hidden = false) {
  let listener: (() => void) | undefined;
  let callback: (() => void) | undefined;
  const delays: number[] = [];
  const visibility = {
    hidden,
    addEventListener(_event: string, fn: () => void) { listener = fn; },
    removeEventListener() { listener = undefined; },
  };
  const clock = {
    set(fn: () => void, delay: number) { callback = fn; delays.push(delay); return 1; },
    clear() { callback = undefined; },
  };
  return { visibility, clock, delays,
    fire() { const fn = callback; callback = undefined; fn?.(); },
    show(hidden: boolean) { visibility.hidden = hidden; listener?.(); },
    get scheduled() { return !!callback; },
  };
}
const tick = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

test('pending work checks every five seconds and completed work releases the timer', async () => {
  const h = harness();
  let calls = 0;
  pollWhileVisible(async () => ++calls < 2, h.visibility, h.clock);
  assert.deepEqual(h.delays, [5000]);
  h.fire(); await tick();
  assert.equal(calls, 1);
  assert.deepEqual(h.delays, [5000, 5000]);
  h.fire(); await tick();
  assert.equal(calls, 2);
  assert.equal(h.scheduled, false);
  h.show(false); await tick();
  assert.equal(calls, 2);
});

test('hidden tabs do not poll; resume checks immediately without overlapping requests', async () => {
  const h = harness(true);
  let calls = 0;
  let finish!: (value: boolean) => void;
  const stop = pollWhileVisible(() => { calls++; return new Promise((resolve) => { finish = resolve; }); }, h.visibility, h.clock);
  assert.equal(h.scheduled, false);
  h.show(false);
  assert.equal(calls, 1);
  h.show(true); h.show(false);
  assert.equal(calls, 1);
  finish(true); await tick();
  assert.equal(h.scheduled, true);
  h.show(true);
  assert.equal(h.scheduled, false);
  stop();
  h.show(false); await tick();
  assert.equal(calls, 1);
});

test('a stopped in-flight request cannot schedule again and transient errors can retry', async () => {
  const h = harness();
  let finish!: (value: boolean) => void;
  const stop = pollWhileVisible(() => new Promise((resolve) => { finish = resolve; }), h.visibility, h.clock);
  h.fire(); stop(); finish(true); await tick();
  assert.equal(h.scheduled, false);
  const other = harness();
  const cleanup = pollWhileVisible(async () => { throw new Error('offline'); }, other.visibility, other.clock);
  other.fire(); await tick();
  assert.equal(other.scheduled, true);
  cleanup();
});

test('browser timers keep their Window receiver when scheduling and cleaning up', async () => {
  const originalSet = globalThis.setTimeout;
  const originalClear = globalThis.clearTimeout;
  const windowDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'window');
  let callback: (() => void) | undefined;
  let cleared = 0;
  const browser = {
    setTimeout(this: unknown, fn: () => void, delay: number) {
      assert.equal(this, browser, 'Can only call Window.setTimeout on instances of Window');
      assert.equal(delay, 5000);
      callback = fn;
      return 1;
    },
    clearTimeout(this: unknown) {
      assert.equal(this, browser, 'Can only call Window.clearTimeout on instances of Window');
      callback = undefined;
      cleared++;
    },
  };
  const h = harness();
  let stop: (() => void) | undefined;
  try {
    Object.defineProperty(globalThis, 'window', { value: browser, configurable: true });
    globalThis.setTimeout = browser.setTimeout as unknown as typeof setTimeout;
    globalThis.clearTimeout = browser.clearTimeout as unknown as typeof clearTimeout;
    let calls = 0;
    stop = pollWhileVisible(async () => { calls++; return true; }, h.visibility);
    assert.ok(callback);
    callback();
    await new Promise<void>((resolve) => originalSet(resolve, 0));
    assert.equal(calls, 1);
    assert.ok(callback, 'pending work schedules the next browser timer');
    h.show(true);
    assert.equal(callback, undefined);
    assert.equal(cleared, 1);
    h.show(false);
    await new Promise<void>((resolve) => originalSet(resolve, 0));
    assert.equal(calls, 2);
    stop();
    assert.equal(cleared, 2);
  } finally {
    globalThis.setTimeout = originalSet;
    globalThis.clearTimeout = originalClear;
    if (windowDescriptor) Object.defineProperty(globalThis, 'window', windowDescriptor);
    else Reflect.deleteProperty(globalThis, 'window');
    stop?.();
  }
});
