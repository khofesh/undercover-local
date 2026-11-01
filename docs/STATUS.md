# Status

The claims pilot from `docs/PLAN.md`, in progress.

## Built

- `backend/`: FastAPI on SQLite. The database is `undercover.db` at the repo root, or the path in `UNDERCOVER_DB`, created and seeded from `data/` on first start (never from `data/evals/` or `data/security/`). Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `get_instructions`, `list_handlers`. The agent's instructions are in `backend/instructions.md`.
- `agent/`: the skeleton's hello-world agent.
- `dashboard/`: the skeleton's health page.
- `e2e/`: one test of that page.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on port 5173.
- To start over with fresh data, stop the backend and delete `undercover.db`.
