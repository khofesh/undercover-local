# Status

The claims pilot from `docs/PLAN.md`, in progress.

## Built

- `backend/`: FastAPI on SQLite. The database is `undercover.db` at the repo root, or the path in `UNDERCOVER_DB`, created and seeded from `data/` on first start (never from `data/evals/` or `data/security/`). Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `get_instructions`, `list_handlers`. Claim steps and payments: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off_claim`, `release_claim`. A claim is `waiting`, `in_progress`, `awaiting_signoff` or `decided`. The backend refuses to pay a payout over the $1,000 limit (`data/company.json`) until a handler signs off, and signing off records the payment. The agent's instructions are in `backend/instructions.md`.
- `agent/`: the UnderCover Agent, `run(claim_id, thread_id)` in `agent/main.py`, built with `create_agent`. Its tools each call one backend operation: `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision` and `pay_claim`. It fetches its instructions from `get_instructions`. The runner records every tool call, result and reply as a step, and returns the claim to the queue if the run fails or ends without a decision. The backend's `run_agent` starts it in the background.
- `dashboard/`: React and Vite in the brand styling, light and dark. The queue (`#/`) shows every claim with its state, decision and payout, and refreshes every three seconds. The claim page (`#/claims/<id>`) shows the claim in full, the policy and earlier claims, the agent's decision with its reason and policy section, the payment, and the agent's steps. A "Run the agent" button starts the agent on a waiting claim, and the page refreshes every second while the claim is changing. A claim waiting for sign-off has a handler picker and a "Sign off and pay" button. The instructions page (`#/instructions`) shows the agent's instructions, read only.
- `e2e/`: one test of that page.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on port 5173.
- `uv run -m agent CLM-1001` runs the agent on one claim, and `uv run -m agent --all` on every waiting claim. The backend must be running. It uses `openai/gpt-6-luna`, or the model in `MODEL_NAME`, such as `openrouter/free`.
- To start over with fresh data, stop the backend and delete `undercover.db`.
