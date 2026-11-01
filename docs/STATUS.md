# Status

The claims pilot from `docs/PLAN.md` is built.

## Built

- `backend/`: FastAPI on SQLite.
  - The database is `undercover.db` at the repo root, or the path in `UNDERCOVER_DB`. It is created and seeded from `data/` on first start, never from `data/evals/` or `data/security/`. The plans, company settings, handlers and policy wording are read from `data/` as they are.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history` (earlier claims only, no personal details), `get_policy_wording`, `get_instructions`, `list_handlers`.
  - Claim workflow: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off_claim`, `release_claim`, and `run_agent`, which starts the agent in the background.
  - A claim is `waiting`, `in_progress`, `awaiting_signoff` or `decided`. An approval over the $1,000 limit in `data/company.json` goes to `awaiting_signoff`, and `pay_claim` refuses it with 409 until a handler signs off. Signing off records the payment. A payment is a database row; no money moves.
  - The agent's instructions are `backend/instructions.md`.
- `agent/`: the UnderCover Agent, `run(claim_id, thread_id)` in `agent/main.py`, built with `create_agent`.
  - Its tools each call one backend operation: `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision` and `pay_claim`. Errors from the backend go back to the model as the tool's result.
  - It fetches its instructions from `get_instructions` on every run.
  - The runner records every tool call, result and reply as a step. If the run fails or ends without a decision, it records why and returns the claim to `waiting`.
  - It uses `openai/gpt-6-luna` at low reasoning effort, or the model in `MODEL_NAME`, such as `openrouter/free`.
- `dashboard/`: React and Vite in the brand styling, light and dark.
  - Queue (`#/`): every claim with its state, decision and payout, and counts per state. Refreshes every three seconds.
  - Claim (`#/claims/<id>`): the claim in full, the policy and earlier claims, the decision with its reason and policy section, the payment, and the agent's steps. "Run the agent" starts the agent on a waiting claim, and the page refreshes every second while the claim is changing. A claim waiting for sign-off has a handler picker and "Sign off and pay".
  - Instructions (`#/instructions`): the agent's instructions, read only.
- `e2e/`: Playwright tests of the queue, a claim, live steps, a payout under the limit, a sign-off over the limit, and the instructions. They run on ports 8100 and 5174 with a fresh database in `e2e/test-results/`, so they never touch `undercover.db` and can run while `npm run dev` is up.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on http://localhost:5173.
- Run the agent from a claim's page, or from the command line while the backend is running: `uv run -m agent CLM-1001` for one claim, `uv run -m agent --all` for every waiting claim.
- To start over with fresh data, stop the backend and delete `undercover.db`.
- `npm run check` runs every check.

## Not built yet

As the spec says: the claims manual, sign-in, real payments and messages to customers. Scoring the agent against `data/evals/` is for a later build.
