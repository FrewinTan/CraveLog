// Deduplicate only concurrent reads. Completed responses aren't shared or cached here.
export class PendingRequests {
  private requests = new Map<string, Promise<unknown>>();

  read<T>(key: string, load: () => Promise<T>): Promise<T> {
    const existing = this.requests.get(key);
    if (existing) return existing as Promise<T>;
    const request = load();
    this.requests.set(key, request);
    const clear = () => {
      if (this.requests.get(key) === request) this.requests.delete(key);
    };
    void request.then(clear, clear);
    return request;
  }
}
