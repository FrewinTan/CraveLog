import { useEffect, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { ArrowRight, Bookmark, Eye, EyeOff, RefreshCw, X } from 'lucide-react';
import { api, ApiError } from './lib/api';
import { SessionReads } from './lib/sessionReads';
import type { User } from './lib/api';

type Mode = 'login' | 'register' | 'recover' | 'reset';

export default function AccountGate({
  children,
}: {
  children: (
    user: User | null,
    signOut: () => Promise<void>,
    signIn: (register?: boolean) => void,
    loading: boolean
  ) => ReactNode;
}) {
  const [showAccount, setShowAccount] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [mode, setMode] = useState<Mode>('login');
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const callbackPromise = useRef<Promise<User> | null>(null);

  const sessionReads = useRef(new SessionReads<User>());
  async function loadSession(background = false) {
    if (!background) setLoading(true);
    const result = await sessionReads.current.read(() => api<User>('/auth/me'));
    if (!result.current) return;
    if ('value' in result) {
      setUser(result.value);
      setLoadError('');
    } else {
      if (result.error instanceof ApiError && result.error.status === 401) setUser(null);
      else if (!background) setLoadError(result.error instanceof Error ? result.error.message : 'Could not check your session.');
    }
    if (!background) setLoading(false);
  }
  function setSessionUser(user: User | null) {
    sessionReads.current.invalidate();
    setUser(user);
    setLoading(false);
    setLoadError('');
  }

  useEffect(() => {
    let cancelled = false;
    const url = new URL(window.location.href);
    const code = url.searchParams.get('code');
    const reset = url.searchParams.get('reset') === '1';
    const authError =
      url.searchParams.has('error') ||
      new URLSearchParams(url.hash.slice(1)).has('error');
    if (code) {
      // StrictMode can replay effects; exchange a one-use code only once.
      callbackPromise.current ??= api<User>('/auth/callback', { code });
      callbackPromise.current
        .then((result) => {
          if (!cancelled) {
            setSessionUser(result);
            if (reset) {
              setMode('reset');
              setShowAccount(true);
            }
          }
        })
        .catch((err) => {
          if (!cancelled) {
            setError(err.message);
            setShowAccount(true);
          }
        })
        .finally(() => {
          if (!cancelled) {
            window.history.replaceState(null, '', window.location.pathname);
            setLoading(false);
          }
        });
    } else {
      if (authError) {
        setShowAccount(true);
        setError(
          'This email link is invalid or has expired. Request a new link or try signing in.'
        );
        window.history.replaceState(null, '', window.location.pathname);
      }
      void loadSession();
    }
    const expired = () => {
      setSessionUser(null);
      setShowAccount(true);
      setPassword('');
      setMode('login');
      setError('Your session has ended. Please sign in again.');
    };
    const visible = () => {
      if (document.visibilityState === 'visible') void loadSession(true);
    };
    window.addEventListener('cravelog:session-expired', expired);
    document.addEventListener('visibilitychange', visible);
    return () => {
      cancelled = true;
      window.removeEventListener('cravelog:session-expired', expired);
      document.removeEventListener('visibilitychange', visible);
    };
  }, []);

  function changeMode(next: Mode) {
    setMode(next);
    setError('');
    setNotice('');
    setPassword('');
    setShowPassword(false);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (mode === 'recover') {
        const result = await api<{ message: string }>('/auth/recover', {
          email: email.trim(),
        });
        setNotice(result.message);
      } else if (mode === 'reset') {
        await api('/auth/password', { password });
        setPassword('');
        setShowPassword(false);
        setMode('login');
      } else if (mode === 'register') {
        const result = await api<{
          user: User | null;
          confirmation_required: boolean;
        }>('/auth/register', {
          name: name.trim(),
          email: email.trim(),
          password,
        });
        setPassword('');
        setShowPassword(false);
        if (result.confirmation_required) {
          setMode('login');
          setNotice(
            'Check your email to confirm your account. Open the link in this browser, then sign in.'
          );
        } else {
          setSessionUser(result.user);
        }
      } else {
        setSessionUser(
          await api<User>('/auth/login', { email: email.trim(), password })
        );
        setPassword('');
        setShowPassword(false);
      }
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function signOut() {
    await api<void>('/auth/logout', {});
    setSessionUser(null);
    setEmail('');
    setName('');
    changeMode('login');
  }

  useEffect(() => {
    if (user && mode !== 'reset') setShowAccount(false);
  }, [user, mode]);
  useEffect(() => {
    if (showAccount) {
      dialog.current?.showModal();
      dialog.current?.querySelector<HTMLInputElement>('.account-form input')?.focus({ preventScroll: true });
    } else dialog.current?.close();
  }, [showAccount]);
  function signIn(register = false) {
    changeMode(register ? 'register' : 'login');
    setShowAccount(true);
  }
  const register = mode === 'register';
  const recover = mode === 'recover';
  const reset = mode === 'reset';
  const title = register
    ? 'Start your notebook.'
    : recover
      ? 'Forgot your password?'
      : reset
        ? 'Choose a new password.'
        : 'Welcome back.';
  const action = register
    ? 'Create account'
    : recover
      ? 'Send reset link'
      : reset
        ? 'Save new password'
        : 'Sign in';
  return (
    <>
      {children(user, signOut, signIn, loading)}
      <dialog
        ref={dialog}
        className='account-dialog'
        aria-labelledby='account-title'
        onCancel={(e) => {
          if (busy) e.preventDefault();
        }}
        onClose={() => {
          setShowAccount(false);
          setPassword('');
          setShowPassword(false);
        }}
      >
        <button
          type='button'
          className='account-close text-button'
          aria-label='Close sign-in'
          disabled={busy}
          onClick={() => setShowAccount(false)}
        >
          <X size={20} />
        </button>
        <div className='account-page'>
          <section
            className='account-form-panel'
            aria-labelledby='account-title'
          >
            <div className='account-form-wrap'>
              <span className='eyebrow'>
                {register ? 'A PLACE FOR YOUR FINDS' : 'YOUR NEXT GOOD FIND'}
              </span>
              <h2 id='account-title'>{title}</h2>
              <p>
                {register
                  ? 'Create an account to save your food finds in one place.'
                  : recover
                    ? 'We’ll email you a link to reset it.'
                    : reset
                      ? 'Use at least 12 characters for your new password.'
                      : 'Sign in to pick up where you left off.'}
              </p>
              {loadError && (
                <div className='message error' role='alert'>
                  {loadError} You can still browse and continue as a guest.
                  <button
                    className='text-button'
                    onClick={() => void loadSession()}
                  >
                    Retry connection
                  </button>
                </div>
              )}
              <form className='account-form' onSubmit={submit}>
                <fieldset disabled={busy}>
                  {register && (
                    <div className='review-field'>
                      <label htmlFor='account-name'>Username</label>
                      <input
                        id='account-name'
                        aria-describedby='username-hint'
                        autoComplete='name'
                        value={name}
                        onChange={(e) => setName(e.target.value)}
                        required
                        maxLength={80}
                        placeholder='Choose your username'
                      />
                      <small id='username-hint'>Choose carefully. Your username is public and can’t be changed after signup.</small>
                    </div>
                  )}
                  {!reset && (
                    <div className='review-field'>
                      <label htmlFor='account-email'>Email address</label>
                      <input
                        id='account-email'
                        type='email'
                        autoComplete='username'
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        required
                        maxLength={254}
                        placeholder='you@example.com'
                      />
                    </div>
                  )}
                  {!recover && (
                    <div className='review-field'>
                      <label htmlFor='account-password'>
                        {reset ? 'New password' : 'Password'}
                      </label>
                      <div className='password-input'>
                        <input
                          id='account-password'
                          type={showPassword ? 'text' : 'password'}
                          autoComplete={
                            register || reset
                              ? 'new-password'
                              : 'current-password'
                          }
                          value={password}
                          onChange={(e) => setPassword(e.target.value)}
                          required
                          minLength={register || reset ? 12 : 1}
                          maxLength={128}
                          aria-describedby={
                            register ? 'password-hint' : undefined
                          }
                        />
                        <button
                          type='button'
                          aria-label={
                            showPassword ? 'Hide password' : 'Show password'
                          }
                          aria-pressed={showPassword}
                          onClick={() => setShowPassword(!showPassword)}
                        >
                          {showPassword ? (
                            <EyeOff size={17} />
                          ) : (
                            <Eye size={17} />
                          )}
                        </button>
                      </div>
                      {register && (
                        <small id='password-hint'>
                          Use at least 12 characters. A few memorable words work
                          well.
                        </small>
                      )}
                    </div>
                  )}
                  {mode === 'login' && (
                    <button
                      type='button'
                      className='text-button'
                      onClick={() => changeMode('recover')}
                    >
                      Forgot password?
                    </button>
                  )}
                  {error && (
                    <div className='message error' role='alert'>
                      {error}
                    </div>
                  )}
                  {notice && (
                    <div className='message success' role='status'>
                      {notice}
                    </div>
                  )}
                  <button
                    className='primary-button account-submit'
                    type='submit'
                  >
                    {busy ? (
                      <>
                        <RefreshCw size={16} className='spin' /> Please wait…
                      </>
                    ) : (
                      <>
                        {action}
                        <ArrowRight size={16} />
                      </>
                    )}
                  </button>
                </fieldset>
              </form>
              <p className='account-switch'>
                {mode === 'login'
                  ? 'New to CraveLog?'
                  : 'Back to your notebook?'}{' '}
                <button
                  type='button'
                  disabled={busy}
                  onClick={() =>
                    changeMode(mode === 'login' ? 'register' : 'login')
                  }
                >
                  {mode === 'login' ? 'Create an account' : 'Sign in'}
                </button>
              </p>
              <p className='account-privacy'>
                <Bookmark size={14} /> Your notebook is private to your account.
              </p>
            </div>
          </section>
        </div>
      </dialog>
    </>
  );
}
