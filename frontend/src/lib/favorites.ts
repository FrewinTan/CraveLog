// Serialize updates per food while allowing immediate, repeated star clicks.
export class FavoriteQueue {
  private revision = 0;
  private changes = new Map<string, { revision: number; favorite: boolean }>();
  private pending = new Map<string, { confirmed: boolean; desired: boolean }>();
  private save: (id: string, favorite: boolean) => Promise<boolean>;
  private change: (id: string, favorite: boolean) => void;
  private error: (error: unknown) => void;
  private busy: (ids: Set<string>) => void;

  constructor(save: (id: string, favorite: boolean) => Promise<boolean>, change: (id: string, favorite: boolean) => void,
    error: (error: unknown) => void, busy: (ids: Set<string>) => void) {
    this.save = save; this.change = change; this.error = error; this.busy = busy;
  }
  pendingValue(id: string) { return this.pending.get(id)?.desired; }
  readVersion() { return this.revision; }
  reconcile<T extends { id: string; favorite?: boolean }>(food: T, readVersion: number): T {
    const pending = this.pendingValue(food.id);
    const change = this.changes.get(food.id);
    const favorite = pending ?? (change && change.revision > readVersion ? change.favorite : undefined);
    return favorite === undefined ? food : { ...food, favorite };
  }
  private show(id: string, favorite: boolean) {
    this.changes.set(id, { revision: ++this.revision, favorite });
    this.change(id, favorite);
  }
  toggle(id: string, current: boolean) {
    const existing = this.pending.get(id);
    const state = existing ?? { confirmed: current, desired: current };
    state.desired = !state.desired;
    this.pending.set(id, state);
    this.show(id, state.desired);
    if (!existing) { this.busy(new Set(this.pending.keys())); void this.flush(id, state); }
  }
  private async flush(id: string, state: { confirmed: boolean; desired: boolean }) {
    try {
      while (true) {
        const sent = state.desired;
        state.confirmed = await this.save(id, sent);
        if (state.desired === sent || state.desired === state.confirmed) {
          this.show(id, state.confirmed); break;
        }
      }
    } catch (error) {
      this.show(id, state.confirmed); this.error(error);
    } finally {
      this.pending.delete(id); this.busy(new Set(this.pending.keys()));
    }
  }
}
