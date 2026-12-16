# Status

The durable-state build from `docs/PLAN_DURABLE.md` is built.

## Built

- `backend/`: FastAPI on SQLite in WAL mode, with a 30-second busy timeout.
  - The database is `undercover.db` at the repo root, or the path in `UNDERCOVER_DB`. It is created and seeded from `data/` on first start, never from `data/evals/` or `data/security/`.
  - `npm run seed` runs `backend/seed.py`, which empties every table and reloads the 25 waiting claims, 50 policies and customers from `data/` in one transaction, without deleting the database file, so it works while `npm run dev` is running.
  - Read operations: `list_claims`, `get_claim` (including `thread_id`, payment and sign-off details), `get_policy`, `get_claim_history`, `get_policy_wording`, `list_sections`, `read_section`, `get_instructions`, `list_handlers`.
  - Payout rules: `backend/payout.py` holds the rules from the lab: per-item and electronics add-on limits, hotel rooms and nights, meals without receipts, the $100 cash cap, paid by others, deductible, benefit maximum including the trip-cost cap, rounding to cents and the floor at zero. Plans and the approval limit come from `data/plans.json` and `data/company.json` through `db.plans()` and `db.company()`. `calculate_payout` (`POST /api/payout`) returns `{calculation, payout, needs_sign_off}`; an unknown policy is 404 and invalid benefit or line kind is 422.
  - Claim workflow: `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off_claim`, `release_claim`, `run_agent`.
    - A claim is `waiting`, `in_progress`, `awaiting_signoff` or `decided`, and stores its current `thread_id` and `attempts`. Starting a waiting claim generates and stores a fresh `thread_id` in one conditional update.
    - `record_decision` and `pay_claim` check and write in one `BEGIN IMMEDIATE` transaction. A repeat of the same decision or payment is treated as done and returns the claim; a different decision, or a payment for another amount, is refused with 409.
    - An approval over the $1,000 limit in `data/company.json` goes to `awaiting_signoff`. `pay_claim` refuses it with 409 until a sign-off row exists.
    - `sign_off_claim` checks the handler's authority, saves who signed off and when, and moves the claim to `in_progress` without paying. After the transaction commits, the backend calls `POST {UNDERCOVER_AGENT}/claims/{claim_id}/resume` in a background task, catching connection errors; the sign-off stands if the agent service is unreachable. The default address is `http://127.0.0.1:8002`.
    - `pay_claim` records the payment with the signing handler and sign-off time when there was one, and moves the claim to `decided`. A repeated call with the same amount returns the claim; a different amount is 409.
    - A failed run releases the claim back to `waiting` with its attempts increased and an error step. A second failure refers it: `decided` with a `refer` decision, payout 0, "Left for a handler" and no payment.
  - Runs: `start_run`, `get_current_run`, `update_todos`, `finish_run`. A run has a cap, start and finish times, a to-do list and a summary.
  - The instructions are `backend/instructions/queue.md` and `backend/instructions/claim.md`. The claim instructions tell the agent to work out an approval with `calculate_payout`, record the decision, and leave payment to the system.
- Usage: `model_calls` holds each model reply's tokens and OpenRouter cost, and `claim_work` holds each claim graph invocation's working seconds, each with a nullable `run_id`. The default model is `openai/gpt-6-luna` with low reasoning effort; `MODEL_NAME` overrides it with no reasoning effort.
- `agent/`:
  - The queue agent (`agent/queue.py`) stays on `create_agent` with middleware. It plans a run, stores the to-do list, works waiting claims one at a time with `work_claim` and checks for missed waiting claims. Before a run starts it resumes any claim left `in_progress` on its stored thread without increasing attempts or counting it against the new run's cap, and finishes an earlier run left without a finish time with the summary "The run was stopped and picked up by the next run." Its tools are `list_waiting_claims`, `write_todos` and `work_claim`.
  - The claim agent (`agent/claim.py`) is a hand-written LangGraph `StateGraph`. Its state holds the conversation, the claim id and the model call count. Its nodes are:
    - `agent`: calls the model with tools, retries a failed call twice (three attempts total), stops after 30 model calls and records the reply's steps.
    - `tools`: runs tool calls and records each tool result; reading a section records a `reading` step such as "Claims manual: 9. Repeat claims". Tool errors and backend refusals come back to the model as `ToolMessage` text.
    - `check`: fetches the claim from the backend and raises if there is no decision on an in-progress claim; sends a held approval to `approval`, an approved unpaid claim to `pay`, and ends for decline, refer or an existing payment.
    - `approval`: calls `interrupt()` with the claim id, payout and reason; the state is saved with the interrupt pending.
    - `pay`: reads the approved payout from the claim and calls `pay_claim` on the backend, once; a repeat is treated as done.
  - The claim agent's tools are `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `calculate_payout` and `record_decision`. It no longer has a `pay_claim` tool. It reads no files from `data/`.
  - Progress is saved after every node with LangGraph's synchronous `SqliteSaver` in `checkpoints.db` at the repo root, or the path in `UNDERCOVER_CHECKPOINTS`, which is separate from `undercover.db`. The checkpointer opens with WAL and a 30-second busy timeout; graph invocations use `durability="sync"`.
  - A stopped claim stays `in_progress` and the next run resumes it on the same thread id with the same attempts. A claim that errors is released to `waiting` with its attempts increased; its next start gets a new thread id and a fresh graph, and old checkpoints are not reused.
  - `agent/service.py` is the agent's small FastAPI web service, started by `npm run dev` on port 8002. It has `GET /health` and `POST /claims/{claim_id}/resume` (operation id `resume_claim`, returns 202), resumes one claim at a time per claim using the shared checkpointer, and flushes tracing when done. On startup it picks up claims left `in_progress`, retrying briefly if the backend is not ready.
  - Model: `deepseek/deepseek-v4.1-flash` at low reasoning effort, or the model in `MODEL_NAME`, such as `openrouter/free`. The model client has a timeout.
  - Tracing: `agent/tracing.py` sends work to Langfuse when `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` are set in `.env`; `LANGFUSE_TRACING_ENABLED=false` turns it off and tests disable it.
    - A queue run is one `queue-agent` trace. Every claim's work is its own `claim-agent` trace in a session whose id is the claim's thread id, with `claim_id`, `thread_id` and `run_id` metadata. Pre-pause work and resumed work after sign-off share the same thread and session.
    - Model calls are generations and tool calls are tool observations, with middleware hook spans filtered out. `tracing.flush()` runs at the end of command-line and service work.
  - `uv run -m agent` starts queue runs; `--limit 5` caps the newly started waiting claims. `uv run -m agent CLM-1001` works one claim. The CLI loads `.env` only when run as the command.
- `dashboard/`: React and Vite in the brand styling, light and dark.
  - Queue (`#/`): every claim with its state, decision and payout, and counts per state; the Current run panel shows start time, cap, to-do chips and summary. Refreshes every three seconds.
  - Claim (`#/claims/<id>`): the claim, policy, earlier claims, decision, payment, sections read, attempts and steps. "Run the agent" starts a waiting claim. A claim waiting for sign-off has a handler picker and "Sign off". After sign-off the claim shows as in progress with who signed off and when, and that the agent is paying, while the page keeps polling every second. A paid claim shows the amount, paid time, signer and sign-off time.
  - Instructions (`#/instructions`): both sets of instructions, read only.
- `e2e/`: Playwright tests with a stand-in agent service (`e2e/agent-stub.mjs`) on port 8003, their own database and checkpoints file in `e2e/test-results/`, and `UNDERCOVER_AGENT` pointed at the stand-in. They cover the queue, a claim, live steps, the under-limit payout, the sign-off showing in progress and reaching the stand-in, the current run and to-dos, a reading step, and both instructions.
- Tests: Python uses stub models and isolated databases/checkpoints; dashboard uses vitest; no test needs `.env` or a network or model.

## Live checks

- `npm run seed` and `npm run dev`, then `uv run -m agent --limit 5` on the default model worked five claims (CLM-1001 to CLM-1005): four approved and paid, CLM-1003 approved for $3,750.00 and held for sign-off. Signing CLM-1003 off as Dana Whitfield on the dashboard paid it in 1.3 seconds, with the handler and time shown on the paid line.
- Reseeding and killing a live run after CLM-1001's first steps, then starting the next run, finished the stopped run with its summary, carried CLM-1001 on with the same thread id, attempts 0, one decision and one payment, and started the new run's five claims.
- During live runs no request or step failed with `database is locked`, and the dashboard refreshed from no steps to working steps and then to paid while the agent worked.
- Through Langfuse's API, CLM-1003's session id was its thread id `CLM-1003-cf44b357` and held both the pre-pause trace and the post-sign-off payment trace.

## Running it

- `npm run dev` starts the backend on port 8000, the agent service on port 8002 and the dashboard on http://localhost:5173. It passes `.env` to the Python processes.
- `npm run seed` empties every table and reloads the queue, policies and customers from `data/` while `npm run dev` is running.
- Run the agent from the command line while the backend is running:
  - `uv run -m agent` recovers any in-progress or stopped work, then works the waiting claims in a run.
  - `uv run -m agent --limit 5` caps newly started claims at five.
  - `uv run -m agent CLM-1001` works one claim.
- Environment settings: `UNDERCOVER_DB` (default `undercover.db`), `UNDERCOVER_CHECKPOINTS` (default `checkpoints.db`), `UNDERCOVER_AGENT` (default `http://127.0.0.1:8002`), `MODEL_NAME` (default `deepseek/deepseek-v4.1-flash`).
- To start from fresh data, run `npm run seed` (or stop everything and delete `undercover.db` and `checkpoints.db`).
- `npm run check` runs every check.

## Not built yet

As the spec says: sign-in, real payments and messages to customers, and skills for scoring the agent against `data/evals/`. Rejecting a held payout as a handler comes later.
