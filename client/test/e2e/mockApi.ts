import type { Page, Route } from '@playwright/test';
import {
  CANNED_ANALYZE_RESPONSE,
  CANNED_POOL,
  CANNED_TRAIT_PROFILE,
  SESSION_TOKEN,
  cannedPoolResponse,
  cannedRerankResponse,
} from './canned';

/**
 * Mocked app API (Step 3): network boundary ONLY.
 *
 * Intercepts every `client/src/api.ts` HTTP call with `page.route`, returns canned,
 * deterministic, contract-shaped responses, captures what the app sent, allows
 * per-test overrides + error variants, blocks external network. Never mocks app
 * code, components, reducer/commands/store, `localStorage`, `FileReader`, DOM, events,
 * focus, or assertions.
 */

export type Endpoint =
  | 'analyze'
  | 'fetchInitial'
  | 'fetchMore'
  | 'searchKeyword'
  | 'rerank'
  | 'rerankBatch'
  | 'undoFeedback'
  | 'feedbackLast'
  | 'traitProfile'
  | 'warm'
  | 'openapi';

export interface CapturedRequest {
  endpoint: Endpoint;
  method: string;
  url: string;
  /** Path without origin. */
  path: string;
  /** Query params. */
  query: Record<string, string>;
  /** Request headers, lowercased (includes `x-session-token`). */
  headers: Record<string, string>;
  /** Parsed JSON body when `Content-Type` is JSON. */
  body: unknown;
  /** Raw body (e.g. multipart `/analyze`, JSON string). */
  rawBody: string | null;
}

type RouteHandler = (route: Route, request: CapturedRequest) => void | Promise<void>;

interface RouteSpec {
  method: string;
  pattern: string;
}

/** Every `fetch` in `client/src/api.ts`, plus `POST /rerank` + `GET /openapi.json` stubs (not called by `api.ts`; server exposes `/rerank`; `/openapi.json` is type-gen). */
const ROUTES: Record<Endpoint, RouteSpec> = {
  analyze: { method: 'POST', pattern: '**/analyze' },
  fetchInitial: { method: 'POST', pattern: '**/fetch_initial' },
  fetchMore: { method: 'POST', pattern: '**/fetch_more' },
  searchKeyword: { method: 'POST', pattern: '**/search_keyword' },
  rerankBatch: { method: 'POST', pattern: '**/rerank_batch' },
  rerank: { method: 'POST', pattern: '**/rerank' },
  undoFeedback: { method: 'POST', pattern: '**/undo_feedback' },
  feedbackLast: { method: 'GET', pattern: '**/feedback/last*' },
  traitProfile: { method: 'GET', pattern: '**/trait-profile*' },
  warm: { method: 'POST', pattern: '**/warm' },
  openapi: { method: 'GET', pattern: '**/openapi.json' },
};

function json(route: Route, body: unknown, status = 200): Promise<void> {
  return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
}

interface MockOverrides {
  analyze?: RouteHandler;
  fetchInitial?: RouteHandler;
  fetchMore?: RouteHandler;
  searchKeyword?: RouteHandler;
  rerank?: RouteHandler;
  rerankBatch?: RouteHandler;
  undoFeedback?: RouteHandler;
  feedbackLast?: RouteHandler;
  traitProfile?: RouteHandler;
  warm?: RouteHandler;
  openapi?: RouteHandler;
}

export class MockAppApi {
  readonly requests: CapturedRequest[] = [];
  onCapture?: (req: CapturedRequest) => void;

  constructor(readonly page: Page) {}

  /** Requests captured for an endpoint (or all). */
  requestsTo(endpoint?: Endpoint): CapturedRequest[] {
    return endpoint ? this.requests.filter(r => r.endpoint === endpoint) : this.requests;
  }

  /** Per-test override; Playwright runs last-registered route first. */
  async override(endpoint: Endpoint, handler: RouteHandler): Promise<void> {
    const spec = ROUTES[endpoint];
    await this.page.route(spec.pattern, async (route, request) => {
      if (request.method() !== spec.method) return route.continue(); // method-checked, like defaults
      await handler(route, this.capture(endpoint, request.method(), request.url(), request.postData(), request.headers()));
    });
  }

  /** Per-test error variant: respond with a non-2xx status + body. */
  async fail(endpoint: Endpoint, status = 500, body: unknown = { detail: 'mock failure' }): Promise<void> {
    await this.override(endpoint, route => json(route, body, status));
  }

  /** `GET /feedback/last` → event, or 404 (no undo yet). */
  async setLastFeedback(event: unknown | null): Promise<void> {
    await this.override('feedbackLast', route =>
      event == null ? json(route, { detail: 'Not Found' }, 404) : json(route, event),
    );
  }

  capture(
    endpoint: Endpoint,
    method: string,
    url: string,
    rawBody: string | null,
    headers: Record<string, string>,
  ): CapturedRequest {
    const parsed = new URL(url);
    const query: Record<string, string> = {};
    parsed.searchParams.forEach((value, key) => { query[key] = value; });

    let body: unknown = null;
    if (rawBody) {
      try { body = JSON.parse(rawBody); } catch { body = rawBody; }
    }

    const captured: CapturedRequest = {
      endpoint, method, url, path: parsed.pathname, query, headers, body, rawBody,
    };
    this.requests.push(captured);
    this.onCapture?.(captured);
    return captured;
  }
}

/** Default canned responses per endpoint (overridable). */
function defaultHandler(endpoint: Endpoint): RouteHandler {
  return async (route, request) => {
    switch (endpoint) {
      case 'analyze':
        return json(route, CANNED_ANALYZE_RESPONSE);
      case 'fetchInitial': {
        const sessionToken = request.headers['x-session-token'] ?? SESSION_TOKEN;
        return json(route, cannedPoolResponse(sessionToken));
      }
      case 'fetchMore':
        return json(route, { added: 5, exhausted: false });
      case 'searchKeyword':
        return json(route, cannedPoolResponse(SESSION_TOKEN));
      case 'rerank':
      case 'rerankBatch':
      case 'undoFeedback': {
        const sessionToken = request.headers['x-session-token'] ?? SESSION_TOKEN;
        return json(route, cannedRerankResponse(sessionToken));
      }
      case 'feedbackLast':
        return json(route, { detail: 'Not Found' }, 404); // no undo yet
      case 'traitProfile':
        return json(route, { ...CANNED_TRAIT_PROFILE, count: CANNED_POOL.length });
      case 'warm':
        return json(route, { status: 'warming' }, 202);
      case 'openapi':
        return json(route, {});
    }
  };
}

export async function installMockAppApi(
  page: Page,
  overrides: MockOverrides = {},
  appOrigin = 'http://127.0.0.1:4173',
): Promise<MockAppApi> {
  const api = new MockAppApi(page);

  // Block external network; same-origin app + data:/blob: URIs pass through.
  const origin = new URL(appOrigin).origin;
  await page.route('**/*', route => {
    const url = route.request().url();
    if (url.startsWith('data:') || url.startsWith('blob:')) return route.continue();
    try {
      if (new URL(url).origin === origin) return route.continue();
    } catch { /* fall through */ }
    return route.abort();
  });

  // Register canned routes. `rerank_batch` and `rerank` are distinct paths.
  for (const endpoint of Object.keys(ROUTES) as Endpoint[]) {
    const spec = ROUTES[endpoint];
    const overrideKey = endpoint as keyof MockOverrides;
    const handler = overrides[overrideKey] ?? defaultHandler(endpoint);
    await page.route(spec.pattern, async (route, request) => {
      if (request.method() !== spec.method) return route.continue();
      const captured = api.capture(endpoint, request.method(), request.url(), request.postData(), request.headers());
      await handler(route, captured);
    });
  }

  return api;
}
