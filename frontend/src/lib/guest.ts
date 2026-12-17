import type { Candidate, Food, Submission } from './api';

const KEY = 'cravelog:guest-notebook:v1';
export type GuestNotebook = { submissions: Submission[]; foods: Food[] };

const object = (value: unknown): value is Record<string, unknown> =>
  !!value && typeof value === 'object' && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === 'string';
const optionalText = (value: unknown) => value == null || text(value);
function candidate(value: unknown): value is Candidate {
  return object(value) && text(value.id) && optionalText(value.restaurant) && optionalText(value.location) &&
    optionalText(value.cuisine) && object(value.evidence) && Array.isArray(value.dishes) &&
    value.dishes.every((dish) => object(dish) && text(dish.name) && optionalText(dish.price) &&
      optionalText(dish.currency) && text(dish.evidence));
}
function submission(value: unknown): value is Submission {
  return object(value) && text(value.id) && text(value.source_url) && text(value.created_at) &&
    Number.isFinite(Date.parse(value.created_at)) && text(value.status) && ['fetching', 'review', 'saved', 'failed'].includes(value.status) &&
    Array.isArray(value.candidates) && value.candidates.every(candidate) && optionalText(value.caption) &&
    optionalText(value.error) && optionalText(value.retrieval_method);
}
function food(value: unknown): value is Food {
  return candidate(value) && 'candidate_id' in value && text(value.candidate_id) &&
    'submission_id' in value && text(value.submission_id) && 'source_url' in value && text(value.source_url) &&
    'saved_at' in value && text(value.saved_at) && Number.isFinite(Date.parse(value.saved_at)) &&
    (!('favorite' in value) || typeof value.favorite === 'boolean');
}

export function readGuestNotebook(): GuestNotebook {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(KEY) ?? 'null');
    if (object(data) && Array.isArray(data.submissions) && Array.isArray(data.foods)) {
      // Recover valid entries instead of letting one damaged record crash the notebook.
      return { submissions: data.submissions.filter(submission), foods: data.foods.filter(food) };
    }
  } catch { /* Browsing still works when storage is unavailable. */ }
  return { submissions: [], foods: [] };
}

export function writeGuestNotebook(data: GuestNotebook): boolean {
  try {
    localStorage.setItem(KEY, JSON.stringify(data));
    return true;
  } catch {
    return false;
  }
}

export function confirmGuest(submission: Submission, candidates: Candidate[], foods: Food[]) {
  const saved: Submission = { ...submission, candidates, status: 'saved' };
  const existing = new Map(foods.filter((food) => food.submission_id === submission.id).map((food) => [food.candidate_id, food]));
  const additions: Food[] = candidates.map((candidate) => ({
    ...existing.get(candidate.id),
    ...candidate,
    id: `${submission.id}:${candidate.id}`,
    candidate_id: candidate.id,
    submission_id: submission.id,
    source_url: submission.source_url,
    saved_at: existing.get(candidate.id)?.saved_at ?? new Date().toISOString(),
  }));
  return { saved, foods: [...additions, ...foods.filter((food) => food.submission_id !== submission.id)] };
}
