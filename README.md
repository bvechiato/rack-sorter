# Rack Sorter

## What Rack Sorter Does

Rack Sorter is a fashion discovery app that helps users find clothing listings visually similar to a reference image. A user uploads a photo, the app analyzes the image, and then it searches Vinted for items that match the visual style and selected filters. Results can be refined in place with "More/Less like this" or with per-trait controls (sleeves, neckline, length, pattern, fit).

## Features

- Image upload with automatic keyword, colour and category suggestions.
- Marketplace filters for size, category, colour, price and condition.
- Visual similarity ranking using a greyscale DINOv2 embedding, so matches follow shape and silhouette rather than exact colour.
- Relevance feedback:
  - **More / Less** steers the visual intent toward or away from a listing.
  - **⚙ Tune** applies a fixed trait (e.g. more sleeves, less pattern) relative to the uploaded photo.
- Each feedback request also fetches one more catalogue page, so refined searches can surface listings the first page did not contain.
- Optional debug view of the trait axes behind the `Tune` sheet.


## Architecture

```mermaid
flowchart TB
    User["Browser (React + Vite SPA)"]

    subgraph Web["FastAPI Web Tier (local or slim Docker container)"]
        API["FastAPI Routes (/analyze, /fetch_initial, /search_keyword, /fetch_more, /rerank_batch, /trait-profile)"]
        Logic["Scoring, Feedback Drift, Traits & Text Cache"]
        DB[("SQLite DB (uploads, pools, vectors, feedback)")]
        MLB{"MLBackend (RS_ML_BACKEND)"}
        Local["LocalMLBackend (ONNX int8 / PyTorch CPU)"]
        ModalClient["ModalMLBackend (ml_client.py, Bearer auth)"]

        API --> Logic
        API --> DB
        API --> MLB
        Logic --> MLB
        MLB -->|"local (default)"| Local
        MLB -->|"modal"| ModalClient
    end

    subgraph Modal["Modal Serverless GPU (NVIDIA T4, scale-to-zero)"]
        GPU["modal_ml/app.py (DINOv2 + FashionCLIP)"]
    end

    subgraph Vinted["Vinted"]
        Cat["Catalog & Image Search"]
        CDN["Image CDN (thumbnails)"]
    end

    User <-->|"HTTP"| API
    API <-->|"Catalog listings + query photo"| Cat
    ModalClient <-->|"HTTPS JSON (/embed_dino, /embed_clip_*, /ping)"| GPU
    GPU -->|"Parallel HTTPS download"| CDN
```

### Layer Responsibilities

- **Client (`client/`):** React + Vite interface for photo uploads, keyword/filter controls, visual result grids, and relevance feedback (`More`, `Less`, `Tune`, `Undo`). Served statically by FastAPI in Docker.
- **Server (`server/`):** FastAPI engine owning everything stateful and product-specific—sessions, rate limiting, Vinted catalog seeding/scraping, cosine similarity & feedback steering, trait axes, in-memory CLIP text caching, and SQLite persistence.
- **ML Boundary (`server/service/ml_backend.py`):** A single `MLBackend` protocol isolates all inference behind `RS_ML_BACKEND`:
  - **`local` (default):** Runs DINOv2 (int8 ONNX Runtime or PyTorch) and FashionCLIP in-process—ideal for offline development and hermetic tests.
  - **`modal`:** Offloads stateless DINOv2 and FashionCLIP inference (plus candidate thumbnail downloads) to `modal_ml/app.py` on a scale-to-zero NVIDIA T4 GPU. Local ML libraries (`torch`, `transformers`, `onnxruntime`) are never imported in this mode.

## Running the App Locally

- Server:
  - `cd server`
  - `python -m venv .venv && source .venv/bin/activate`
  - `pip install -r requirements.txt`
  - `uvicorn main:app --reload --host 127.0.0.1 --port 8000`

- Client (in a second terminal):
  - `cd client`
  - `npm install`
  - `npm run dev`

`npm run dev` regenerates `client/src/types/api.d.ts` from the running server (`/openapi.json`) and then starts Vite on <http://localhost:3000>. The client proxies `/analyze`, `/fetch_initial`, `/fetch_more`, `/search_keyword`, `/rerank`, `/rerank_batch`, `/undo_feedback`, `/feedback`, `/trait-profile`, and `/warm` to the backend on port 8000.

## Running with Docker

Build the React app and start the single container (FastAPI serves both the API and the built client) at <http://localhost:8000>:

```bash
docker compose up --build
```

### Option A: Modal Serverless GPU (Recommended for Production)

Offload DINOv2 and FashionCLIP to Modal (`modal_ml/app.py`) so the FastAPI container uses the slim `runtime-modal` image (no PyTorch/ONNX/transformers) and can run on a small VPS:

1. **Create a shared bearer token and store it in Modal:**
   ```bash
   openssl rand -hex 32
   modal secret create rack-sorter-ml RS_MODAL_TOKEN="<your-token>"
   ```
2. **Deploy the Modal GPU service** and copy the printed `https://...modal.run` URL:
   ```bash
   modal deploy modal_ml/app.py
   ```
3. **Configure your root `.env`** (gitignored and dockerignored):
   ```bash
   RS_DOCKER_TARGET=runtime-modal
   RS_ML_BACKEND=modal
   RS_MODAL_URL=https://<your-modal-url>
   RS_MODAL_TOKEN=<your-token>
   # Optional: RS_MODAL_TIMEOUT_SECONDS=60
   ```
4. **Build and run:**
   ```bash
   docker compose up --build
   ```

### Option B: Local In-Process ML (Default)

With `RS_ML_BACKEND=local` (the default), two named volumes keep state across container recreations: `app-data` (SQLite database, uploaded images, and generated ONNX artifacts) and `hf-cache` (downloaded model weights). With warming enabled (the compose default), startup downloads both models into `hf-cache` (~1 GB); later starts reuse them. DINOv2 uses **int8 ONNX Runtime by default** (exported once to `/app/data/dinov2-base.int8.onnx`; set `RS_DINO_BACKEND=torch` to restore PyTorch). Allow a few GB of disk and ~2–4 GB of RAM.

### Docker Notes

- Override `RS_HOST` / `RS_PORT` if port 8000 is already in use (e.g. `RS_PORT=8001 docker compose up -d`). For a temporary public HTTPS URL, run `cloudflared tunnel --url http://localhost:8000`.
- Run a single container/replica — the page cursor, CLIP cache, and SQLite writer are process-local.
- Build **on the machine that will run the container** (arm64 vs x86_64).

## Tests

- Server: `cd server && .venv/bin/python -m pytest tests -q`
- Client unit/component/integration (vitest): `cd client && npm test`
- Client browser E2E (Playwright, mocked app API, no backend): `cd client && npx playwright install chromium && npm run test:e2e`
- Client typecheck + production build: `cd client && npm run typecheck && npm run build`
- Client `lint`: `cd client && npm run lint`
- Type generation (needs a server on `:8000`): `cd client && npm run generate-types`

---

Live backend sequence diagrams and UI flow storyboards are generated from the E2E suites and published to GitHub Pages: <https://bvechiato.github.io/rack-sorter/>.
