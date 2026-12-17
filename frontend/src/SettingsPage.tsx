import { useState } from 'react';
import { LogOut, UserRound } from 'lucide-react';
import type { User } from './lib/api';

export default function SettingsPage({ user, signIn, signOut }: {
  user: User | null; signIn: () => void; signOut: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  return <section className='settings-page' aria-labelledby='settings-heading'>
    <div className='collection-heading'><h2 id='settings-heading'>Settings</h2></div>
    {error && <div className='message error' role='alert'>{error}</div>}
    <section className='settings-card'><header><span className='settings-avatar'><UserRound size={22} /></span><div><h3>{user ? 'Your profile' : 'Guest notebook'}</h3><p>{user ? 'The name people see when you share a collection.' : 'Your finds are saved in this browser only.'}</p></div></header>
      {user ? <div className='settings-form'>
        <label htmlFor='settings-name'>Username</label><input id='settings-name' value={user.name} readOnly aria-describedby='settings-name-hint' />
        <p className='settings-hint' id='settings-name-hint'>Your username is permanent and can’t be changed.</p>
        <label htmlFor='settings-email'>Email address</label><input id='settings-email' value={user.email} readOnly type='email' /><p className='settings-hint'>Your email stays private.</p>
      </div> : <div className='settings-guest'><p>Sign in to keep new food finds in your account and share with the community.</p><button className='primary-button' onClick={signIn}>Sign in or sign up</button></div>}
    </section>
    <section className='settings-card settings-storage'><h3>Your notebook</h3><p>{user ? 'Your saved foods belong to your account. Only the collections you publish are shared with the community.' : 'Clearing browser data can erase guest records. Guest finds do not sync to other devices or automatically transfer to an account.'}</p></section>
    {user && <div className='settings-signout'><div><h3>Sign out</h3><p>Your saved food stays in your account.</p></div><button className='secondary-button' disabled={busy} onClick={async () => { setBusy(true); setError(''); try { await signOut(); } catch (err) { setError((err as Error).message); } finally { setBusy(false); } }}><LogOut size={15} /> Sign out</button></div>}
  </section>;
}
