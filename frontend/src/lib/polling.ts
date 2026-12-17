type Visibility = Pick<Document, 'hidden' | 'addEventListener' | 'removeEventListener'>;
type Timer = ReturnType<typeof setTimeout>;
type Clock = { set: (callback: () => void, delay: number) => Timer; clear: (timer: Timer) => void };

// One request at a time; false ends polling. Hidden tabs make no new requests.
export function pollWhileVisible(task: () => Promise<boolean>, visibility: Visibility = document,
  clock: Clock = {
    set: (callback, delay) => window.setTimeout(callback, delay),
    clear: (timer) => window.clearTimeout(timer),
  }) {
  let stopped = false, running = false;
  let timer: Timer | undefined;
  function clear() { if (timer !== undefined) clock.clear(timer); timer = undefined; }
  function stop() { stopped = true; clear(); visibility.removeEventListener('visibilitychange', changed); }
  function schedule() {
    if (!stopped && !visibility.hidden) timer = clock.set(() => { timer = undefined; void tick(); }, 5000);
  }
  async function tick() {
    if (stopped || running || visibility.hidden) return;
    running = true;
    let again = true;
    try { again = await task(); }
    catch { /* A transient request failure must not permanently stop updates. */ }
    finally { running = false; }
    if (!again) stop(); else schedule();
  }
  function changed() { clear(); if (!visibility.hidden) void tick(); }
  visibility.addEventListener('visibilitychange', changed);
  schedule();
  return stop;
}
