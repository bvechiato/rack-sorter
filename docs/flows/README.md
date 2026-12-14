# Living E2E flow diagrams

Current system behavior, one visual layer per section. If the code and a diagram disagree, treat that as drift and fix it in the same task. Node colours group layers; detail lives in the decisions under each flow.

Last verified: **2026-12-14** @ working tree on 673805b, sliding-window inbound rate limiting on expensive routes

## System map

Routes adapt HTTP to services; services own orchestration and all SQLite access. Non-health routes require an unguessable session token; there are no user accounts (F6). Orange is the only external boundary; red faults are listed in the fault map.

```mermaid
flowchart LR
    classDef client fill:#0d2440,stroke:#4aa3ff,color:#dbeafe,stroke-width:2px;
    classDef route fill:#241a3b,stroke:#a78bfa,color:#ede9fe,stroke-width:2px;
    classDef service fill:#0f2e24,stroke:#34d399,color:#d1fae5,stroke-width:2px;
    classDef external fill:#3a2410,stroke:#fb923c,color:#fed7aa,stroke-width:2px;
    classDef storage fill:#2a2f36,stroke:#cbd5e1,color:#e2e8f0,stroke-width:2px;

    subgraph Client["React client"]
        UI(["UI + store (staged wizard)"])
        API(["api.ts"])
    end

    subgraph Routes["FastAPI routes"]
        AN{{"POST /analyze"}}
        FI{{"POST /fetch_initial"}}
        KW{{"POST /search_keyword"}}
        RR{{"POST /rerank_batch"}}
        UF{{"POST /undo_feedback"}}
        TP{{"GET /trait-profile · /feedback/last"}}
    end

    subgraph Services["Search + ML services"]
        EV[["Repository"]]
        SEED[["Seed + fallback"]]
        DN(("DINOv2 base\ntorch · onnx"))
        CL(("FashionCLIP"))
        FD[["Feedback + rerank"]]
        PR[["Trait profile"]]
        AL[["Aesthetic lane"]]
    end

    subgraph External["External"]
        VI[("Vinted")]
    end

    subgraph Storage["Storage"]
        DB[("SQLite")]
        FS[("uploads/ · dev")]
    end

    UI --> API
    API --> AN & FI & KW & RR & UF & TP
    AN --> CL & EV & SEED
    FI --> SEED & DN & EV
    KW --> SEED & DN & EV
    RR --> FD & AL
    AL --> RR
    TP --> PR
    DN --> CL & EV
    FD --> EV & SEED & DN & CL
    PR --> CL & EV
    EV <--> DB
    EV --> FS
    SEED --> VI

    class UI,API client
    class AN,FI,KW,RR,UF,TP route
    class EV,SEED,DN,CL,FD,PR,AL service
    class VI external
    class DB,FS storage
```

## Flow index

| Flow | Entry points (client → server) |
| --- | --- |
| [01: Image analysis](#flow-01-image-analysis) | `SearchActionBar.tsx`, `state/commands.ts`, `api.ts` → `routes/analyze.py`, `identifier.py`, `eval_db.py` |
| [02: Initial search](#flow-02-initial-search) | `PreferencesPanel.tsx`, `state/commands.ts`, `api.ts` → `routes/search.py` (`/fetch_initial` or `/search_keyword`), `seed_flow.py`, `rank.py`, `eval_db.py` |
| [03: Feedback](#flow-03-feedback-and-undo) | `TraitSheet.tsx`, undo bar, `state/commands.ts`, `api.ts` → `routes/search.py`, `feedback_flow.py`, `pool.py`, `rerank.py` |
| [04: Trait tuning](#flow-04-trait-tuning-and-style-strip) | `StyleStrip.tsx`, `TraitSheet.tsx`, `state/commands.ts` → `routes/search.py`, `rerank.py`, `trait_scoring.py`, `aesthetic_scoring.py` |
| [05: Trait profile](#flow-05-trait-profile) | `TraitSheet.tsx`, `state/commands.ts` → `routes/search.py`, `profile.py` |
| [06: Session state](#flow-06-preferences-and-session-state) | `state/store.tsx`, `state/persistence.ts`, `App.tsx` |

Source paths are relative to `client/src/` and `server/`; client unit/component tests live in `client/test/`. Browser E2E (Playwright `test/e2e/`) + vitest `test/`; see Verification.

## Flow 01: Image analysis

Adding a reference photo runs image analysis and seeds the filter panel. No photo means keyword search; there is no mode tab.

```mermaid
flowchart TD
    U[Upload image] --> A[POST /analyze]
    A --> C[FashionCLIP tags + DINO + CLIP vectors]
    A --> NU[Best-effort guest upload query image]
    NU --> NID[(Vinted image id)]
    NU -. failure .-> KF[Keyword fallback, RS_SEED_MODE=keyword]
    C --> S[(session row + upload token + DINO + CLIP + image id)]
    NID --> S
    KF --> S
    S --> K[Seed keyword / colour / category]
    K --> P[Setup filters]
    P --> N[Initial search]
    M[No image] -. keyword .-> KW[POST /search_keyword]
```

**Design decisions**

- One image = one upload row; `/analyze` returns an unguessable token and creates the session row that points at it. Upload vectors seed a native search. Suggestions seed category/colours; filters are always open on the setup screen.
- `/analyze` checks the upload before any models run: allowed types are JPEG/PNG/WebP/GIF (415), bodies over `RS_MAX_UPLOAD_BYTES` (default 10 MB) are rejected (413), and empty or non-image bytes are rejected (422). The multipart body is still spooled to a temp file by the ASGI server before the route runs; request timeouts and concurrency bounds remain in `#74`. Expensive routes are counted against per-IP, per-token and global buckets (see the HTTP surface below).
- The query image is uploaded to Vinted best-effort and only its id is stored. A failed upload or `RS_SEED_MODE=keyword` sends the next image-mode search down the keyword fallback.
- Anchor DINO and FashionCLIP vectors are stored. Image bytes are written only with the dev flag `RS_SAVE_UPLOAD_IMAGES`.
- The two flows are separate endpoints: `/fetch_initial` requires the upload token from `/analyze`; `/search_keyword` has no upload field at all and never calls `/analyze`.

## Flow 02: Initial search

Turn a keyword and filters into a ranked, persisted candidate pool addressed by a session token. Two endpoints share the rest of the pipeline.

```mermaid
flowchart TD
    A[Search Vinted] --> Q[POST /fetch_initial with X-Session-Token]
    A --> K[POST /search_keyword, no upload]
    Q -- image id --> V[(Vinted)]
    K -- search_text --> V
    V --> P[Parse RSC or HTML]
    P -- image --> D[DINO batch RS_DINO_BATCH_SIZE, rank by cosine, upload anchor]
    P -- keyword --> O[Keep scrape order, score 1.0, DINO still computed, no upload]
    D --> POOL[(Persist full processed pool + internal query_id, drops not saved)]
    O --> POOL
    POOL --> VO[Native image first 24: Vinted score, stable, scoreless last, not rerank]
    POOL --> KO[Keyword first 24: scrape order]
    VO --> G[Return top 24, full pool retained, rerank all]
    KO --> G
    POOL -. background .-> C[CLIP backfill by query_id, after response, F10]
    Q -. failure .-> ERR[Upstream error, failed downloads + DINO batch drops omitted]
```

**Design decisions**

- Native search sends `search_by_image_id` plus filters; `/search_keyword` sends `search_text`. Filters may be ignored by Vinted; there is no local re-filtering. The keyword scraper preserves Vinted's parse order while deduplicating; failed image downloads and dropped DINO batches can still remove items, so first-24 determinism holds for the scraper, not guaranteed final output under failures.
- Every outbound Vinted API/scrape call — guest session, query-image upload, native catalog page and keyword catalog — shares one process-wide spacer (`RS_VINTED_MIN_INTERVAL_SECONDS`, default 2s). Image-CDN downloads are not spaced; gating ~96 downloads would add minutes to a search. No backoff on Vinted 429/5xx yet (F12).
- Image mode computes DINO vectors for downloaded candidates whose batch succeeds and ranks that processed pool by cosine against the upload. `/search_keyword` also computes DINO vectors for later feedback but keeps scrape order and a neutral score (1.0) before any feedback, and stores `queries.upload_id = NULL`. Failed downloads and `DINO batch failed` drops are not persisted.
- The query row is written synchronously and the session token is returned to the client; CLIP vectors are backfilled in the background after the response (F10).
- Every response is capped to 24 items; the cap applies only at the HTTP boundary, stored processed pool is complete, and reranking always uses all stored items. Only the initial native `/fetch_initial` response orders items by Vinted's `vinted_search_score` **within that one response only** — stable descending, scoreless last, not across pages, never exposed to the client, never used in a rerank. Keyword responses keep scrape order before feedback and rerank order afterwards.

## Flow 03: Feedback and undo

Each tap reranks the stored pool; the third tap also manages catalogue pages. Sessions are keyed by a session token the client holds in memory; the server resolves `query_id`/`upload_id` internally, so a keyword session cannot inherit image vectors.

```mermaid
sequenceDiagram
    participant UI as React
    participant API as FastAPI
    participant FB as feedback_flow
    participant V as Vinted
    participant ML as Rerank
    participant DB as SQLite

    UI->>API: /rerank_batch or /undo_feedback (X-Session-Token)
    alt undo
        API->>FB: undo and rerank
        FB->>DB: delete last feedback row for query
        Note over FB: no page fetch (cadence-neutral)
    else feedback
        FB->>DB: insert event(s) for query
        Note over UI: 3rd tap: first native rerank reuses pool, later ones fetch a page
        FB->>V: fetch next page (pages 2–4), fail-soft
        V-->>FB: listings
        FB->>ML: rank and insert unseen
    end
    FB->>DB: read query pool + full feedback history
    Note over DB,ML: replay full history, last-write-wins, undo pool unchanged
    FB->>ML: rerank with anchor or pool mean
    ML-->>UI: capped pool (≤24), rerank order
    Note over FB: cursor is in-process (F5)
```

**Design decisions**

- Every event reranks all stored items with that query's full feedback history; last-write-wins dedupe happens when the history is folded. Every response is capped to 24 items.
- Image mode anchors visual intent on the uploaded DINO vector; keyword mode uses the normalised pool mean, recomputed on each rerank. Page merges shift the base; undo removes a feedback event and leaves the pool unchanged. The server resolves the upload id from the query row, so a keyword session cannot inherit image vectors.
- The client asks for a page on the third tap; the first such request for a native query reuses the stored 96 instead. Later requests fetch pages 2–4, fail-soft, with the cursor stored in the `sessions` table (F5). Four pages total per search (one initial plus at most three fetch-more), chosen to bound DINO work per session.
- Undo deletes the last feedback row for the query, reranks without fetching, gives back one cadence slot, and needs explicit confirmation; aesthetic chips are undone by untoggling them.
- A new search gets a new `query_id` and fresh feedback. The grid is browse-only; tapping a card opens the item sheet (**More like this** / **Less like this** + trait adjustments); any rating closes it. No match-percentage badge.

## Flow 04: Trait tuning and style strip

Steer with fixed physical traits (item sheet) or plain-language style phrases (StyleStrip: one line + suggested presets + removable tokens) in either search type.

```mermaid
sequenceDiagram
    participant UI as StyleStrip + TraitSheet
    participant API as FastAPI
    participant ML as Rerank + CLIP

    UI->>API: aesthetic events on chip tap
    UI->>API: physical events on Done
    API->>ML: rerank (query_id)
    ML-->>UI: capped pool
    Note over UI,API: physical closed vocabulary, queued until Done, Less/More similar, aesthetic immediate
    Note over ML: aesthetic: last write wins per phrase, absolute, no clicked item, aesthetic not visual intent
    Note over ML: physical: last write wins per item + concept, anchor or pool-mean CLIP, separate CLIP lane
    Note over ML: flat axes, blank phrases + missing vectors skipped, keyword pool-mean CLIP, neutral tie-break
```

**Design decisions**

- Physical traits use a closed vocabulary; the sheet queues picks until Done. Each trait row offers **Less similar** / **More similar** in a compact table; aesthetic phrases apply immediately and are absolute — direction comes from the phrase, not a clicked item or the anchor.
- The two lanes stay separate: aesthetic events never feed the visual intent vector. Last-write-wins per `(item_url, concept)` and per phrase; flat axes, blank phrases and missing vectors skip the event.
- Keyword mode replaces the missing photo CLIP anchor with the normalised pool-mean CLIP vector; relative trait semantics and the positive neutral tie-break are unchanged.

## Flow 05: Trait profile

A read-only debug projection of the scorer's trait axes. Reranking does not depend on it.

```mermaid
sequenceDiagram
    participant UI as TraitSheet
    participant API as FastAPI
    participant P as profile
    participant DB as SQLite
    participant ML as CLIP + axes

    UI->>API: GET /trait-profile on open (session token)
    API->>P: build_trait_profile
    P->>DB: query pool + optional upload anchor
    P->>ML: ensure CLIP vectors, project axes
    alt candidate vectors available
        ML-->>UI: radar (neutral anchor if unavailable)
    else no candidate vectors
        API-->>UI: axes unavailable (F9)
    end
```

**Design decisions**

- Projects anchor and item CLIP vectors onto fixed axes with pool-wide mean/spread; no feedback history is folded in. Keyword mode uses the pool-mean CLIP vector as the anchor; a missing image anchor or a cancelling mean yields a neutral anchor rather than a failed request, so the radar still shows pool statistics.
- Loaded on sheet open and after applying picks. A fresh pool may trigger on-demand CLIP encoding (F10); failure leaves ranking untouched.

## Flow 06: Preferences and session state

What survives mode switches, searches, and reloads.

```mermaid
flowchart TD
    M[App mount] --> L[(localStorage)]
    L --> R[Restore keyword + sizes / price / conditions]
    R --> P[Setup filters]
    A[Add a photo] --> D[Seed category + colours]
    D --> P
    P --> Q[Search Vinted]
    Q --> N[New query keeps filters]
    N --> P
```

**Design decisions**

- The client is store-first: one `AppState` tree, one root reducer, async I/O in commands, UI components send intents only. One status union covers requests; undo has one stage marker.
- Keyword, sizes, price and conditions persist in `localStorage`; category and colours are session-only and analysis-seeded. Search type (image/keyword) is **inferred** from whether a photo was chosen, not persisted or tabbed. A new search keeps filters but clears results, counter, feedback and profile.
- No mode tabs. An upload that finishes while a search is starting cannot be sent by a keyword request and does not overwrite the typed keyword or filters.
- **Anchor-image preview.** On the setup screen, once a photo is picked, `SearchActionBar` shows an image-forward tile; clicking the tile or a separate **View** button opens a lightbox (`role="dialog"`, `aria-modal`, close button, `Esc`/backdrop close, focus in + returned, focus trapped (Tab/Shift+Tab stay inside); original local photo; no re-encoding; no zoom) that works even while `analyzing`. Change uses an explicit **Replace** button (and drag & drop an image onto the tile); re-picking the same file is allowed; re-picking is disabled while `analyzing`. Preview is component-local; no app-state, `analysis.uploadId`, server, or persistence changes; nothing is re-triggered; no clear/remove. Before a photo, a "+ photo" target opens the picker (and accepts drag & drop). The previewed copy is the picked `File`, not server-stored bytes; failed analysis does not roll it back. **Kept-upload caveat is preserved; viewing is read-only.**
- **Reference image + suggestions side by side.** `App` wraps `SearchActionBar` + `KeywordSuggestions` in a `.reference-row` flex container: reference-image component left, keyword suggestions right; suggestions appear only when shown; `flex-wrap` on narrow screens; no app-state change.
- **Keyword field hidden when image set.** When a photo is set and a keyword is present, the keyword text field is hidden; keyword still auto-fills (`UPLOAD_SUCCESS` → `confirmedKeyword` = archetype) and is still **required + sent**; keyword-only (no image) still shows the field (explicit `aria-label`); **keyword fallback, storage, results label unchanged**; suggestions remain visible + pickable. Suggestions block label is **"Keyword if image search fails"**; chips use scoped `.keyword-chip` (V4; `.chip.selected`, not `.on`); chips are real `<button type="button">`, keyboard-activatable, `aria-pressed`, `.selected` (not "Or try one of these"). (In native image mode keyword does not steer seeding/ranking; it rides along for fallback + label + storage.)
- "Edit search" keeps the last results in the search slice; "Back to results" moves the wizard back to them (or the zero-result state) without a new query.

## Integration & fault map

### HTTP surface

| Method | Path | Handler | Notes |
| --- | --- | --- | --- |
| `GET` | `/health` | `routes/health.py` | Liveness. |
| `POST` | `/analyze` | `routes/analyze.py` | Unauthenticated: validates image type/size/bytes (415/413/422), then rate-limited, then stores anchor vectors, mints an unguessable token and creates the session row. |
| `POST` | `/fetch_initial` | `routes/search.py` | Image only: requires a valid `X-Session-Token` header; resolves the upload from the session; returns the same token and at most 24 items. |
| `POST` | `/search_keyword` | `routes/search.py` | Keyword only: no upload field; mints a new session token and returns it with at most 24 items. |
| `POST` | `/rerank` | `routes/search.py` | Legacy single-event rerank; requires `X-Session-Token`; unknown or revoked token → 401. |
| `POST` | `/rerank_batch` | `routes/search.py` | Feedback path; response capped to 24; requires `X-Session-Token`. |
| `POST` | `/undo_feedback` | `routes/search.py` | Remove last event for the session and rerank; never fetches; requires `X-Session-Token`. |
| `GET` | `/feedback/last` | `routes/search.py` | Undo preview by session token; 404 if none. Requires `X-Session-Token`. |
| `GET` | `/trait-profile` | `routes/search.py` | Debug projections by session token; needs CLIP vectors. Requires `X-Session-Token`. |
| `GET` | `/` , `/manifest.json` , `/assets/*` | `main.py` | Built client assets. |

Every expensive route is checked against three in-process sliding-window buckets before any work runs: per IP, per hashed session token (when the header is present), and global. All buckets are checked atomically, so a rejection spends no slot. `/health` and static assets are exempt. Exceeding any bucket returns `429` with `Retry-After` and a clear `detail`. `/fetch_initial`, `/search_keyword` and reranks with `fetch_more=true` share the `search` bucket and the global `heavy` bucket; `/analyze`, non-fetch reranks, undo and trait profile use their own lighter buckets. `X-Forwarded-For` is ignored unless `RS_TRUST_PROXY_HEADERS=1`; enable it only when a trusted proxy overwrites that header, otherwise clients can spoof it.

Every session-scoped route requires the `X-Session-Token` header; missing, unknown or revoked tokens → 401. Tokens travel in headers only — never in URLs, query params or logs. Possession of the unguessable token is the authorization (F6): there are no user accounts, no login. Feedback, undo and paging are keyed by the session's internal query id; numeric ids are never accepted from the client.

### External boundaries

| Boundary | Used by | Failure behaviour |
| --- | --- | --- |
| Vinted guest upload + image-search catalog | `native_search.py` | All calls go through the global 2s spacer (`RS_VINTED_MIN_INTERVAL_SECONDS`). Seed failure → keyword fallback; page failure → skip page. Hosts overridable via `RS_VINTED_HOST` / `RS_VINTED_API_HOST` (hermetic E2E stub). |
| Vinted keyword HTML | `scraper.py` | Also globally spaced; non-200 → 502. |
| Vinted image CDN | `rank.py`, `background_clip.py` | Not spaced (F12). Failed downloads skip items; model errors drop a batch or are logged in the background. |
| DINOv2 / FashionCLIP | `rank.py`, `identifier.py`, `traits.py` | Lazy singletons, warmed at lifespan when `RS_WARM_MODELS=1`. DINOv2 `facebook/dinov2-base`, 768-d `pooler_output`, same greyscale + cosine; **default ONNX Runtime int8** `RS_DINO_BACKEND=onnx` + `RS_DINO_ONNX_PATH=/app/data/dinov2-base.int8.onnx` + `RS_DINO_ONNX_PROVIDERS=CPUExecutionProvider` (`RS_DINO_BACKEND=torch` override, `RS_DINO_ORT_INTRA_OP_THREADS`, `RS_DINO_BATCH_SIZE`, fp32 `scripts/export_dino_onnx.py`, dynamic int8 `scripts/quantize_dino_onnx.py`). |
| SQLite (`RS_DB_PATH`) | repository, `eval_db.py` | Schema owned by Alembic; single-process assumption for in-process caches. |
| Upload disk (`RS_SAVE_UPLOAD_IMAGES`) | `eval_db.py`, `repository.py` | Dev only; prod stores vectors, not images. |

### Fault map

| ID | Area | Limitation |
| --- | --- | --- |
| **F5** | Feedback & ranking | Page cursor is stored in the `sessions` table and survives a restart, capped at page 4; in-process locks, CLIP/anchor caches and SQLite single-writer remain, so multi-process is still unsupported (`#73`). |
| **F6** | Security | Enumeration fixed via 160-bit session tokens (`rs_` prefix + 20 CSPRNG bytes, SHA-256 stored at rest); possession of the token is the authorization — no user identity, no login; `/analyze` mints the first token and validates image type/size/bytes. Expensive routes are limited by IP, token hash and global buckets (`429` + `Retry-After`), but there is no per-user concurrency bound yet. Token sharing shares one session (at most four pages). |
| **F9** | Trait profile | `/trait-profile` fails only when no candidate has CLIP vectors; a missing anchor gives a neutral radar. |
| **F10** | Search & ranking | CLIP is backfilled after the response; trait/aesthetic/profile requests before completion fall back to on-demand encoding. |
| **F11** | DINO inference | Default ONNX Runtime int8 backend needs `onnxruntime` + int8 `.onnx` (`/app/data/dinov2-base.int8.onnx`, `RS_DINO_ONNX_PATH`); Docker auto-creates default artifact once on first start into `app-data`, custom paths not auto-created; numeric output is not bit-identical — keep anchor + candidate embeddings on same backend/precision (re-embed once if numerics differ); `RS_DINO_BACKEND=torch` restores original; int8 needs latency + ranking-agreement check. |
| **F12** | Vinted boundary | API/scrape calls are spaced at least `RS_VINTED_MIN_INTERVAL_SECONDS` (default 2s) process-wide; image-CDN downloads are not spaced; there is no backoff on Vinted 429/5xx yet, and Vinted can still throttle or block the host. |

## Verification & harness

CI requires a change here when `server/api/`, `server/main.py` or `client/src/api.ts` changes — a coupling proxy, not a diagram validator.

```bash
cd server && .venv/bin/python -m ruff check . && .venv/bin/python -m pytest tests -q
cd client && npm test && npm run lint && npm run typecheck && npm run build
# browser E2E (Playwright, mocked app API, no backend):
cd client && npx playwright install chromium && npm run test:e2e
```

Slow phases log `elapsed=`, including the DINO stages (`rank dino init/decode/tensorise/forward/normalise/score`) and `background clip_backfill`. There is a real-browser **Playwright** suite (`npm run test:e2e`, `client/test/e2e/`, **mocked app API / network boundary only**, no real server/Vinted/ML/DB; `npx playwright install chromium`) alongside vitest jsdom tests, and a hermetic **server E2E suite** (`pytest tests` collects `tests/e2e_tests/`: real ASGI app + temp SQLite + stub Vinted + fake ML vectors); **no live Vinted calls** in pytest or E2E; `scripts/verify_native_image_search.py` is an opt-in manual check gated by `RS_ALLOW_LIVE_VINTED=1`.

| Flow | Closest automated coverage |
| --- | --- |
| 01 | `test_smoke.py`, `test_upload_validation.py` (413/415/422, no analysis on rejection), `test_rate_limits.py` (429 + Retry-After, per-IP/token/global buckets, health exempt), `test_seeding.py`, `test_analysis_flow.py`, `test_seed_flow.py`, `test_native_search.py`; client `test/components/SearchActionBar.test.tsx`, `test/state/commands.test.ts`; E2E `test/e2e/upload.spec.ts`, `test/e2e/upload-lightbox.spec.ts`, `test/e2e/keyword.spec.ts`, `test/e2e/keyboard-a11y.spec.ts`, `test/e2e/async.spec.ts`, `test/e2e/error.spec.ts`, `test/e2e/mobile.spec.ts`; server `test_smoke.py` (token 401 + cross-session isolation on all session endpoints), server E2E `e2e_tests/test_analyze_journey.py` (token + analysis + upload/clip_tags/session rows, native image id, keyword mode, best-effort upload failure) |
| 02 | `test_seeding.py`, `test_rank.py`, `test_display.py`, `test_background_clip.py`, `test_native_search.py`, `test_vinted_gate.py` (global spacing, all call sites); client `test/state/commands.test.ts`, `test/App.test.tsx`; E2E `test/e2e/setup.spec.ts`, `test/e2e/search.spec.ts`, `test/e2e/smoke.spec.ts`; server `test_smoke.py` (keyword session mints and returns a token), server E2E `e2e_tests/test_search_journeys.py` (native order + full-pool persistence, native→keyword fallback, keyword-only session, `RS_SEED_MODE=keyword`, keyword 502, 401/404/422 guards) |
| 03 | `test_pool.py`, `test_feedback_flow.py`, `test_rerank.py`, `test_display.py`; client `test/state/search.test.ts`, `test/state/commands.test.ts`; E2E `test/e2e/rating-undo.spec.ts`, `test/e2e/trait-sheet.spec.ts`, `test/e2e/keyboard-a11y.spec.ts`, `test/e2e/error.spec.ts`; server `test_smoke.py` (missing/invalid/revoked token → 401, two tokens cannot reach each other's feedback), server E2E `e2e_tests/test_feedback_journeys.py` (feedback rows, trait lane, page reuse + pages 2–4 cap, undo without fetch, cross-session isolation) |
| 04 | `test_traits.py`, `test_aesthetic_scoring.py`, `test_rerank.py`; client `test/state/search.test.ts`; E2E `test/e2e/style-strip.spec.ts`, `test/e2e/trait-sheet.spec.ts` |
| 05 | `test_profile.py`; E2E `test/e2e/trait-sheet.spec.ts`; server E2E `e2e_tests/test_feedback_journeys.py` (trait-profile axes + item projection) |
| 06 | client `test/state/store.test.ts`, `test/state/store.integration.test.tsx`, `test/state/persistence.test.ts`, `test/state/filters.test.ts`, `test/state/analysis.test.ts`, `test/App.test.tsx`; E2E `test/e2e/persistence.spec.ts`, `test/e2e/keyword.spec.ts`, `test/e2e/search.spec.ts`, `test/e2e/keyboard-a11y.spec.ts` |

<details>
<summary>Manual UI smoke checklist</summary>

1. Start server and client → setup screen: headline, upload tile + keyword field, five marketplace filters always visible, one "Search Vinted" button. No mode tabs. (Keyword field hides once a photo is set + keyword present; suggestions block labelled "Keyword if image search fails".)
2. Upload an image → "Analyzing image…" then suggestion chips (V4 `keyword-chip` styling: calmer pill, wrapping, dark-fill selected) appear **side by side with the reference image** (not under the keyword); category/colours show selected in the filters. Picked photo shows as an image-forward tile; **View** (tile or button under **Replace**) opens a lightbox of the original; **Replace** / drag & drop swaps it; keyword field hides.
3. Search Vinted → results screen with a thin top bar ("N results for …" + Edit); ≤24 cards on native, ordered by Vinted similarity; `background clip_backfill` appears in the log.
4. Tap a card → item sheet (image/title, "View on Vinted ↗", More/Less, trait table, Done). Tap More/Less → the sheet closes, rerank runs, the bottom bar shows progress.
5. Rate a third item → rerank reuses the stored pool; a third tap after that fetches page 2.
6. Reopen the item sheet → "Trait axes debug" is collapsed; expand it to load the radar or "axes unavailable"; queue traits → Done → rerank; reopen to see applied picks.
7. Style line → type a phrase (or tap a suggestion) to rerank; active phrases appear as tokens with ✕; tap ✕ to remove one.
8. Undo → preview, Confirm → rerank with no fetch and one cadence slot returned; add-then-undo fires no fetch.
9. Edit → back to setup with inputs preserved ("A new search resets your ratings."); "← Back to results" returns to the last grid without re-searching; Search again → a new query with feedback cleared.
10. Force a zero-result search → empty state offers "Edit search" and "Clear filters".
11. Reload → keyword and sizes/price/conditions return, results are empty; search type is inferred (no mode persisted).
12. Stop the backend and retry → error path. Optional live check: `RS_ALLOW_LIVE_VINTED=1 python3 scripts/verify_native_image_search.py photo.jpg`.

Record which steps actually ran. Do not claim an E2E pass from unit tests alone.

</details>
