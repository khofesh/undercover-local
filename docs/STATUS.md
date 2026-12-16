# Status

The harness from `docs/PLAN_HARNESS.md` is built.

## Built

- `backend/`: FastAPI on SQLite.
  - The database is `undercover.db` at the repo root, or the path in `UNDERCOVER_DB`. It is created and seeded from `data/` on first start, never from `data/evals/` or `data/security/`. The plans, company settings, handlers and policy wording are read from `data/` as they are.
  - Read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `list_sections`, `read_section`, `get_instructions` (the queue and claim instructions), `list_handlers`.
  - `list_sections` and `read_section` serve the policy wording and the claims manual by section. An unknown document or section is a 404, and no other file in `data/` can be read this way.
  - Claim workflow: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off_claim`, `release_claim`, and `run_agent`, which starts the claim agent in the background.
  - A claim is `waiting`, `in_progress`, `awaiting_signoff` or `decided`, and carries an `attempts` count. A failed run releases the claim back to `waiting` with the reason as an error step. A second failure refers it: `decided` with a `refer` decision, payout 0, the policy section "Left for a handler" and no payment.
  - `start_claim` is one conditional update, so two workers cannot both start a claim. A claim cannot be started again once it has left `waiting`, decided twice or paid twice.
  - An approval over the $1,000 limit in `data/company.json` goes to `awaiting_signoff`, and `pay_claim` refuses it with 409 until a handler signs off. Signing off records the payment. A payment is a database row; no money moves.
  - Runs: `start_run`, `get_current_run`, `update_todos` and `finish_run`. A run has a cap, a start time, a to-do list and a summary. To-do statuses are `pending`, `in_progress`, `done` and `handler`.
  - The instructions are `backend/instructions/queue.md` and `backend/instructions/claim.md`.
- `agent/`: two agents built with LangChain's `create_agent`.
  - The queue agent in `agent/queue.py` plans a run, stores its to-do list in the backend and works claims one at a time with `work_claim`. Its tools are `list_waiting_claims`, `write_todos` and `work_claim`, and its cap is enforced in code. It retries a claim that failed once, marks a claim that failed twice as left for a handler, checks for missed waiting claims before it finishes, and saves its last reply as the run's summary.
  - Each `work_claim` builds a fresh claim agent in `agent/claim.py` that works one claim from a clean start. Its tools are `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `record_decision` and `pay_claim`. It no longer receives the whole wording.
  - Every tool call, result and reply is recorded as a step on the claim. Each section read is recorded as a `reading` step, such as "Claims manual: 9. Repeat claims".
  - The claim agent retries a failed model call, stops after 20 model calls, and raises rather than leaving a claim in progress. Its caller releases the claim with the reason.
  - The model is `deepseek/deepseek-v4.1-flash` at low reasoning effort, or the model in `MODEL_NAME`, such as `openrouter/free`. The model client has a timeout.
  - If the queue agent itself fails, the run finishes with the error and any claim still in progress is released.
- Tracing: `agent/tracing.py` sends each agent's work to Langfuse when `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` are set in `.env`; without them the agent runs as before.
  - A claim worked on its own, from the command line or "Run the agent", is a `claim-agent` trace. A queue run is one `queue-agent` trace, with each claim's `claim-agent` nested under the `work_claim` call that started it.
  - Each agent is an `agent` observation whose input is the claim id or the run's cap, and whose output is the decision or the run's summary. Under it, every model call is a generation with its model, tokens and the messages the model saw, and every tool call is a tool observation.
  - Every observation carries `claim_id`, `run_id` and `thread_id` as metadata where they apply, for filtering.
  - The middleware's hooks around the model are not sent: each repeated the whole conversation and showed nothing new.
  - `LANGFUSE_TRACING_ENABLED=false` turns tracing off, and the tests always do. `LANGFUSE_TRACING_ENVIRONMENT=development` keeps trial runs apart from real ones.
  - Not captured yet: the model's thinking text, which `ChatOpenAI` drops (only its token count arrives), and cost, as Langfuse has no price for `deepseek/deepseek-v4.1-flash`.
- `dashboard/`: React and Vite in the brand styling, light and dark.
  - Queue (`#/`): every claim with its state, decision and payout, and counts per state. The "Current run" panel shows when the run started, its cap, its to-do list with a chip per status and its summary. It refreshes every three seconds with the queue.
  - Claim (`#/claims/<id>`): the claim in full, the policy and earlier claims, the decision with its reason and policy section, the payment, the sections the agent read, the number of attempts, and the agent's steps. "Run the agent" starts the claim agent on a waiting claim, and the page refreshes every second while the claim is changing. A claim waiting for sign-off has a handler picker and "Sign off and pay".
  - Instructions (`#/instructions`): both sets of instructions, under "Running the queue" and "Working a claim", read only.
- `e2e/`: Playwright tests of the queue, a claim, live steps, a payout under the limit, a sign-off over the limit, the current run and its to-dos, a reading step and both sets of instructions. They run on ports 8100 and 5174 with a fresh database in `e2e/test-results/`, so they never touch `undercover.db` and can run while `npm run dev` is up.

A live run capped at five claims on the default model worked CLM-1001 to CLM-1005: four were approved and paid, CLM-1003 was approved for $3,750.00 and waits for a handler's sign-off, and the other twenty claims stayed waiting.

## Running it

- `npm run dev` starts the backend on port 8000 and the dashboard on http://localhost:5173.
- Run the agent from the command line while the backend is running:
  - `uv run -m agent` works every waiting claim in a run.
  - `uv run -m agent --limit 5` caps the run at five claims.
  - `uv run -m agent CLM-1001` works one claim with the claim agent.
- To start over with fresh data, stop the backend and delete `undercover.db`.
- `npm run check` runs every check.

## Not built yet

As the spec says: sign-in, real payments and messages to customers. Scoring the agent against `data/evals/` is for a later build.
