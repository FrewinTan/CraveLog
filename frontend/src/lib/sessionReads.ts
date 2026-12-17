// Share simultaneous session checks and discard checks from before a login/logout.
export class SessionReads<T> {
  private generation = 0;
  private pending: Promise<T> | null = null;

  invalidate() { this.generation++; this.pending = null; }

  async read(load: () => Promise<T>): Promise<{ current: boolean; value: T } | { current: boolean; error: unknown }> {
    const generation = this.generation;
    const request = this.pending ??= load();
    try {
      const value = await request;
      return { current: generation === this.generation, value };
    } catch (error) {
      return { current: generation === this.generation, error };
    } finally {
      if (this.pending === request) this.pending = null;
    }
  }
}
