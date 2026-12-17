import { normalizeNotebookResponse } from './notebook';

export type Dish = {
  name: string;
  price: string | null;
  currency: string | null;
  evidence: string;
};
export type Candidate = {
  id: string;
  restaurant: string | null;
  location: string | null;
  cuisine: string | null;
  dishes: Dish[];
  evidence: Record<string, string>;
};
export type Submission = {
  id: string;
  source_url: string;
  status: 'fetching' | 'review' | 'saved' | 'failed';
  caption: string | null;
  candidates: Candidate[];
  error: string | null;
  error_code?: string | null;
  retry_of?: string | null;
  attempt_number?: number;
  processing_stage?: 'queued' | 'sending' | 'extracting' | 'review' | 'saved' | 'failed';
  created_at: string;
  retrieval_method: string | null;
};
export type Food = Candidate & {
  favorite?: boolean;
  reviewed?: boolean;
  saved_from_forum?: { post_id: string; food_index: number; author_name: string };
  candidate_id: string;
  submission_id: string;
  source_url: string;
  saved_at: string;
};
export type User = {
  id: string;
  email: string;
  name: string;
  created_at: string;
};
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number
  ) {
    super(message);
  }
}
export async function api<T>(path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method: body === undefined ? 'GET' : 'POST',
      credentials: 'same-origin',
      headers:
        body === undefined
          ? {}
          : { 'Content-Type': 'application/json', 'X-CraveLog-Request': '1' },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(30000),
    });
  } catch {
    throw new Error(
      'CraveLog could not be reached in time. Please check your connection and try again.'
    );
  }
  if (response.status === 204) return undefined as T;
  let data;
  try {
    data = await response.json();
  } catch {
    throw new Error(
      'CraveLog is temporarily unavailable. Please try again shortly.'
    );
  }
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/'))
      window.dispatchEvent(new Event('cravelog:session-expired'));
    const detail = data.detail;
    throw new ApiError(
      typeof detail === 'string'
        ? detail
        : typeof detail?.message === 'string'
          ? detail.message
          : 'The details could not be saved. Check the field lengths, prices and currencies.',
      response.status
    );
  }
  return normalizeNotebookResponse(path, data, body === undefined) as T;
}
