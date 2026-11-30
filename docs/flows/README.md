# Living E2E flow diagrams

Current system behavior, one visual layer per section. If the code and a diagram disagree, treat that as drift and fix it in the same task. Node colours group layers; detail lives in the decisions under each flow.

Last verified: **2026-11-30**, branch `main` at `8925502` + issue #62 changes in the working tree.

## System map

Routes adapt HTTP to services; services own orchestration and all SQLite access. There is no auth (F6). Orange is the only external boundary; red faults are listed in the fault map.

```mermaid
flowchart LR
    classDef client fill:#0d2440,stroke:#4aa3ff,color:#dbeafe,stroke-width:2px;
    classDef route fill:#241a3b,stroke:#a78bfa,color:#ede9fe,stroke-width:2px;
    classDef service fill:#0f2e24,stroke:#34d399,color:#d1fae5,stroke-width:2px;
    classDef external fill:#3a2410,stroke:#fb923c,color:#fed7aa,stroke-width:2px;
    classDef storage fill:#2a2f36,stroke:#cbd5e1,color:#e2e8f0,stroke-width:2px;

    subgraph Client["React client"]
        UI(["UI + store"])
        API(["api.ts"])
    end

    subgraph Routes["FastAPI routes"]
        AN{{"POST /analyze"}}
        FI{{"POST /fetch_initial"}}
        RR{{"POST /rerank_batch"}}
        UF{{"POST /undo_feedback"}}
        TP{{"GET /trait-profile"}}
        LF{{"GET /feedback/last"}}
    end

    subgraph Services["Search + ML services"]
        EV[["Repository"]]
        SEED[["Seed + fallback"]]
        DN(("DINOv2"))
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
    API --> AN & FI & RR & UF & TP & LF
    AN --> CL & EV & SEED
    FI --> SEED & DN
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
    class AN,FI,RR,UF,TP,LF route
    class EV,SEED,DN,CL,FD,PR,AL service
    class VI external
    class DB,FS storage
```

## Flow index

| Flow | Entry points (client → server) |
| --- | --- |
| [01: Image analysis](#flow-01-image-analysis) | `SearchActionBar.tsx`, `state/commands.ts`, `api.ts` → `routes/analyze.py`, `identifier.py`, `eval_db.py` |
| [02: Initial search](#flow-02-initial-search) | `PreferencesPanel.tsx`, `state/commands.ts`, `api.ts` → `routes/search.py`, `seed_flow.py`, `rank.py`, `eval_db.py` |
| [03: Feedback](#flow-03-feedback-and-undo) | `ProductCard.tsx`, undo bar, `state/commands.ts`, `api.ts` → `routes/search.py`, `feedback_flow.py`, `pool.py`, `rerank.py` |
| [04: Trait tuning](#flow-04-trait-tuning-and-style-strip) | `StyleStrip.tsx`, `TraitSheet.tsx`, `state/commands.ts` → `routes/search.py`, `rerank.py`, `trait_scoring.py`, `aesthetic_scoring.py` |
| [05: Trait profile](#flow-05-trait-profile) | `TraitSheet.tsx`, `state/commands.ts` → `routes/search.py`, `profile.py` |
| [06: Session state](#flow-06-preferences-and-session-state) | `state/store.tsx`, `state/persistence.ts`, `App.tsx`, `PreferencesPanel.tsx` |

Paths are relative to `client/src/` and `server/`. There are no browser E2E specs; see Verification.

## Flow 01: Image analysis

Upload a reference photo, extract search signals, and seed the filter panel.

```mermaid
flowchart TD
    U[Upload image] --> A[POST /analyze]
    A --> C[CLIP tags + anchor vectors]
    A --> NU[Guest upload query image]
    NU --> NID[(Vinted image id)]
    NU -. failure .-> KF[Keyword fallback]
    C --> S[(Upload + vectors + id)]
    NID --> S
    KF --> S
    S --> K[Seed keyword / colour / category]
    K --> P[Open filters]
    P --> N[Initial search]
    U -. no image .-> BLOCK[Client rejects]
```

**Design decisions**

- One image = one `upload_id` = one session. Suggestions seed category/colours and open the filters; a search requires an analyzed upload.
- The query image is uploaded to Vinted best-effort and only its id is stored. A failed upload or `RS_SEED_MODE=keyword` sends the next search down the keyword fallback.
- Anchor DINO and FashionCLIP vectors are stored. Image bytes are written only with the dev flag `RS_SAVE_UPLOAD_IMAGES`.

## Flow 02: Initial search

Turn the reference image and filters into a ranked, persisted candidate pool.

```mermaid
flowchart TD
    A[Apply filters] --> Q[POST /fetch_initial]
    Q -- native: image id --> V[(Vinted)]
    Q -- fallback: search_text --> V
    V --> P[Parse RSC or HTML]
    P --> D[DINO batch 16]
    D --> R[Rank by DINO cosine]
    R --> S[(Persist full pool)]
    S --> G[Return top 24]
    S -. background .-> C[CLIP backfill]
    S -. async write .-> F2[⚠ F2]
    Q -. failure .-> ERR[Upstream / batch error]
```

**Design decisions**

- Native search sends `search_by_image_id` plus filters (keyword dropped); the fallback sends `search_text`. Filters may be ignored by Vinted; there is no local re-filtering.
- DINO cosine ranks the whole stored pool; CLIP vectors are generated in the background after the response (F10). The DB write is also async (F2).
- Native responses are capped to 24 items ordered by Vinted's ordinal score **within that one response only** — never across pages, never exposed to the client, never used in a rerank. DINO still owns every rerank; the keyword fallback returns the whole pool.

## Flow 03: Feedback and undo

Each tap reranks the stored pool; the third tap also manages catalogue pages.

```mermaid
sequenceDiagram
    participant UI as React
    participant API as FastAPI
    participant FB as feedback_flow
    participant V as Vinted
    participant ML as Rerank
    participant DB as SQLite

    UI->>API: /rerank_batch or /undo_feedback
    alt undo
        API->>FB: undo and rerank
        FB->>DB: delete last feedback row
        Note over FB: no page fetch (cadence-neutral)
    else feedback
        FB->>DB: insert event(s)
        Note over UI: 3rd tap: first rerank reuses pool, later ones fetch a page
        FB->>V: fetch next page (pages 2–8)
        V-->>FB: listings
        FB->>ML: rank and insert unseen
    end
    FB->>DB: read pool + full feedback history
    FB->>ML: rerank
    ML-->>UI: capped pool (≤24 on native)
    Note over FB: cursor is in-process (F5)
```

**Design decisions**

- Every event reranks all stored items with the full feedback history; last-write-wins dedupe happens when the history is folded. Native responses are capped to 24.
- The client asks for a page on the third tap; the first such request for a native upload reuses the stored 96 instead. Later requests fetch pages 2–8, fail-soft, with an in-process cursor (F5).
- Undo deletes the last feedback row, reranks without fetching, gives back one cadence slot, and needs explicit confirmation; aesthetic chips are undone by untoggling them.
- The `upload_id` defines the session: re-searching keeps filters and steering, a new upload starts fresh.

## Flow 04: Trait tuning and style strip

Steer with fixed physical traits (Tune sheet) or absolute free-text style phrases (StyleStrip).

```mermaid
sequenceDiagram
    participant UI as StyleStrip + TraitSheet
    participant API as FastAPI
    participant ML as Rerank + CLIP

    UI->>API: aesthetic events on chip tap
    UI->>API: physical events on Done
    API->>ML: rerank
    ML-->>UI: capped pool
    Note over ML: aesthetic: last write wins per phrase, absolute, no clicked item
    Note over ML: physical: last write wins per item + concept
```

**Design decisions**

- Physical traits use a closed vocabulary; the sheet queues picks until Done. Aesthetic phrases apply immediately and are absolute — direction comes from the phrase, not a clicked item or the anchor.
- The two lanes stay separate: aesthetic events never feed the visual intent vector. Last-write-wins per `(item_url, concept)` and per phrase; flat axes, blank phrases and missing vectors skip the event.

## Flow 05: Trait profile

A read-only debug projection of the scorer's trait axes. Reranking does not depend on it.

```mermaid
sequenceDiagram
    participant UI as TraitSheet
    participant API as FastAPI
    participant P as profile
    participant DB as SQLite
    participant ML as CLIP + axes

    UI->>API: GET /trait-profile on open
    API->>P: build_trait_profile
    P->>DB: latest query + anchor
    P->>ML: ensure CLIP vectors, project axes
    alt vectors available
        ML-->>UI: radar
    else missing anchor or vectors
        API-->>UI: axes unavailable (F9)
    end
```

**Design decisions**

- Projects stored anchor and item CLIP vectors onto fixed axes with pool-wide mean/spread; no feedback history is folded in.
- Loaded on sheet open and after applying picks. A fresh pool may trigger on-demand CLIP encoding (F10); failure leaves ranking untouched.

## Flow 06: Preferences and session state

What survives analysis, searches, and reloads.

```mermaid
flowchart TD
    M[App mount] --> L[(localStorage)]
    L --> R[Restore sizes / price / conditions]
    R --> P[Filters panel]
    A[Analyze image] --> D[Seed category + colours]
    D --> P
    P --> Q[Apply filters → search]
    Q --> N[New search keeps filters]
    N --> P
```

**Design decisions**

- The client is store-first: one `AppState` tree, one root reducer, async I/O in commands, UI components send intents only. One status union covers requests; undo has one stage marker.
- Sizes, price and conditions persist in `localStorage`; category and colours are session-only and analysis-seeded. A new search keeps filters and steering but clears results, counter and profile.

## Integration & fault map

### HTTP surface

| Method | Path | Handler | Notes |
| --- | --- | --- | --- |
| `GET` | `/health` | `routes/health.py` | Liveness. |
| `POST` | `/analyze` | `routes/analyze.py` | Multipart upload; stores anchor vectors and best-effort Vinted image id. |
| `POST` | `/fetch_initial` | `routes/search.py` | Native or keyword seed; returns top 24 on native, full pool on keyword. |
| `POST` | `/rerank` | `routes/search.py` | Legacy single-event rerank. |
| `POST` | `/rerank_batch` | `routes/search.py` | Feedback path; native response capped to 24. |
| `POST` | `/undo_feedback` | `routes/search.py` | Remove last event and rerank; never fetches. |
| `GET` | `/feedback/last` | `routes/search.py` | Undo preview, 404 if none. |
| `GET` | `/trait-profile` | `routes/search.py` | Debug projections; needs CLIP vectors. |
| `GET` | `/` , `/manifest.json` , `/assets/*` | `main.py` | Built client assets. |

No auth, sessions, tokens or ownership checks; upload IDs are enumerable (F6).

### External boundaries

| Boundary | Used by | Failure behaviour |
| --- | --- | --- |
| Vinted guest upload + image-search catalog | `native_search.py` | Seed failure → keyword fallback; page failure → skip page. |
| Vinted keyword HTML | `scraper.py` | Non-200 → 502. |
| Vinted image CDN | `rank.py`, `background_clip.py` | Failed downloads skip items; model errors drop a batch or are logged in the background. |
| DINOv2 / FashionCLIP | `rank.py`, `identifier.py`, `traits.py` | Lazy singletons, warmed at lifespan when `RS_WARM_MODELS=1`. |
| SQLite (`RS_DB_PATH`) | repository, `eval_db.py` | Schema owned by Alembic; single-process assumption for in-process caches. |
| Upload disk (`RS_SAVE_UPLOAD_IMAGES`) | `eval_db.py`, `repository.py` | Dev only; prod stores vectors, not images. |

### Fault map

| ID | Area | Limitation |
| --- | --- | --- |
| **F1** | Search & upload | `/fetch_initial` with `uploadId: 0` returns 500. |
| **F2** | Search & upload | `/fetch_initial` returns before the DB write; early feedback can race it. |
| **F5** | Feedback & ranking | Page cursor is in-process and capped at page 8. |
| **F6** | Security | No auth or ownership checks. |
| **F9** | Trait profile | `/trait-profile` fails without anchor or candidate CLIP vectors. |
| **F10** | Search & ranking | CLIP is backfilled after the response; trait/aesthetic/profile requests before completion fall back to on-demand encoding. |

## Verification & harness

CI requires a change here when `server/api/`, `server/main.py` or `client/src/api.ts` changes — a coupling proxy, not a diagram validator.

```bash
cd server && .venv/bin/python -m ruff check . && .venv/bin/python -m pytest tests -q
cd client && npm test && npm run lint && npm run typecheck && npm run build
```

Slow phases log `elapsed=`, including the DINO stages (`rank dino init/decode/tensorise/forward/normalise/score`) and `background clip_backfill`. There is **no browser E2E suite** and no live Vinted calls in pytest; `scripts/verify_native_image_search.py` is an opt-in manual check gated by `RS_ALLOW_LIVE_VINTED=1`.

| Flow | Closest automated coverage |
| --- | --- |
| 01 | `test_smoke.py`, `test_seeding.py`, `test_analysis_flow.py`, `test_seed_flow.py`, `test_native_search.py`; client `SearchActionBar.test.tsx`, `commands.test.ts` |
| 02 | `test_seeding.py`, `test_rank.py`, `test_display.py`, `test_background_clip.py`, `test_native_search.py`; client `commands.test.ts` |
| 03 | `test_pool.py`, `test_feedback_flow.py`, `test_rerank.py`, `test_display.py`; client `search.test.ts`, `commands.test.ts` |
| 04 | `test_traits.py`, `test_aesthetic_scoring.py`, `test_rerank.py`; client `search.test.ts` |
| 05 | `test_profile.py` |
| 06 | client `store.test.ts`, `store.integration.test.tsx`, `persistence.test.ts`, `filters.test.ts` |

<details>
<summary>Manual UI smoke checklist</summary>

1. Start server and client; upload an image → suggestions appear, filters auto-open.
2. Apply filters → ≤24 cards on native, ordered by Vinted similarity; `background clip_backfill` appears in the log.
3. Tap More/Less twice → rerank without a page fetch.
4. Third tap → rerank reuses the stored pool; a third tap after that fetches page 2.
5. Open Tune → radar loads or shows axes unavailable; queue traits → Done → rerank; reopen to see applied picks.
6. Style strip → tap a chip to rerank; tap again to remove it.
7. Undo → preview, Confirm → rerank with no fetch and one cadence slot returned; add-then-undo fires no fetch.
8. Stop the backend and retry → error path. Optional live check: `RS_ALLOW_LIVE_VINTED=1 python3 scripts/verify_native_image_search.py photo.jpg`.

Record which steps actually ran. Do not claim an E2E pass from unit tests alone.

</details>
