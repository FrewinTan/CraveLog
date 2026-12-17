import type { Candidate, Dish, Food, Submission } from './api';

type RecordValue = Record<string, unknown>;
const record = (value: unknown): RecordValue => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw unreadable();
  return value as RecordValue;
};
const unreadable = () => new Error('Some food details could not be read. Refresh the page and try again.');
const text = (value: unknown): string => {
  if (typeof value !== 'string') throw unreadable();
  return value;
};
const optionalText = (value: unknown): string | null => value == null ? null : text(value);
const list = (value: unknown): unknown[] => {
  if (value == null) return [];
  if (!Array.isArray(value)) throw unreadable();
  return value;
};

function dish(value: unknown): Dish {
  const row = record(value);
  const price = typeof row.price === 'number' && Number.isFinite(row.price)
    ? String(row.price) : optionalText(row.price);
  return { ...row, name: text(row.name), price, currency: optionalText(row.currency),
    evidence: row.evidence == null ? '' : text(row.evidence) };
}

function candidate(value: unknown): Candidate {
  const row = record(value);
  const evidence = row.evidence == null ? {} : record(row.evidence);
  return { ...row, id: text(row.id), restaurant: optionalText(row.restaurant),
    location: optionalText(row.location), cuisine: optionalText(row.cuisine),
    dishes: list(row.dishes).map(dish),
    evidence: Object.fromEntries(Object.entries(evidence).map(([key, value]) => [key, text(value)])) };
}

export function normalizeSubmission(value: unknown): Submission {
  const row = record(value);
  if (!['fetching', 'review', 'saved', 'failed'].includes(String(row.status))) throw unreadable();
  return { ...row, id: text(row.id), source_url: text(row.source_url),
    status: row.status as Submission['status'], created_at: text(row.created_at),
    caption: optionalText(row.caption), error: optionalText(row.error),
    retrieval_method: optionalText(row.retrieval_method), candidates: list(row.candidates).map(candidate) };
}

export function normalizeFood(value: unknown): Food {
  const row = record(value);
  return { ...candidate(row), candidate_id: text(row.candidate_id), submission_id: text(row.submission_id),
    source_url: text(row.source_url), saved_at: text(row.saved_at) };
}

// Older database functions can return null/missing detail arrays before extraction.
// Validate responses before putting them in React state; malformed records show an error.
export function normalizeNotebookResponse(path: string, value: unknown, reading = true): unknown {
  if (path === '/foods') return list(value).map(normalizeFood);
  if (/^\/foods\/[^/]+\/edit$/.test(path)) return normalizeFood(value);
  if (path === '/submissions' && reading) return list(value).map(normalizeSubmission);
  if (path === '/submissions' || path === '/guest/submissions' || /^\/submissions\/[^/]+(?:\/confirm)?$/.test(path)) {
    return normalizeSubmission(value);
  }
  return value;
}
