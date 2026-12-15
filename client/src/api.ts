import { components } from './types/api';

type AnalyseAnchorImageResponse = components['schemas']['AnalyseAnchorImageResponse'];
type FetchInitialRequest = components['schemas']['FetchInitialRequest'];
type FetchMoreResponse = components['schemas']['FetchMoreResponse'];
type KeywordSearchRequest = components['schemas']['KeywordSearchRequest'];
type SessionResponse = components['schemas']['SessionResponse'];
type TraitProfileResponse = components['schemas']['TraitProfileResponse'];
type BatchRerankRequest = components['schemas']['BatchRerankRequest'];

const API_HOST = window.location.origin;
const SESSION_HEADER = 'X-Session-Token';

async function handleResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    if (res.status === 401) {
      throw new Error('Session expired. Start a new search.');
    }
    if (res.status === 0) {
      throw new Error('Backend server not running.');
    }
    const error = await res.json().catch(() => ({}));
    throw new Error(error.detail || error.message || `API error: ${res.status}`);
  }
  return res.json() as Promise<T>;
}

function post<T>(path: string, body: unknown, sessionToken?: string): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' };
  if (sessionToken) headers[SESSION_HEADER] = sessionToken;
  return fetch(`${API_HOST}${path}`, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  }).then(handleResponse<T>);
}

export async function analyzeFile(file: File): Promise<AnalyseAnchorImageResponse> {
  const formData = new FormData();
  formData.append('file', file);
  // /analyze mints the first token; no credential exists before it.
  const res = await fetch(`${API_HOST}/analyze`, { method: 'POST', body: formData });
  return await handleResponse<AnalyseAnchorImageResponse>(res);
}

export function fetchInitial(data: FetchInitialRequest, uploadToken: string): Promise<SessionResponse> {
  return post<SessionResponse>('/fetch_initial', data, uploadToken);
}

export function searchKeyword(data: KeywordSearchRequest): Promise<SessionResponse> {
  return post<SessionResponse>('/search_keyword', data);
}

export function rerankBatch(data: BatchRerankRequest, sessionToken: string): Promise<SessionResponse> {
  // One request for every queued pick: the server reranks once so the grid updates a single time.
  return post<SessionResponse>('/rerank_batch', data, sessionToken);
}

export function fetchMore(sessionToken: string): Promise<FetchMoreResponse> {
  return post<FetchMoreResponse>('/fetch_more', {}, sessionToken);
}

export async function fetchTraitProfile(
  sessionToken: string,
  itemUrl?: string,
): Promise<TraitProfileResponse> {
  const params = new URLSearchParams();
  if (itemUrl) params.set('item_url', itemUrl);
  const suffix = params.toString() ? `?${params.toString()}` : '';

  const res = await fetch(`${API_HOST}/trait-profile${suffix}`, {
    headers: { [SESSION_HEADER]: sessionToken },
  });
  return await handleResponse<TraitProfileResponse>(res);
}

export async function fetchLastFeedback(sessionToken: string) {
  const res = await fetch(`${API_HOST}/feedback/last`, {
    headers: { [SESSION_HEADER]: sessionToken },
  });
  if (res.status === 401) {
    throw new Error('Session expired. Start a new search.');
  }
  if (res.status === 404) return null;
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    throw new Error(error.detail || error.message || `API error: ${res.status}`);
  }
  return res.json();
}

export function undoFeedback(sessionToken: string): Promise<SessionResponse> {
  return post<SessionResponse>('/undo_feedback', {}, sessionToken);
}

const WARM_COOLDOWN_MS = 180_000;
let lastWarmTriggeredAt = 0;

/** Fire-and-forget speculative pre-warm on first human interaction (mobile-safe via keepalive). */
export function warmBackend(): void {
  const now = Date.now();
  if (lastWarmTriggeredAt > 0 && now - lastWarmTriggeredAt < WARM_COOLDOWN_MS) {
    return;
  }
  lastWarmTriggeredAt = now;
  fetch(`${API_HOST}/warm`, { method: 'POST', keepalive: true }).catch(() => {
    // Speculative warm is strictly best-effort; never surface errors to the user.
  });
}
