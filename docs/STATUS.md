# Status

The claims pilot from `docs/PLAN.md`, in progress.

## Built

- `backend/`: FastAPI on SQLite. The database is `undercover.db` at the repo root, or the path in `UNDERCOVER_DB`, created and seeded from `data/` on first start (never from `data/evals/` or `data/security/`). Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `get_instructions`, `list_handlers`. Claim steps and payments: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off_claim`, `release_claim`. A claim is `waiting`, `in_progress`, `awaiting_signoff` or `decided`. The backend refuses to pay a payout over the $1,000 limit (`data/company.json`) until a handler signs off, and signing off records the payment. The agent's instructions are in `backend/instructions.md`.
- `agent/`: the skeleton's hello-world agent.
- `dashboard/`: the skeleton's health page.
- `e2e/`: one test of that page.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on port 5173.
- To start over with fresh data, stop the backend and delete `undercover.db`.
