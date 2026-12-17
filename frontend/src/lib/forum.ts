export type SharedFood = {
  restaurant: string;
  location: string | null;
  cuisine: string | null;
  source_url: string;
  dishes: { name: string; price: string | null; currency: string | null }[];
};
export type ForumPost = {
  id: string;
  author_id: string;
  author_name: string;
  title: string;
  body: string;
  collection: SharedFood[];
  score: number;
  my_vote: -1 | 0 | 1;
  comment_count: number;
  created_at: string;
};
export type ForumComment = {
  id: string;
  post_id: string;
  parent_id: string | null;
  author_id: string | null;
  author_name: string;
  body: string;
  created_at: string;
  is_deleted: boolean;
};
export type ForumThread = {
  post: ForumPost;
  comments: ForumComment[];
  has_more: boolean;
};
export type ForumFeed = { posts: ForumPost[]; has_more: boolean };

export function forumPostId(hash: string): string | null {
  return (
    /^#\/forum\/posts\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$/i.exec(
      hash
    )?.[1] ?? null
  );
}

export function threadComments(
  comments: ForumComment[]
): { comment: ForumComment; depth: number }[] {
  const ids = new Set(comments.map((c) => c.id));
  const children = new Map<string, ForumComment[]>();
  for (const comment of comments) {
    const parent =
      comment.parent_id && ids.has(comment.parent_id) ? comment.parent_id : '';
    children.set(parent, [...(children.get(parent) ?? []), comment]);
  }
  const result: { comment: ForumComment; depth: number }[] = [];
  const seen = new Set<string>();
  function visit(comment: ForumComment, depth: number) {
    if (seen.has(comment.id)) return;
    seen.add(comment.id);
    result.push({ comment, depth });
    for (const child of children.get(comment.id) ?? []) visit(child, depth + 1);
  }
  for (const root of children.get('') ?? []) visit(root, 0);
  // Preserve comments whose parent is not on the loaded page, and tolerate bad data.
  for (const comment of comments) if (!seen.has(comment.id)) visit(comment, 0);
  return result;
}

export function forumShareLinks(url: string, title: string) {
  const message = `${title}\n${url}`;
  return {
    whatsapp: `https://wa.me/?text=${encodeURIComponent(message)}`,
    telegram: `https://t.me/share/url?url=${encodeURIComponent(url)}&text=${encodeURIComponent(title)}`,
    email: `mailto:?subject=${encodeURIComponent(title)}&body=${encodeURIComponent(message)}`,
  };
}

export function visibleThreadComments(
  comments: ForumComment[],
  query: string,
  sort: 'oldest' | 'newest'
) {
  const ordered = [...comments].sort((a, b) => {
    const difference = Date.parse(a.created_at) - Date.parse(b.created_at);
    return sort === 'newest' ? -difference : difference;
  });
  const term = query.trim().toLocaleLowerCase();
  if (!term) return threadComments(ordered);
  const byId = new Map(comments.map((comment) => [comment.id, comment]));
  const visible = new Set<string>();
  for (const comment of comments) {
    if (
      comment.is_deleted ||
      !`${comment.author_name} ${comment.body}`
        .toLocaleLowerCase()
        .includes(term)
    )
      continue;
    // Include ancestors so a matching reply keeps its conversation context.
    let ancestor: ForumComment | undefined = comment;
    while (ancestor && !visible.has(ancestor.id)) {
      visible.add(ancestor.id);
      ancestor = ancestor.parent_id ? byId.get(ancestor.parent_id) : undefined;
    }
  }
  return threadComments(ordered.filter((comment) => visible.has(comment.id)));
}

// Pages may overlap with live inserts or an already displayed local comment.
export function mergeById<T extends { id: string }>(
  existing: T[],
  incoming: T[]
): T[] {
  return Array.from(
    new Map([...existing, ...incoming].map((item) => [item.id, item])).values()
  );
}
