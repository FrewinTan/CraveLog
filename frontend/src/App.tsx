import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
  ArrowRight,
  ChartColumn,
  ArrowUpRight,
  Bookmark,
  Check,
  ChevronRight,
  LogIn,
  FileText,
  Instagram,
  Leaf,
  Link,
  Plus,
  Search,
  Utensils,
  X,
  RefreshCw,
  LogOut,
  MessagesSquare,
  Pencil,
  Settings,
  Star,
} from 'lucide-react';
import { canonicalizePostUrl } from './lib/intake';
import { api } from './lib/api';
import type { Food, Submission, User } from './lib/api';
import AccountGate from './AccountGate';
import Forum from './Forum';
import FilterSelect from './FilterSelect';
import SettingsPage from './SettingsPage';
import Review from './Review';
import FoodEditor from './FoodEditor';
import FoodInsights from './FoodInsights';
import { FavoriteQueue } from './lib/favorites';
import { pollWhileVisible } from './lib/polling';
import { viewFromHash } from './lib/navigation';
import type { WorkspaceView } from './lib/navigation';
import { submissionFailure, submissionProgress } from './lib/submission';
import {
  confirmGuest,
  readGuestNotebook,
  writeGuestNotebook,
} from './lib/guest';

export default function App() {
  const [url, setUrl] = useState('');
  return (
    <AccountGate>
      {(user, signOut, signIn, loading) => (
        <Workspace
          key={user?.id ?? 'guest'}
          user={user}
          signOut={signOut}
          signIn={signIn}
          sessionLoading={loading}
          url={url}
          setUrl={setUrl}
        />
      )}
    </AccountGate>
  );
}

function Workspace({
  user,
  signOut,
  signIn,
  sessionLoading,
  url,
  setUrl,
}: {
  user: User | null;
  signOut: () => Promise<void>;
  signIn: (register?: boolean) => void;
  sessionLoading: boolean;
  url: string;
  setUrl: (url: string) => void;
}) {
  const [guestNotebook] = useState(readGuestNotebook);
  const guestPrompt = useRef<HTMLDialogElement>(null);
  const [guestRetry, setGuestRetry] = useState(false);
  const [guestStorageAvailable, setGuestStorageAvailable] = useState(true);
  const [signingOut, setSigningOut] = useState(false);
  const [view, setView] = useState<WorkspaceView>(() => viewFromHash(window.location.hash));
  useLayoutEffect(() => {
    window.scrollTo(0, 0);
  }, [view]);
  const [submissions, setSubmissions] = useState<Submission[]>(
    user ? [] : guestNotebook.submissions
  );
  const [foods, setFoods] = useState<Food[]>(user ? [] : guestNotebook.foods);
  const [active, setActive] = useState<Submission | null>(null);
  const [editingFood, setEditingFood] = useState<Food | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const processing = busy || active?.status === 'fetching';
  const [search, setSearch] = useState('');
  const [cuisine, setCuisine] = useState('');
  const [collectionStatus, setCollectionStatus] = useState<
    'all' | 'favorites' | 'review' | 'fetching'
  >('all');
  const [savingFavorites, setSavingFavorites] = useState<Set<string>>(
    () => new Set()
  );
  const favoriteQueue = useRef<FavoriteQueue | null>(null);
  if (!favoriteQueue.current)
    favoriteQueue.current = new FavoriteQueue(
      (id, favorite) =>
        api<{ id: string; favorite: boolean }>(`/foods/${id}/favorite`, {
          favorite,
        }).then((result) => result.favorite),
      (id, favorite) =>
        setFoods((items) =>
          items.map((food) => (food.id === id ? { ...food, favorite } : food))
        ),
      (err) =>
        setError(
          err instanceof Error
            ? err.message
            : 'Your favourite could not be saved. Please try again.'
        ),
      setSavingFavorites
    );
  function withPendingFavorite(food: Food): Food {
    const favorite = favoriteQueue.current?.pendingValue(food.id);
    return favorite === undefined ? food : { ...food, favorite };
  }
  function toggleFavorite(food: Food) {
    setError('');
    if (!user) {
      signIn();
      return;
    }
    favoriteQueue.current?.toggle(food.id, !!food.favorite);
  }

  useEffect(() => {
    if (!user)
      setGuestStorageAvailable(writeGuestNotebook({ submissions, foods }));
  }, [user, submissions, foods]);
  async function refreshFoods() {
    if (!user) return;
    const version = favoriteQueue.current!.readVersion();
    const items = await api<Food[]>('/foods');
    setFoods(items.map((food) => favoriteQueue.current!.reconcile(food, version)));
  }
  async function refresh() {
    if (!user) return;
    const [items] = await Promise.all([api<Submission[]>('/submissions'), refreshFoods()]);
    setSubmissions(items);
  }
  useEffect(() => { refresh().catch((e) => setError(e.message)); }, []);
  useEffect(() => {
    if (!user || view !== 'new' || active?.status !== 'fetching' || busy) return;
    const submissionId = active.id;
    let cancelled = false;
    const stop = pollWhileVisible(async () => {
      try {
        const item = await api<Submission>(`/submissions/${submissionId}`);
        if (cancelled) return false;
        setActive(item);
        setSubmissions((items) => items.map((existing) => existing.id === item.id ? item : existing));
        if (item.status === 'saved') await refreshFoods();
        return item.status === 'fetching';
      } catch (err) {
        if (!cancelled) setError((err as Error).message);
        return true;
      }
    });
    return () => { cancelled = true; stop(); };
  }, [user?.id, active?.id, active?.status, busy, view]);
  const pendingSubmissions = submissions.some((s) => s.status === 'fetching');
  useEffect(() => {
    if (!user || busy || view !== 'food' || !pendingSubmissions) return;
    let cancelled = false;
    let previous = submissions;
    const stop = pollWhileVisible(async () => {
      try {
        const items = await api<Submission[]>('/submissions');
        if (cancelled) return false;
        setSubmissions(items);
        setActive((active) => active ? items.find((item) => item.id === active.id) ?? active : active);
        const saved = items.some((item) => item.status === 'saved' && previous.some((old) => old.id === item.id && old.status === 'fetching'));
        previous = items;
        if (saved) await refreshFoods();
        return items.some((item) => item.status === 'fetching');
      } catch (err) {
        if (!cancelled) setError((err as Error).message);
        return true;
      }
    });
    return () => { cancelled = true; stop(); };
  }, [user?.id, busy, view, pendingSubmissions]);
  useEffect(() => {
    const changed = () => setView((previous) => viewFromHash(window.location.hash, previous));
    window.addEventListener('hashchange', changed);
    return () => window.removeEventListener('hashchange', changed);
  }, []);
  function navigate(next: typeof view) {
    setView(next);
    if (next === 'forum' || next === 'settings' || next === 'insights') window.location.hash = '/' + next;
    else if (viewFromHash(window.location.hash) !== 'new')
      window.history.replaceState(
        null,
        '',
        window.location.pathname + window.location.search
      );
    setError('');
    setNotice('');
    setSearch('');
    setCuisine('');
    setCollectionStatus('all');
  }
  function reset() {
    navigate('new');
    setUrl('');
    setActive(null);
  }
  function open(s: Submission) {
    navigate('new');
    setActive(s);
    setUrl(s.source_url);
  }
  async function submit(e?: FormEvent, retry = false, guestConfirmed = false) {
    e?.preventDefault();
    if (processing) return;
    setError('');
    setNotice('');
    try {
      const source = canonicalizePostUrl(url);
      if (!user && !guestConfirmed) {
        setGuestRetry(retry);
        guestPrompt.current?.showModal();
        return;
      }
      setBusy(true);
      const existing =
        !user && !retry
          ? submissions.find(
              (s) => s.source_url === source && s.status !== 'failed'
            )
          : null;
      const result =
        existing ||
        (await api<Submission>(user ? '/submissions' : '/guest/submissions', {
          url: source,
          retry,
          ...(retry && active ? { retry_of: active.id } : {}),
        }));
      if (!user)
        setSubmissions((items) => [
          result,
          ...items.filter((s) => s.id !== result.id),
        ]);
      setActive(result);
      setUrl(result.source_url);
      await refresh();
      if (result.status === 'saved')
        setNotice(
          'You already saved this post. Find the reviewed options in My Food.'
        );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function saved(s: Submission) {
    setActive(s);
    try {
      await refresh();
      navigate('food');
      setNotice(
        user
          ? 'Saved to My Food. Your next meal is easier to find.'
          : 'Saved to My Food in this browser only. Guest records are not backed up.'
      );
    } catch (e) {
      setError((e as Error).message);
    }
  }
  const filtered = foods.filter(
    (f) =>
      `${f.restaurant} ${f.location ?? ''} ${f.cuisine ?? ''} ${f.dishes.map((d) => d.name).join(' ')}`
        .toLowerCase()
        .includes(search.toLowerCase()) &&
      (!cuisine || f.cuisine === cuisine) &&
      (collectionStatus === 'all' ||
        (collectionStatus === 'favorites' && !!f.favorite))
  );
  const unfinished = submissions.filter(
    (submission) =>
      submission.status === 'review' || submission.status === 'fetching'
  );
  const filteredSubmissions = unfinished
    .filter(
      (submission) =>
        (collectionStatus === 'all' ||
          submission.status === collectionStatus) &&
        (!cuisine ||
          submission.candidates.some(
            (candidate) => candidate.cuisine === cuisine
          )) &&
        `${submission.source_url} ${submission.caption ?? ''} ${submission.candidates.map((candidate) => `${candidate.restaurant ?? ''} ${candidate.location ?? ''} ${candidate.cuisine ?? ''} ${candidate.dishes.map((dish) => dish.name).join(' ')}`).join(' ')}`
          .toLowerCase()
          .includes(search.toLowerCase())
    )
    .sort(
      (a, b) =>
        Number(b.status === 'review') - Number(a.status === 'review') ||
        Date.parse(b.created_at) - Date.parse(a.created_at)
    );
  const notebookItems: (Food | Submission)[] = [
    ...filtered.filter((food) => food.favorite),
    ...filteredSubmissions,
    ...filtered.filter((food) => !food.favorite),
  ];
  const favoriteCount = foods.filter((food) => food.favorite).length;
  const notebookCount = foods.length + unfinished.length;
  const visibleCount = filtered.length + filteredSubmissions.length;
  const titles = {
    new: 'Add a post',
    food: 'My Food',
    insights: 'Insights',
    forum: 'Community',
    settings: 'Settings',
  };
  const failure = submissionFailure(active?.error_code);
  return (
    <div className='app-shell'>
      <dialog
        ref={guestPrompt}
        className='guest-dialog'
        aria-labelledby='guest-title'
        aria-describedby='guest-warning'
      >
        <button
          className='text-button account-close'
          aria-label='Close guest prompt'
          onClick={() => guestPrompt.current?.close()}
        >
          <X size={20} />
        </button>
        <span className='eyebrow'>
          <Bookmark size={16} /> KEEP YOUR FINDS
        </span>
        <h2 id='guest-title'>Save your next good find.</h2>
        <p id='guest-warning'>
          Sign in or create an account to back up new food records. If you
          continue as a guest, records stay in this browser only and may be lost
          if you clear browser data. They won’t appear on other devices or
          transfer to an account later.
        </p>
        <div className='guest-dialog-actions'>
          <button
            className='primary-button'
            onClick={() => {
              guestPrompt.current?.close();
              signIn();
            }}
          >
            Sign in
          </button>
          <button
            className='secondary-button'
            onClick={() => {
              guestPrompt.current?.close();
              signIn(true);
            }}
          >
            Create account
          </button>
        </div>
        <button
          className='text-button guest-continue'
          onClick={() => {
            guestPrompt.current?.close();
            void submit(undefined, guestRetry, true);
          }}
        >
          Continue as guest <ArrowRight size={15} />
        </button>
      </dialog>
      <aside className='sidebar'>
        <a
          href='#'
          className='brand'
          onClick={(e) => {
            e.preventDefault();
            if (!busy) reset();
          }}
        >
          <span className='brand-icon'>
            <Utensils size={21} />
          </span>
          cravelog<span className='brand-dot'>.</span>
        </a>
        <div className='workspace-label'>YOUR FOOD NOTEBOOK</div>
        <nav aria-label='Main navigation'>
          <button
            disabled={busy}
            className={view === 'new' ? 'nav-item selected' : 'nav-item'}
            onClick={reset}
          >
            <Plus size={18} /> Add a post <ChevronRight size={15} />
          </button>
          <button
            disabled={busy}
            className={view === 'food' ? 'nav-item selected' : 'nav-item'}
            onClick={() => navigate('food')}
          >
            <Bookmark size={18} /> My Food{' '}
            <span className='count'>{notebookCount}</span>
          </button>
          <button
            disabled={busy}
            aria-label='Insights'
            className={view === 'insights' ? 'nav-item selected' : 'nav-item'}
            onClick={() => navigate('insights')}
          >
            <ChartColumn size={18} /> Insights
          </button>
          <button
            disabled={busy}
            aria-label='Community'
            className={view === 'forum' ? 'nav-item selected' : 'nav-item'}
            onClick={() => navigate('forum')}
          >
            <MessagesSquare size={18} /> Community
          </button>
          <button
            className={`nav-item mobile-settings-nav${view === 'settings' ? ' selected' : ''}`}
            aria-label='Settings'
            onClick={() => navigate('settings')}
          >
            <Settings size={18} />
          </button>
        </nav>
        <div className='sidebar-note'>
          <Leaf size={21} />
          <h3>
            Good finds deserve
            <br />a place to stay.
          </h3>
          <p>
            A little less scrolling.
            <br />A lot more remembering.
          </p>
          <div className='note-line' />
        </div>
        <button
          type='button'
          className={`sidebar-bottom sidebar-profile${view === 'settings' ? ' profile-selected' : ''}`}
          aria-label='Open settings'
          disabled={busy}
          onClick={() => navigate('settings')}
        >
          <span className='avatar'>
            <Utensils size={15} />
          </span>
          <div>
            <strong>{user?.name ?? 'Guest notebook'}</strong>
            <span className='account-email' title={user?.email}>
              {user?.email ?? 'Saved in this browser only'}
            </span>
          </div>
          <Settings
            size={16}
            className='profile-settings-icon'
            aria-hidden='true'
          />
        </button>
      </aside>
      <div className='main-shell'>
        <header className='topbar'>
          <div>
            <ChevronRight size={14} />
            <span>{titles[view]}</span>
          </div>
          <div className='topbar-actions'>
            {!user && (
              <button
                className='secondary-button topbar-auth-button'
                onClick={() => signIn()}
                disabled={busy || sessionLoading}
              >
                <LogIn size={16} aria-hidden='true' /> Sign in / Sign up
              </button>
            )}
            {user ? (
              <button
                className='help-button'
                disabled={busy || signingOut}
                onClick={async () => {
                  setSigningOut(true);
                  try {
                    await signOut();
                  } catch (err) {
                    setError((err as Error).message);
                    setSigningOut(false);
                  }
                }}
              >
                <LogOut size={16} /> {signingOut ? 'Signing out…' : 'Sign out'}
              </button>
            ) : null}
          </div>
        </header>
        <main>
          {!user && (view === 'new' || view === 'food') && (
            <div className='guest-note' role='note'>
              <div className='guest-note-copy'>
                <Bookmark size={18} />
                <p>
                  <strong>You’re browsing as a guest.</strong>
                  <span>
                    Records may be lost if you clear browser data or use another
                    device.
                  </span>
                </p>
              </div>
              <div
                className='guest-auth-actions'
                role='group'
                aria-label='Account'
              >
                <button
                  className='secondary-button'
                  onClick={() => signIn()}
                  disabled={busy || sessionLoading}
                >
                  Sign in
                </button>
                <button
                  className='primary-button'
                  onClick={() => signIn(true)}
                  disabled={busy || sessionLoading}
                >
                  Sign up
                </button>
              </div>
            </div>
          )}
          {!user && view !== 'forum' && !guestStorageAvailable && (
            <div className='message error' role='alert'>
              Browser storage is unavailable or full. Your guest records will be
              lost when you leave or refresh this page.
            </div>
          )}

          <Forum
            active={view === 'forum'}
            user={user}
            foods={foods}
            signIn={() => signIn()}
            onAddFood={reset}
            onFoodSaved={(food) =>
              setFoods((items) => [
                withPendingFavorite(food),
                ...items.filter((item) => item.id !== food.id),
              ])
            }
          />
          {view === 'settings' && (
            <SettingsPage
              user={user}
              signIn={() => signIn()}
              signOut={signOut}
            />
          )}

          {error && (
            <div className='message error' role='alert'>
              {error}
            </div>
          )}
          {notice && (
            <div className='message success' role='status'>
              <Check size={17} />
              {notice}
            </div>
          )}
          {view === 'insights' && (
            <section className='insights-page' aria-labelledby='insights-heading'>
              <div className='collection-heading'><h2 id='insights-heading'>Insights</h2></div>
              {user ? <FoodInsights /> : (
                <div className='empty-state'>
                  <ChartColumn size={32} aria-hidden='true' />
                  <h3>Your notebook at a glance.</h3>
                  <p>Sign in to see insights from the food saved to your account.</p>
                  <button className='primary-button' onClick={() => signIn()}>Sign in</button>
                </div>
              )}
            </section>
          )}
          {view === 'new' && (
            <>
              <div className='collection-heading'>
                <h2>Add a post</h2>
              </div>
              <div className='content-grid intake-layout'>
                <section className='intake-card' aria-labelledby='intake-title'>
                  <header className='intake-heading'>
                    <span className='intake-platform-icon'>
                      <Instagram size={21} aria-hidden='true' />
                    </span>
                    <div>
                      <h2 id='intake-title'>Save your next food find</h2>
                      <p>
                        Found a place you want to try? Start with its Instagram link.
                      </p>
                    </div>
                  </header>
                  <form className='intake-form' onSubmit={submit}>
                    <label htmlFor='post-url'>
                      Paste your Instagram link here
                    </label>
                    <div className='intake-url-row'>
                      <div className='url-input'>
                        <Link size={19} aria-hidden='true' />
                        <input
                          id='post-url'
                          type='url'
                          required
                          disabled={busy}
                          value={url}
                          onChange={(event) => {
                            setUrl(event.target.value);
                            setActive(null);
                            setError('');
                            setNotice('');
                          }}
                          placeholder='Paste a post or Reel link…'
                          aria-describedby='url-hint'
                        />
                        {url && !processing && (
                          <button
                            type='button'
                            className='intake-clear-link'
                            aria-label='Clear Instagram link'
                            onClick={() => {
                              setUrl('');
                              setActive(null);
                              setError('');
                              setNotice('');
                            }}
                          >
                            <X size={15} />
                          </button>
                        )}
                      </div>

                    </div>
                    <p className='intake-link-hint' id='url-hint'>Works with public Instagram posts and Reels. We read the caption for food details.</p>
                    <div className='intake-form-footer'>
                      <div className='intake-review-note'><FileText size={17} aria-hidden='true' /><p>Review the details.<br /><strong>Save only what you like.</strong></p></div>

                      <button
                        className='primary-button intake-submit'
                        disabled={processing || sessionLoading || !url.trim()}
                        aria-busy={processing}
                      >
                        {processing ? (
                          <>
                            <RefreshCw
                              size={15}
                              className='spin'
                              aria-hidden='true'
                            />
                            Processing…
                          </>
                        ) : (
                          <>
                            Get food details
                            <ArrowRight size={16} />
                          </>
                        )}
                      </button>
                    </div>
                  </form>
                </section>
                <aside
                  className='intake-guide'
                  aria-labelledby='intake-guide-title'
                >
                  <h3 id='intake-guide-title'>How it works</h3>
                  <ol>
                    {[
                      [
                        'Add a link',
                        'We look for the food details in its caption.',
                      ],
                      ['Make it yours', 'Check the place, dishes and prices.'],
                      [
                        'Save your find',
                        'Keep it in My Food for your next meal.',
                      ],
                    ].map(([title, description], index) => (
                      <li key={title}>
                        <span
                          className={`intake-step${index === (active?.status === 'saved' ? 2 : active?.status === 'review' ? 1 : 0) ? ' step-current' : ''}`}
                        >
                          {index + 1}
                        </span>
                        <div>
                          <strong>{title}</strong>
                          <p>{description}</p>
                        </div>
                      </li>
                    ))}
                  </ol>
                </aside>
              </div>
              {!busy && active?.status === 'failed' && (
                <section className='failure-panel' role='alert'>
                  <h3>{failure.title}</h3>
                  <p>{active.error}</p>
                  <button
                    className='primary-button'
                    onClick={() => void submit(undefined, true)}
                  >
                    <RefreshCw size={15} /> {failure.retryLabel}
                  </button>
                  <a href={active.source_url} target='_blank' rel='noreferrer'>
                    Check post on Instagram <ArrowUpRight size={14} />
                  </a>
                </section>
              )}
              {!busy && active?.status === 'review' && (
                <Review
                  key={active.id}
                  submission={active}
                  onSaved={(s) => void saved(s)}
                  onError={setError}
                  confirmGuestReview={
                    !user
                      ? (candidates) => {
                          const result = confirmGuest(
                            active,
                            candidates,
                            foods
                          );
                          setFoods(result.foods);
                          setSubmissions((items) =>
                            items.map((s) =>
                              s.id === active.id ? result.saved : s
                            )
                          );
                          return result.saved;
                        }
                      : undefined
                  }
                />
              )}
            </>
          )}
          {view === 'food' && (
            <section className='food-collection'>
              <div className='collection-heading'>
                <h2>
                  My Food <span>{notebookCount}</span>
                </h2>
              </div>
              <div className='collection-toolbar'>
                <div className='search-input collection-search'>
                  <Search size={19} />
                  <input
                    aria-label='Search My Food'
                    placeholder='Search restaurants, dishes or places…'
                    value={search}
                    onChange={(e) => setSearch(e.target.value)}
                  />
                  {search && (
                    <button
                      className='text-button'
                      aria-label='Clear food search'
                      onClick={() => setSearch('')}
                    >
                      <X size={16} />
                    </button>
                  )}
                </div>
                <FilterSelect
                  label='Cuisine'
                  ariaLabel='Filter by cuisine'
                  value={cuisine}
                  onChange={setCuisine}
                  options={[
                    { value: '', label: 'All cuisines' },
                    ...Array.from(
                      new Set(
                        [
                          ...foods.map((food) => food.cuisine),
                          ...unfinished.flatMap((submission) =>
                            submission.candidates.map(
                              (candidate) => candidate.cuisine
                            )
                          ),
                        ].filter((value): value is string => Boolean(value))
                      )
                    )
                      .sort()
                      .map((value) => ({ value, label: value })),
                  ]}
                />
              </div>
              <div className='notebook-actions-row'>
                <div
                  className='notebook-status-filters'
                  role='group'
                  aria-label='Filter food by status'
                >
                  {(
                    [
                      ['all', 'All', notebookCount],
                      ['favorites', 'Favourites', favoriteCount],
                      [
                        'review',
                        'Needs review',
                        unfinished.filter((item) => item.status === 'review')
                          .length,
                      ],
                      [
                        'fetching',
                        'Processing',
                        unfinished.filter((item) => item.status === 'fetching')
                          .length,
                      ],
                    ] as const
                  ).map(([status, label, total]) => (
                    <button
                      key={status}
                      className={
                        status === 'review'
                          ? 'notebook-review-filter'
                          : status === 'favorites'
                            ? 'notebook-favorites-filter'
                            : undefined
                      }
                      aria-pressed={collectionStatus === status}
                      onClick={() => setCollectionStatus(status)}
                    >
                      {status === 'favorites' && (
                        <Star size={12} aria-hidden='true' />
                      )}
                      {label}
                      <span>{total}</span>
                    </button>
                  ))}
                </div>
              </div>
              {(search || cuisine || collectionStatus !== 'all') && (
                <div className='collection-filter-summary'>
                  <span>
                    {visibleCount} of {notebookCount}{' '}
                    {notebookCount === 1 ? 'item' : 'items'}
                  </span>
                  <button
                    className='text-button'
                    onClick={() => {
                      setSearch('');
                      setCuisine('');
                      setCollectionStatus('all');
                    }}
                  >
                    Clear filters <X size={13} />
                  </button>
                </div>
              )}
              {visibleCount === 0 ? (
                <div className='empty-state'>
                  <Bookmark size={32} />
                  <h3>
                    {collectionStatus === 'favorites' && !favoriteCount
                      ? 'No favourites yet.'
                      : notebookCount
                        ? 'No items match.'
                        : 'Your next meal starts with a find.'}
                  </h3>
                  <p>
                    {collectionStatus === 'favorites' && !favoriteCount
                      ? 'Use the star on a saved food to keep your favourites together.'
                      : notebookCount
                        ? 'Try another search, cuisine or status.'
                        : 'Add a post, review the food details, and save your first option.'}
                  </p>
                  {!notebookCount && (
                    <button className='primary-button' onClick={reset}>
                      Add a post <Plus size={16} />
                    </button>
                  )}
                </div>
              ) : (
                <div className='food-grid'>
                  {notebookItems.map((item) => {
                    if ('status' in item) {
                      const submission = item;
                      return (
                    <button
                      type='button'
                      className={`food-card submission-food-card submission-${submission.status}`}
                      key={`submission-${submission.id}`}
                      onClick={() => open(submission)}
                    >
                      <div className='submission-card-top'>
                        <span className='eyebrow'>
                          <Instagram size={14} /> INSTAGRAM POST
                        </span>
                        <span
                          className={`notebook-status-tag status-${submission.status}`}
                        >
                          {submission.status === 'fetching' && (
                            <RefreshCw
                              size={12}
                              className='spin'
                              aria-hidden='true'
                            />
                          )}
                          {submission.status === 'review'
                            ? 'Needs review'
                            : submissionProgress(submission.processing_stage)
                                .label}
                        </span>
                      </div>
                      <h2>
                        {submission.candidates.find(
                          (candidate) => candidate.restaurant
                        )?.restaurant ||
                          `Instagram ${submission.source_url.split('/')[3]} ${submission.source_url.split('/')[4]}`}
                      </h2>
                      <p className='submission-card-description'>
                        {submission.status === 'review'
                          ? 'Your food details are ready. Check and edit them before saving.'
                          : 'Your link is saved. We’re gathering the food details.'}
                      </p>
                      <div className='submission-card-candidates'>
                        {submission.candidates
                          .slice(0, 2)
                          .flatMap((candidate) =>
                            candidate.dishes
                              .slice(0, 2)
                              .map((dish, index) => (
                                <span key={`${candidate.id}-${index}`}>
                                  {dish.name}
                                </span>
                              ))
                          )}
                      </div>
                      <div className='food-card-footer'>
                        <span>
                          {new Date(submission.created_at).toLocaleDateString()}
                          {submission.attempt_number
                            ? ` · Attempt ${submission.attempt_number}`
                            : ''}
                        </span>
                        <strong>
                          {submission.status === 'review'
                            ? 'Review details'
                            : 'View progress'}{' '}
                          <ArrowRight size={14} />
                        </strong>
                      </div>
                    </button>
                      );
                    }
                    const f = item;
                    return editingFood?.id === f.id ? (
                      <FoodEditor
                        key={f.id}
                        food={editingFood}
                        signedIn={!!user}
                        onSaved={(updated) => {
                          setFoods((items) =>
                            items.map((food) =>
                              food.id === updated.id
                                ? withPendingFavorite({ ...updated, favorite: food.favorite })
                                : food
                            )
                          );
                          setEditingFood(null);
                          setNotice(
                            user
                              ? 'Food details updated.'
                              : 'Food details updated in this browser only.'
                          );
                        }}
                        onError={setError}
                        onCancel={() => {
                          setEditingFood(null);
                          setError('');
                        }}
                      />
                    ) : (
                      <article className='food-card' key={f.id}>
                        <div className='food-card-meta'>
                          <span className='eyebrow'>
                            <Utensils size={14} />{' '}
                            {f.cuisine || 'YOUR FOOD FIND'}
                          </span>
                          {f.saved_from_forum && (
                            <span
                              className='food-community-tag'
                              title={`Shared by ${f.saved_from_forum.author_name}`}
                            >
                              <MessagesSquare size={12} aria-hidden='true' />
                              From community
                            </span>
                          )}
                        </div>
                        <div className='food-card-actions'>
                          <button
                            type='button'
                            className={`food-favorite-button${f.favorite ? ' is-favorite' : ''}`}
                            aria-label={`${f.favorite ? 'Remove' : 'Add'} ${f.restaurant || 'food'} ${f.favorite ? 'from' : 'to'} favourites`}
                            aria-pressed={!!f.favorite}
                            aria-busy={savingFavorites.has(f.id)}
                            title={
                              !user
                                ? 'Sign in to save favourites'
                                : f.favorite
                                ? 'Remove from favourites'
                                : 'Add to favourites'
                            }
                            onClick={() => toggleFavorite(f)}
                          >
                            <Star
                              size={18}
                              fill={f.favorite ? 'currentColor' : 'none'}
                              strokeWidth={1.6}
                              aria-hidden='true'
                            />
                          </button>
                          <button
                            className='text-button food-edit-button'
                            aria-label={`Edit ${f.restaurant || 'food'}`}
                            onClick={() => {
                              setEditingFood(f);
                              setError('');
                              setNotice('');
                            }}
                          >
                            <Pencil size={14} /> Edit
                          </button>
                        </div>
                        <h2>{f.restaurant}</h2>
                        <p className='food-location'>
                          {f.location || 'Location not recorded'}
                        </p>
                        <ul>
                          {f.dishes.map((d, i) => (
                            <li key={i}>
                              <span>{d.name}</span>
                              {d.price !== null && (
                                <strong>
                                  {d.currency ? `${d.currency} ` : ''}
                                  {d.price}
                                  {!d.currency && (
                                    <small> · currency unknown</small>
                                  )}
                                </strong>
                              )}
                            </li>
                          ))}
                        </ul>
                        {f.dishes.length === 0 && (
                          <p className='field-hint'>
                            No dishes recorded. Revisit the source for
                            inspiration.
                          </p>
                        )}
                        <div className='food-card-footer'>
                          <span>
                            <Check size={12} />{' '}
                            {f.saved_from_forum && !f.reviewed
                              ? 'Saved from community'
                              : 'Reviewed by you'}
                          </span>
                          <a
                            href={f.source_url}
                            target='_blank'
                            rel='noreferrer'
                          >
                            Source post <ArrowUpRight size={14} />
                          </a>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </section>
          )}
          <footer className='page-footer'>
            <span>Made for the places you don’t want to forget.</span>
            <span>
              CRAVELOG
            </span>
          </footer>
        </main>
      </div>
    </div>
  );
}
