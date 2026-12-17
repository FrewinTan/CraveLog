import { useState } from 'react';
import type { FormEvent } from 'react';
import { RefreshCw } from 'lucide-react';
import type { ForumPost } from './lib/forum';

export default function PostEditor({ post, onSave, onCancel }: {
  post: ForumPost; onSave: (title: string, body: string) => Promise<void>; onCancel: () => void;
}) {
  const [title, setTitle] = useState(post.title);
  const [body, setBody] = useState(post.body);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  async function save(event: FormEvent) {
    event.preventDefault();
    if (saving || title.trim().length < 3) return;
    setSaving(true); setError('');
    try { await onSave(title.trim(), body.trim()); }
    catch (err) { setError((err as Error).message); }
    finally { setSaving(false); }
  }
  return <form className='forum-post-editor' onSubmit={save} aria-label='Edit post'>
    <fieldset disabled={saving}>
      <label htmlFor={`edit-title-${post.id}`}>Post title</label>
      <input id={`edit-title-${post.id}`} value={title} onChange={(event) => setTitle(event.target.value)} required minLength={3} maxLength={160} autoFocus />
      <label htmlFor={`edit-body-${post.id}`}>Description <span>(optional)</span></label>
      <textarea id={`edit-body-${post.id}`} value={body} onChange={(event) => setBody(event.target.value)} maxLength={5000} placeholder='Tell the community about your finds.' />
      {error && <p className='message error' role='alert'>{error}</p>}
      <div className='forum-edit-actions'><button type='button' className='text-button' onClick={onCancel}>Cancel</button><button className='primary-button' disabled={title.trim().length < 3 || saving}>{saving ? <><RefreshCw size={14} className='spin' />Saving…</> : 'Save changes'}</button></div>
    </fieldset>
  </form>;
}
