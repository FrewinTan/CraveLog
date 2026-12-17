import { useEffect, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import {
  ArrowBigDown,
  ArrowLeft,
  ArrowRight,
  ArrowBigUp,
  ArrowUpRight,
  Bookmark,
  Check,
  ChevronRight,
  Clock3,
  Globe,
  Instagram,
  Leaf,
  Link as LinkIcon,
  Mail,
  MessageCircle,
  MessagesSquare,
  MoreHorizontal,
  Plus,
  Pencil,
  RefreshCw,
  Search,
  Send,
  Share2,
  Trash2,
  TrendingUp,
  Utensils,
  X,
} from 'lucide-react';
import { api, ApiError } from './lib/api';
import type { Food, User } from './lib/api';
import {
  forumPostId,
  mergeById,
  forumShareLinks,
  visibleThreadComments,
} from './lib/forum';
import type {
  ForumComment,
  ForumFeed,
  ForumPost,
  ForumThread,
  SharedFood,
} from './lib/forum';
import './forum.css';
import { VoteQueue } from './lib/voting';
import FilterSelect from './FilterSelect';
import PostEditor from './PostEditor';
import { PendingRequests } from './lib/pendingRequests';

function date(value: string) {
  return new Date(value).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
  });
}

function relativeTime(value: string) {
  const minutes = Math.max(
    0,
    Math.floor((Date.now() - new Date(value).getTime()) / 60000)
  );
  if (minutes < 1) return 'Just now';
  if (minutes < 60) return `${minutes} min. ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} hr. ago`;
  const days = Math.floor(hours / 24);
  return days < 30 ? `${days} ${days === 1 ? 'day' : 'days'} ago` : date(value);
}

const count = (value: number) =>
  new Intl.NumberFormat('en', {
    notation: 'compact',
    maximumFractionDigits: 1,
  }).format(value);

function Collection({
  foods,
  preview = false,
  renderSave,
}: {
  foods: SharedFood[];
  preview?: boolean;
  renderSave?: (index: number) => ReactNode;
}) {
  return (
    <div className={`shared-collection ${preview ? 'collection-preview' : ''}`}>
      {(preview ? foods.slice(0, 3) : foods).map((food, index) => (
        <article className='shared-find' key={`${food.source_url}-${index}`}>
          <div>
            <h4>{food.restaurant}</h4>
            <p>
              {food.location || food.cuisine || 'A place worth remembering'}
            </p>
            {!preview && food.dishes.length > 0 && (
              <ul>
                {food.dishes.map((dish, i) => (
                  <li key={i}>
                    <span>{dish.name}</span>
                    {dish.price !== null && (
                      <span>
                        {dish.currency ? `${dish.currency} ` : ''}
                        {dish.price}
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
            {(!preview || renderSave) && <footer className='shared-find-actions'>
              {!preview && <a className='shared-find-source' href={food.source_url} target='_blank' rel='noreferrer'>
                <Instagram size={15} aria-hidden='true' /><span>View original post</span><ArrowUpRight size={13} aria-hidden='true' />
              </a>}
              {renderSave && <div className='shared-find-save'>{renderSave(index)}</div>}
            </footer>}
          </div>
        </article>
      ))}
      {preview && foods.length > 3 && (
        <span className='more-finds'>+{foods.length - 3} more finds</span>
      )}
    </div>
  );
}

export default function Forum({
  active,
  user,
  foods,
  signIn,
  onAddFood,
  onFoodSaved,
}: {
  active: boolean;
  user: User | null;
  foods: Food[];
  signIn: () => void;
  onAddFood: () => void;
  onFoodSaved: (food: Food) => void;
}) {
  const [postId, setPostId] = useState(() => forumPostId(window.location.hash));
  const [posts, setPosts] = useState<ForumPost[]>([]);
  const [thread, setThread] = useState<ForumThread | null>(null);
  const [feedMore, setFeedMore] = useState(false);
  const [feedOffset, setFeedOffset] = useState(0);
  const [commentOffset, setCommentOffset] = useState(0);
  const [sort, setSort] = useState<'new' | 'top'>('new');
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  useEffect(() => {
    if (!active || postId || search.trim() === query) return;
    const timer = setTimeout(() => setQuery(search.trim()), 350);
    return () => clearTimeout(timer);
  }, [search, query, postId, active]);
  const [loading, setLoading] = useState(true);
  const [moreLoading, setMoreLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [sharing, setSharing] = useState<ForumPost | null>(null);
  const [shareNotice, setShareNotice] = useState('');
  const shareDialog = useRef<HTMLDialogElement>(null);
  const [action, setAction] = useState('');
  const [editingPost, setEditingPost] = useState<string | null>(null);
  const [savingFinds, setSavingFinds] = useState<Set<string>>(() => new Set());
  const saveRequests = useRef(new Set<string>());
  const [votingPosts, setVotingPosts] = useState<Set<string>>(() => new Set());
  const voteQueue = useRef<VoteQueue | null>(null);
  if (!voteQueue.current)
    voteQueue.current = new VoteQueue(
      (id, value) => api<ForumPost>(`/forum/posts/${id}/vote`, { value }),
      updateVote,
      (err) =>
        setError(
          err instanceof Error
            ? err.message
            : 'Your vote could not be saved. Please try again.'
        ),
      setVotingPosts
    );
  const [composing, setComposing] = useState(
    () => !!user && window.location.hash === '#/forum/new'
  );
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [comment, setComment] = useState('');
  const [replyTo, setReplyTo] = useState<ForumComment | null>(null);
  const [commentSearch, setCommentSearch] = useState('');
  const [commentSort, setCommentSort] = useState<'oldest' | 'newest'>('oldest');
  const [commentExpanded, setCommentExpanded] = useState(false);
  const commentInput = useRef<HTMLTextAreaElement>(null);
  const generation = useRef(0);
  const pendingReads = useRef(new PendingRequests());
  const lastFeed = useRef<{ key: string; at: number } | null>(null);

  useEffect(() => {
    const changed = () => {
      setPostId(forumPostId(window.location.hash));
      if (window.location.hash === '#/forum/new' && user) setComposing(true);
    };
    window.addEventListener('hashchange', changed);
    return () => window.removeEventListener('hashchange', changed);
  }, []);

  async function load(more = false) {
    if (!active) return;
    const current = ++generation.current;
    if (more) setMoreLoading(true);
    else setLoading(true);
    setError('');
    try {
      if (postId) {
        const path = `/forum/posts/${postId}?offset=${more ? commentOffset : 0}`;
        const result = await pendingReads.current.read(path, () => api<ForumThread>(path));
        if (current !== generation.current) return;
        setThread((previous) => ({
          ...result,
          post: voteQueue.current?.withPendingVote(result.post) ?? result.post,
          comments:
            more && previous?.post.id === postId
              ? mergeById(previous.comments, result.comments)
              : result.comments,
        }));
        setCommentOffset(
          (previous) => (more ? previous : 0) + result.comments.length
        );
      } else {
        const path = `/forum/posts?sort=${sort}&q=${encodeURIComponent(query)}&offset=${more ? feedOffset : 0}`;
        const result = await pendingReads.current.read(path, () => api<ForumFeed>(path));
        if (current !== generation.current) return;
        const received = result.posts.map((post) => voteQueue.current?.withPendingVote(post) ?? post);
        setPosts((previous) =>
          more
            ? mergeById(previous, received)
            : received
        );
        setFeedOffset(
          (previous) => (more ? previous : 0) + result.posts.length
        );
        setFeedMore(result.has_more);
        lastFeed.current = { key: `${sort}:${query}`, at: Date.now() };
      }
    } catch (err) {
      if (current === generation.current) {
        setError((err as Error).message);
        if (postId && err instanceof ApiError && err.status === 404) {
          setThread(null); setPosts((items) => items.filter((post) => post.id !== postId)); lastFeed.current = null;
        }
      }
    } finally {
      if (current === generation.current) {
        setLoading(false);
        setMoreLoading(false);
      }
    }
  }
  useEffect(() => {
    if (!active) { setSharing(null); return; }
    if (postId) {
      setThread((previous) => {
        if (previous?.post.id === postId) return previous;
        const known = posts.find((post) => post.id === postId);
        return known ? { post: known, comments: [], has_more: false } : null;
      });
    } else setThread(null);
    setComment(''); setReplyTo(null); setNotice(''); setCommentSearch('');
    setCommentExpanded(false); setEditingPost(null);
    const recentFeed = !postId && lastFeed.current?.key === `${sort}:${query}` && Date.now() - lastFeed.current.at < 30000;
    if (recentFeed) setLoading(false); else void load();
    return () => { generation.current++; };
  }, [postId, sort, query, active]);

  useEffect(() => { if (active) window.scrollTo(0, 0); }, [postId, active]);

  useEffect(() => {
    if (replyTo) {
      setCommentExpanded(true);
      commentInput.current?.focus();
    }
  }, [replyTo]);

  function open(id: string) {
    window.location.hash = `/forum/posts/${id}`;
    setComposing(false);
  }
  function back() {
    window.location.hash = '/forum';
  }
  function compose() {
    if (!user) {
      signIn();
      return;
    }
    setComposing(true);
    setNotice('');
    setError('');
  }
  function updateVote(post: ForumPost) {
    // A delayed vote response must not replace a newly edited title or description.
    const vote = { score: post.score, my_vote: post.my_vote };
    setPosts((items) => items.map((item) => item.id === post.id ? { ...item, ...vote } : item));
    setThread((previous) => previous?.post.id === post.id ? { ...previous, post: { ...previous.post, ...vote } } : previous);
  }
  function vote(post: ForumPost, value: -1 | 1) {
    if (!user) {
      signIn();
      return;
    }
    setError('');
    voteQueue.current?.choose(post, value);
  }
  async function saveFind(post: ForumPost, index: number) {
    if (!user) { signIn(); return; }
    const key = `forum:${post.id}:${index}`;
    if (saveRequests.current.has(key) || foods.some((food) => food.candidate_id === key)) return;
    saveRequests.current.add(key); setSavingFinds(new Set(saveRequests.current)); setError('');
    try {
      const food = await api<Food>(`/forum/posts/${post.id}/save`, { food_index: index });
      onFoodSaved(food); setNotice('Saved to My Food. You can edit your copy there.');
    } catch (err) { setError((err as Error).message); }
    finally { saveRequests.current.delete(key); setSavingFinds(new Set(saveRequests.current)); }
  }
  function saveControl(post: ForumPost) {
    return (index: number) => {
      const key = `forum:${post.id}:${index}`;
      const saved = foods.some((food) => food.candidate_id === key);
      const saving = savingFinds.has(key);
      if (saved) return <span className='forum-save-find is-saved' aria-label={`${post.collection[index].restaurant} is saved in My Food`}><Bookmark size={16} fill='currentColor' strokeWidth={1.6} aria-hidden='true' />Saved to My Food</span>;
      return <button className='forum-save-find' disabled={saving}
        aria-label={`Save ${post.collection[index].restaurant} to My Food`}
        onClick={() => void saveFind(post, index)}>
        {saving ? <RefreshCw size={15} className='spin' /> : <Bookmark size={16} strokeWidth={1.6} aria-hidden='true' />}
        {saving ? 'Saving…' : 'Save to My Food'}
      </button>;
    };
  }
  async function publish(event: FormEvent) {
    event.preventDefault();
    if (!user || action || moreLoading) return;
    setAction('publish');
    setError('');
    try {
      const post = await api<ForumPost>('/forum/posts', {
        title: title.trim(),
        body: body.trim(),
        food_ids: selected,
      });
      setTitle('');
      setBody('');
      setSelected([]);
      lastFeed.current = null;
      setThread({ post, comments: [], has_more: false });
      open(post.id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setAction('');
    }
  }
  async function discuss(event: FormEvent) {
    event.preventDefault();
    if (!user) {
      signIn();
      return;
    }
    if (!postId || !thread || action || moreLoading) return;
    setAction('comment');
    setError('');
    try {
      const result = await api<ForumComment>(
        `/forum/posts/${postId}/comments`,
        { body: comment.trim(), parent_id: replyTo?.id ?? null }
      );
      setThread((previous) =>
        previous?.post.id === postId
          ? {
              ...previous,
              comments: mergeById(previous.comments, [result]),
              post: {
                ...previous.post,
                comment_count: previous.post.comment_count + Number(!previous.comments.some((item) => item.id === result.id)),
              },
            }
          : previous
      );
      lastFeed.current = null;
      setPosts((items) => items.map((post) => post.id === postId ? { ...post, comment_count: post.comment_count + 1 } : post));
      setComment('');
      setReplyTo(null);
      setCommentExpanded(false);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setAction('');
    }
  }
  async function saveEditedPost(post: ForumPost, title: string, body: string) {
    if (action) throw new Error('Please wait for the current action to finish.');
    setAction(`edit-${post.id}`);
    try {
      const updated = await api<ForumPost>(`/forum/posts/${post.id}/edit`, { title, body });
      const text = { title: updated.title, body: updated.body };
      setPosts((items) => items.map((item) => item.id === post.id ? { ...item, ...text } : item));
      setThread((previous) => previous?.post.id === post.id ? { ...previous, post: { ...previous.post, ...text } } : previous);
      setEditingPost(null); setNotice('Post updated.');
    } finally { setAction(''); }
  }
  function postText(post: ForumPost, detail = false) {
    if (editingPost === post.id) return <PostEditor key={post.id} post={post} onSave={(title, body) => saveEditedPost(post, title, body)} onCancel={() => setEditingPost(null)} />;
    return <><h2>{detail ? post.title : <a href={`#/forum/posts/${post.id}`}>{post.title}</a>}</h2>{post.body && <p className={detail ? 'forum-body' : 'forum-excerpt'}>{post.body}</p>}</>;
  }
  async function remove(kind: 'posts' | 'comments', id: string) {
    if (action || moreLoading) return;
    setAction(`delete-${id}`);
    setError('');
    try {
      await api(`/forum/${kind}/${id}/delete`, {});
      lastFeed.current = null;
      if (kind === 'posts') {
        setPosts((items) => items.filter((p) => p.id !== id));
        if (forumPostId(window.location.hash) === id) back();
      } else
        setThread((previous) =>
          previous?.post.id === postId
            ? {
                ...previous,
                post: {
                  ...previous.post,
                  comment_count: Math.max(0, previous.post.comment_count - 1),
                },
                comments: previous.comments.map((c) =>
                  c.id === id
                    ? {
                        ...c,
                        body: '[deleted]',
                        is_deleted: true,
                        author_name: 'Deleted',
                        author_id: null,
                      }
                    : c
                ),
              }
            : previous
        );
      if (replyTo?.id === id) setReplyTo(null);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setAction('');
    }
  }
  function discussionUrl(post: ForumPost) {
    return `${window.location.origin}${window.location.pathname}#/forum/posts/${post.id}`;
  }
  useEffect(() => {
    if (sharing) shareDialog.current?.showModal();
    else shareDialog.current?.close();
  }, [sharing]);
  useEffect(() => {
    setSharing(null);
  }, [postId]);
  async function share(post: ForumPost, inDialog = false) {
    const url = discussionUrl(post);
    try {
      await navigator.clipboard.writeText(url);
      if (inDialog) setShareNotice('Link copied.');
      else setNotice('Discussion link copied.');
    } catch {
      if (inDialog) setShareNotice('Select the link and copy it to share.');
      else setNotice(`Discussion link: ${url}`);
    }
  }
  function votes(post: ForumPost) {
    return (
      <div
        className='forum-votes'
        role='group'
        aria-label='Post voting'
        aria-busy={votingPosts.has(post.id)}
      >
        <button
          aria-label={`Upvote ${post.title}`}
          aria-pressed={post.my_vote === 1}
          className={`vote-up${post.my_vote === 1 ? ' vote-active' : ''}`}
          onClick={() => void vote(post, 1)}
        >
          <ArrowBigUp size={20} />
        </button>
        <strong aria-label={`Score ${post.score}`}>{count(post.score)}</strong>
        <button
          aria-label={`Downvote ${post.title}`}
          aria-pressed={post.my_vote === -1}
          className={`vote-down${post.my_vote === -1 ? ' vote-active' : ''}`}
          onClick={() => void vote(post, -1)}
        >
          <ArrowBigDown size={20} />
        </button>
      </div>
    );
  }
  function postMeta(post: ForumPost, detail = false) {
    return (
      <div className={`forum-post-meta${detail ? ' forum-thread-meta' : ''}`}>
        {detail && (
          <button
            className='forum-thread-back'
            aria-label='Back to discussions'
            onClick={back}
          >
            <ArrowLeft size={18} />
          </button>
        )}
        <span className='forum-author-avatar' aria-hidden='true'>
          <Utensils size={14} />
        </span>
        {detail ? (
          <div className='forum-thread-byline'>
            <div>
              <strong>CraveLog Community</strong>
              <span aria-hidden='true'>·</span>
              <time
                dateTime={post.created_at}
                title={new Date(post.created_at).toLocaleString()}
              >
                {relativeTime(post.created_at)}
              </time>
            </div>
            <span>{post.author_name}</span>
          </div>
        ) : (
          <>
            <span className='forum-author-name'>{post.author_name}</span>
            <span className='forum-meta-dot' aria-hidden='true'>
              ·
            </span>
            <time
              dateTime={post.created_at}
              title={new Date(post.created_at).toLocaleString()}
            >
              {relativeTime(post.created_at)}
            </time>
          </>
        )}
        <div className='forum-post-tools'>

          <details className='forum-post-menu'>
            <summary aria-label={`More options for ${post.title}`}>
              <MoreHorizontal size={18} />
            </summary>
            <div className='forum-menu-items'>
              {user?.id === post.author_id && <button disabled={!!action || moreLoading} onClick={(event) => {
                event.currentTarget.closest('details')?.removeAttribute('open');
                setEditingPost(post.id); setNotice('');
              }}><Pencil size={14} /> Edit post</button>}

              <button
                onClick={(event) => {
                  event.currentTarget
                    .closest('details')
                    ?.removeAttribute('open');
                  void share(post);
                }}
              >
                <Share2 size={14} /> Copy link
              </button>
              {user?.id === post.author_id && (
                <button
                  className='forum-delete'
                  disabled={!!action || moreLoading}
                  onClick={(event) => {
                    event.currentTarget
                      .closest('details')
                      ?.removeAttribute('open');
                    void remove('posts', post.id);
                  }}
                >
                  <Trash2 size={14} /> Remove post
                </button>
              )}
            </div>
          </details>
        </div>
      </div>
    );
  }
  function postActions(post: ForumPost, detail = false) {
    return (
      <div className='forum-post-footer'>
        {votes(post)}
        <button
          className='forum-action-pill'
          aria-label={`${post.comment_count} comments on ${post.title}`}
          onClick={() => {
            if (!detail) open(post.id);
            else
              document
                .getElementById('discussion-title')
                ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }}
        >
          <MessageCircle size={17} />
          <span>{count(post.comment_count)}</span>
        </button>
        <button
          className='forum-action-pill'
          aria-haspopup='dialog'
          onClick={() => {
            setShareNotice('');
            setSharing(post);
          }}
        >
          <Share2 size={17} /> Share
        </button>
      </div>
    );
  }
  const current = thread?.post.id === postId ? thread : null;
  const shareLinks = sharing
    ? forumShareLinks(discussionUrl(sharing), sharing.title)
    : null;
  const visibleComments = visibleThreadComments(
    current?.comments ?? [],
    commentSearch,
    commentSort
  );
  return (
    <div className={`forum-layout${postId ? ' forum-thread-layout' : ''}`} hidden={!active}>
      <dialog
        ref={shareDialog}
        className='forum-share-dialog'
        aria-labelledby='forum-share-heading'
        onClose={() => setSharing(null)}
        onClick={(event) => {
          if (event.target === event.currentTarget) {
            const bounds = event.currentTarget.getBoundingClientRect();
            if (
              event.clientX < bounds.left ||
              event.clientX > bounds.right ||
              event.clientY < bounds.top ||
              event.clientY > bounds.bottom
            )
              setSharing(null);
          }
        }}
      >
        {sharing && shareLinks && (
          <>
            <header>
              <h2 id='forum-share-heading'>Share this collection</h2>
              <button
                className='text-button'
                aria-label='Close share menu'
                onClick={() => setSharing(null)}
              >
                <X size={20} />
              </button>
            </header>
            <p className='forum-share-title'>{sharing.title}</p>
            <div className='forum-share-options'>
              <a
                href={shareLinks.whatsapp}
                target='_blank'
                rel='noopener noreferrer'
              >
                <span className='share-option-icon'>
                  <MessageCircle size={22} />
                </span>
                WhatsApp
                <ArrowUpRight size={15} />
              </a>
              <a
                href={shareLinks.telegram}
                target='_blank'
                rel='noopener noreferrer'
              >
                <span className='share-option-icon'>
                  <Send size={22} />
                </span>
                Telegram
                <ArrowUpRight size={15} />
              </a>
              <a href={shareLinks.email}>
                <span className='share-option-icon'>
                  <Mail size={22} />
                </span>
                Email
                <ArrowUpRight size={15} />
              </a>
              {typeof navigator.share === 'function' && (
                <button
                  onClick={() => {
                    void navigator
                      .share({
                        title: sharing.title,
                        url: discussionUrl(sharing),
                      })
                      .catch((err: unknown) => {
                        if (
                          !(
                            err instanceof DOMException &&
                            err.name === 'AbortError'
                          )
                        )
                          setShareNotice(
                            'Could not open device sharing. Choose an option above or copy the link.'
                          );
                      });
                  }}
                >
                  <span className='share-option-icon'>
                    <Share2 size={22} />
                  </span>
                  More apps
                  <ChevronRight size={15} />
                </button>
              )}
            </div>
            <div className='forum-share-link'>
              <input
                aria-label='Discussion link'
                value={discussionUrl(sharing)}
                readOnly
                onFocus={(event) => event.target.select()}
              />
              <button
                className='secondary-button'
                onClick={() => {
                  void share(sharing, true);
                }}
              >
                <LinkIcon size={15} />
                Copy link
              </button>
            </div>
            {shareNotice && (
              <p className='forum-share-notice' role='status'>
                {shareNotice}
              </p>
            )}
          </>
        )}
      </dialog>
      {!postId && (
        <header className='community-page-heading'>
          <h1>Community</h1>
        </header>
      )}
      <section className='forum-main' aria-label='Food community' aria-busy={loading}>
        {!postId && (
          <div className='forum-feed-controls'>
            <div className='forum-feed-actions'>
              <form
                className='forum-discovery-search'
                role='search'
                onSubmit={(event) => {
                  event.preventDefault();
                  setQuery(search.trim());
                }}
              >
                <Search size={19} aria-hidden='true' />
                <input
                  aria-label='Search discussions'
                  placeholder='Search collections, restaurants or places'
                  value={search}
                  maxLength={200}
                  onChange={(event) => setSearch(event.target.value)}
                />
                {loading && !!search.trim() && <RefreshCw size={15} className='spin forum-search-progress' aria-label='Searching discussions' />}
                {(search || query) && (
                  <button
                    type='button'
                    className='forum-search-clear'
                    aria-label='Clear discussion search'
                    onClick={() => {
                      setSearch('');
                      setQuery('');
                    }}
                  >
                    <X size={15} />
                  </button>
                )}
              </form>
              <button
                className='primary-button forum-create-collection'
                disabled={composing || !!action}
                onClick={compose}
              >
                <MessagesSquare size={16} />
                Share a collection
              </button>
            </div>
            <div className='forum-feed-navigation'>
              <div
                className='forum-feed-tabs'
                role='group'
                aria-label='Sort discussions'
              >
                <button
                  aria-pressed={sort === 'new'}
                  onClick={() => setSort('new')}
                >
                  <Clock3 size={15} />
                  Newest
                </button>
                <button
                  aria-pressed={sort === 'top'}
                  onClick={() => setSort('top')}
                >
                  <TrendingUp size={15} />
                  Top collections
                </button>
              </div>
              <button
                className='forum-feed-refresh'
                disabled={loading || moreLoading}
                onClick={() => void load()}
                aria-label='Refresh discussions'
              >
                <RefreshCw size={14} className={loading ? 'spin' : undefined} />
                <span>Refresh</span>
              </button>
            </div>
            {query && (
              <div className='forum-query-summary'>
                <span>Results for “{query}”</span>
                <button
                  className='text-button'
                  onClick={() => {
                    setSearch('');
                    setQuery('');
                  }}
                >
                  Clear search <X size={13} />
                </button>
              </div>
            )}
          </div>
        )}
        {error && (
          <div className='message error' role='alert'>
            {error}
            <button className='text-button' onClick={() => void load()}>
              Refresh
            </button>
          </div>
        )}
        {notice && (
          <div className='message success' role='status'>
            <Check size={16} />
            {notice}
          </div>
        )}
        {composing && (
          <section
            className='forum-composer'
            aria-labelledby='share-collection-title'
          >
            <header>
              <div>
                <span className='eyebrow'>YOUR FINDS, THEIR NEXT MEAL</span>
                <h2 id='share-collection-title'>Share a collection.</h2>
              </div>
              <button
                className='text-button'
                aria-label='Close composer'
                disabled={!!action || moreLoading}
                onClick={() => setComposing(false)}
              >
                <X size={20} />
              </button>
            </header>
            {!foods.length ? (
              <div className='forum-no-food'>
                <Bookmark size={25} />
                <h3>Your collection starts with a find.</h3>
                <p>
                  Save a reviewed food option to My Food, then share it here.
                </p>
                <button className='primary-button' onClick={onAddFood}>
                  Add a food find <Plus size={15} />
                </button>
              </div>
            ) : (
              <form onSubmit={publish}>
                <fieldset disabled={!!action || moreLoading}>
                  <label htmlFor='forum-title'>Collection title</label>
                  <input
                    id='forum-title'
                    value={title}
                    onChange={(e) => setTitle(e.target.value)}
                    required
                    minLength={3}
                    maxLength={160}
                    placeholder='e.g. My favourite weekend brunch spots'
                  />
                  <label htmlFor='forum-body'>
                    Tell us about your finds{' '}
                    <span className='optional-label'>(optional)</span>
                  </label>
                  <textarea
                    id='forum-body'
                    value={body}
                    onChange={(e) => setBody(e.target.value)}
                    maxLength={5000}
                    placeholder='What makes these places worth a visit? Ask the community a question, too.'
                  />
                  <div className='collection-pick-heading'>
                    <label>Select from My Food</label>
                    <span>{selected.length} / 20 selected</span>
                  </div>
                  <div className='collection-picker'>
                    {foods.map((food) => (
                      <label
                        key={food.id}
                        className={
                          selected.includes(food.id)
                            ? 'pick-food picked'
                            : 'pick-food'
                        }
                      >
                        <input
                          type='checkbox'
                          checked={selected.includes(food.id)}
                          disabled={
                            !selected.includes(food.id) && selected.length >= 20
                          }
                          onChange={(e) =>
                            setSelected((ids) =>
                              e.target.checked
                                ? [...ids, food.id]
                                : ids.filter((id) => id !== food.id)
                            )
                          }
                        />
                        <span>
                          <strong>{food.restaurant}</strong>
                          <small>
                            {food.location || food.cuisine || 'Saved food find'}
                          </small>
                        </span>
                        <Utensils size={15} />
                      </label>
                    ))}
                  </div>
                  {selected.length > 0 && (
                    <details className='forum-preview'>
                      <summary>
                        Preview the {selected.length} shared{' '}
                        {selected.length === 1 ? 'find' : 'finds'}
                      </summary>
                      <Collection
                        foods={selected.flatMap((id) => {
                          const food = foods.find((item) => item.id === id);
                          return food
                            ? [
                                {
                                  ...food,
                                  restaurant: food.restaurant ?? 'Food find',
                                },
                              ]
                            : [];
                        })}
                      />
                    </details>
                  )}
                  <p className='forum-public-note'>
                    <Globe size={15} />
                    Your selected food details and username will be public.
                    Your full notebook stays private.
                  </p>
                  <button
                    className='primary-button'
                    disabled={
                      !selected.length ||
                      title.trim().length < 3 ||
                      !!action ||
                      moreLoading
                    }
                    type='submit'
                  >
                    {action === 'publish' ? (
                      <>
                        <RefreshCw size={15} className='spin' /> Publishing…
                      </>
                    ) : (
                      <>
                        Post collection <ArrowUpRight size={15} />
                      </>
                    )}
                  </button>
                </fieldset>
              </form>
            )}
          </section>
        )}
        {loading && (postId ? !current : !posts.length) ? (
          <div className='forum-loading' role='status'>
            <RefreshCw size={22} className='spin' /> Loading discussions…
          </div>
        ) : postId ? (
          current && (
            <>
              <article className='forum-post forum-detail'>
                <div className='forum-post-content'>
                  {postMeta(current.post, true)}
                  {postText(current.post, true)}
                  <Collection foods={current.post.collection} renderSave={saveControl(current.post)} />
                  {postActions(current.post, true)}
                </div>
              </article>
              <section
                className='forum-discussion'
                aria-labelledby='discussion-title'
              >
                <h3 id='discussion-title' className='forum-sr-only'>
                  Comments ({current.post.comment_count})
                </h3>
                {user ? (
                  <form
                    className={`comment-form thread-comment-form${commentExpanded ? ' comment-expanded' : ''}`}
                    onSubmit={discuss}
                  >
                    <label
                      className={replyTo ? '' : 'forum-sr-only'}
                      htmlFor='forum-comment'
                    >
                      {replyTo
                        ? `Replying to ${replyTo.author_name}`
                        : 'Join the conversation'}
                    </label>
                    <textarea
                      ref={commentInput}
                      id='forum-comment'
                      value={comment}
                      maxLength={3000}
                      required
                      disabled={loading || !!action || moreLoading}
                      onFocus={() => setCommentExpanded(true)}
                      onChange={(e) => setComment(e.target.value)}
                      placeholder={
                        replyTo
                          ? `Reply to ${replyTo.author_name}`
                          : 'Join the conversation'
                      }
                    />
                    {commentExpanded && (
                      <div className='thread-composer-actions'>
                        <button
                          type='button'
                          className='text-button'
                          disabled={loading || !!action || moreLoading}
                          onClick={() => {
                            setReplyTo(null);
                            setComment('');
                            setCommentExpanded(false);
                          }}
                        >
                          Cancel
                        </button>
                        <button
                          className='primary-button'
                          disabled={loading || !comment.trim() || !!action || moreLoading}
                        >
                          {action === 'comment'
                            ? 'Posting…'
                            : replyTo
                              ? 'Post reply'
                              : 'Comment'}
                        </button>
                      </div>
                    )}
                  </form>
                ) : (
                  <button className='thread-join-conversation' onClick={signIn}>
                    Join the conversation
                  </button>
                )}
                <div className='thread-comment-toolbar'>
                  <div className='thread-comment-search'>
                    <Search size={19} aria-hidden='true' />
                    <input
                      aria-label='Search loaded comments'
                      placeholder='Search comments'
                      value={commentSearch}
                      maxLength={200}
                      onChange={(event) => setCommentSearch(event.target.value)}
                    />
                    {commentSearch && (
                      <button
                        className='text-button'
                        aria-label='Clear comment search'
                        onClick={() => setCommentSearch('')}
                      >
                        <X size={16} />
                      </button>
                    )}
                  </div>
                  <FilterSelect
                    label='Sort by'
                    ariaLabel='Sort comments'
                    value={commentSort}
                    onChange={(value) =>
                      setCommentSort(value as typeof commentSort)
                    }
                    options={[
                      { value: 'oldest', label: 'Oldest' },
                      { value: 'newest', label: 'Newest' },
                    ]}
                  />
                </div>
                {current.has_more && (
                  <p className='thread-loaded-note'>
                    Sorting and search apply to loaded comments. Load more below
                    to see older or newer replies.
                  </p>
                )}
                {!!current.comments.length && !visibleComments.length && (
                  <p className='forum-quiet'>
                    No loaded comments match your search.
                  </p>
                )}
                {loading && <p className='forum-quiet' role='status'>Loading comments…</p>}
                {!loading && !current.comments.length && (
                  <p className='forum-quiet'>
                    No comments yet. Be the first to share a thought.
                  </p>
                )}
                <div className='forum-comments'>
                  {visibleComments.map(({ comment: item, depth }) => (
                    <article
                      key={item.id}
                      className={`forum-comment ${item.is_deleted ? 'comment-deleted' : ''}`}
                      style={{ marginLeft: `${Math.min(depth, 5) * 20}px` }}
                    >
                      <div className='comment-meta'>
                        <span className='comment-avatar'>
                          {item.author_name.charAt(0).toUpperCase()}
                        </span>
                        <strong>{item.author_name}</strong>
                        <span aria-hidden='true'>·</span>
                        <time
                          dateTime={item.created_at}
                          title={new Date(item.created_at).toLocaleString()}
                        >
                          {relativeTime(item.created_at)}
                        </time>
                      </div>
                      <p>{item.body}</p>
                      <div className='comment-actions'>
                        {!item.is_deleted && depth < 5 && (
                          <button
                            className='text-button'
                            disabled={!!action || moreLoading}
                            onClick={() => {
                              if (!user) {
                                signIn();
                                return;
                              }
                              setReplyTo(item);
                              commentInput.current?.focus();
                            }}
                          >
                            <MessageCircle size={13} /> Reply
                          </button>
                        )}
                        {!item.is_deleted && user?.id === item.author_id && (
                          <button
                            className='text-button'
                            disabled={!!action || moreLoading}
                            onClick={() => void remove('comments', item.id)}
                          >
                            <Trash2 size={12} /> Remove
                          </button>
                        )}
                      </div>
                    </article>
                  ))}
                </div>
                {current.has_more && (
                  <button
                    className='secondary-button forum-load-more'
                    disabled={moreLoading}
                    onClick={() => void load(true)}
                  >
                    {moreLoading ? 'Loading…' : 'More comments'}
                  </button>
                )}
              </section>
            </>
          )
        ) : posts.length ? (
          <div className='forum-feed'>
            {posts.map((post) => (
              <article key={post.id} className='forum-post forum-feed-post'>
                <div className='forum-post-content'>
                  {postMeta(post)}
                  {postText(post)}
                  <details className='forum-card-collection'>
                    <summary>
                      <Bookmark size={13} />
                      {post.collection.length} food{' '}
                      {post.collection.length === 1 ? 'find' : 'finds'}
                      <ChevronRight size={13} />
                    </summary>
                    <Collection foods={post.collection} preview renderSave={saveControl(post)} />
                  </details>
                  {postActions(post)}
                </div>
              </article>
            ))}
            {feedMore && (
              <button
                className='secondary-button forum-load-more'
                disabled={moreLoading}
                onClick={() => void load(true)}
              >
                {moreLoading ? 'Loading…' : 'More collections'}
              </button>
            )}
          </div>
        ) : (
          !error && (
            <div className='forum-empty'>
              <span>
                <MessageCircle size={34} />
              </span>
              <h2>
                {query
                  ? 'No collections found.'
                  : 'Every good meal starts a conversation.'}
              </h2>
              <p>
                {query
                  ? 'Try another restaurant, collection title, or phrase.'
                  : 'Share your food finds and help someone discover their next favourite place.'}
              </p>
              {!query && (
                <button className='primary-button' onClick={compose}>
                  Share the first collection <Plus size={16} />
                </button>
              )}
            </div>
          )
        )}
        {!loading && postId && !current && (
          <button className='text-button' onClick={back}>
            <ArrowLeft size={15} /> Back to discussions
          </button>
        )}
      </section>
      {!postId && (
        <aside
          className='forum-aside forum-feed-guide'
          aria-label='About the community'
        >
          <div className='forum-guide-intro'>
            <span className='forum-guide-icon'>
              <Leaf size={19} />
            </span>
            <h3>Food finds, shared.</h3>
            <p>
              Discover places through other people’s collections. Ask a
              question, swap a recommendation, or share your own.
            </p>
          </div>
          <div className='forum-guide-steps'>
            <h4>Share from your notebook</h4>
            <ol>
              <li>
                <span>1</span>Save your finds in My Food.
              </li>
              <li>
                <span>2</span>Choose “Share a collection”.
              </li>
              <li>
                <span>3</span>Pick your finds and add a title.
              </li>
            </ol>
            {!foods.length && (
              <button className='text-button' onClick={onAddFood}>
                Add your first find <ArrowRight size={14} />
              </button>
            )}
          </div>
          <details className='forum-guide-etiquette'>
            <summary>
              Community guidelines
              <ChevronRight size={14} />
            </summary>
            <ul>
              <li>Share places you’d recommend.</li>
              <li>Be curious and kind.</li>
              <li>Keep discussions about food.</li>
            </ul>
          </details>
        </aside>
      )}
    </div>
  );
}
