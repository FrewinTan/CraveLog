import type { ForumPost } from './forum.ts';

type Value = -1 | 0 | 1;
type Pending = { confirmed: ForumPost; desired: Value };

// Keep one request per post in flight, coalescing extra clicks to the last choice.
export class VoteQueue {
  private pending = new Map<string, Pending>();
  private save: (id: string, value: Value) => Promise<ForumPost>;
  private change: (post: ForumPost) => void;
  private error: (error: unknown) => void;
  private busy: (ids: Set<string>) => void;

  constructor(save: (id: string, value: Value) => Promise<ForumPost>, change: (post: ForumPost) => void,
    error: (error: unknown) => void, busy: (ids: Set<string>) => void) {
    this.save = save; this.change = change; this.error = error; this.busy = busy;
  }
  choose(post: ForumPost, value: -1 | 1) {
    const existing = this.pending.get(post.id);
    const state = existing ?? { confirmed: post, desired: post.my_vote };
    state.desired = state.desired === value ? 0 : value;
    this.pending.set(post.id, state);
    this.show(state);
    if (!existing) {
      this.busy(new Set(this.pending.keys()));
      void this.flush(post.id, state);
    }
  }
  withPendingVote(post: ForumPost): ForumPost {
    const state = this.pending.get(post.id);
    return state ? { ...post, my_vote: state.desired, score: post.score - post.my_vote + state.desired } : post;
  }
  private show(state: Pending) {
    this.change({ ...state.confirmed, my_vote: state.desired,
      score: state.confirmed.score - state.confirmed.my_vote + state.desired });
  }
  private async flush(id: string, state: Pending) {
    try {
      while (true) {
        const sent = state.desired;
        state.confirmed = await this.save(id, sent);
        if (state.desired === sent) { this.change(state.confirmed); break; }
        this.show(state);
      }
    } catch (error) {
      this.change(state.confirmed);
      this.error(error);
    } finally {
      this.pending.delete(id);
      this.busy(new Set(this.pending.keys()));
    }
  }
}
