export type WorkspaceView = 'new' | 'food' | 'insights' | 'forum' | 'settings';

export function viewFromHash(hash: string, previous: WorkspaceView = 'new'): WorkspaceView {
  if (hash.startsWith('#/forum')) return 'forum';
  if (hash === '#/settings') return 'settings';
  if (hash === '#/insights') return 'insights';
  return previous === 'food' ? 'food' : 'new';
}
