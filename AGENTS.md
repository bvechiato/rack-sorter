# AGENTS.md

## Commands
- Server: `cd server && .venv/bin/python -m ruff check . && .venv/bin/python -m pytest tests -q`
- Client: `cd client && npm run lint && npm run typecheck && npm run build && npm test`
- Client E2E: `cd client && npm run test:e2e`

## Rules
- **Flows come from E2E tests, not prose.** Update `server/tests/e2e/` or `client/test/e2e/` for behavior changes (keep `SUITE_TITLE` / `@flow_title` and `test.describe` / `test` titles product-friendly in the E2E test files).
- **No unrequested `.md` files.** Do not create new markdown docs, plans, or changelogs unless explicitly asked.
- **No import-time side effects (server).** Construct ML models and DB connections in `lifespan` or lazy getters, never at module import.
- **Never hit live Vinted in tests.** Keep tests hermetic (live smoke check is opt-in via `RS_ALLOW_LIVE_VINTED=1`).
- **Git requires explicit permission.** Never commit, stage, push, switch/reset branches, or open/merge PRs unless explicitly asked in the current request.
