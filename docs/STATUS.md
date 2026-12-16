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
  - Evaluations: seeding loads the handlers' decisions into `eval_decisions` and the held-out claims into `held_out_claims`, apart from the queue. `create_run` makes a waiting copy of each selected claim (`EVAL-<run suffix>-<original id>`) with `original_claim_id` and `evaluation_id`; copies never show in `list_claims`, `run_agent` and `sign_off_claim` refuse them with 409, and running queues, held-out sets and tiny five-claim sets work through the same dispatcher and claim agent. `start_evaluation`, `list_evaluations` and `get_evaluation` proxy starts, list measures newest first and show each claim's handler decision/payout beside the agent's. `backend/scoring.py` computes `decision_accuracy`, `accuracy`, `cost_of_mistakes`, `straight_through`, `model_cost_per_claim`, `time_per_claim` and `run_time`, counting an undecided claim as a referral. A held approval on a copy counts as finished and its checkpoint thread is deleted.
  - Runs: `create_run`, `set_run_claims`, `finish_run`, `stop_running_runs`, `start_dispatch` and `get_current_dispatch`. A run records its kind (`dispatch` or `evaluation`), concurrency N, set (evaluations), tiny, model, reasoning effort, status and chosen claims in order. `start_dispatch` asks the agent service for N and writes nothing itself; 409 propagates a busy service and 503 says the agent service is not running. `get_current_dispatch` returns the latest dispatch's claims, status, model cost, work time, elapsed time and its finished summary built from records. The old queue-run and to-do operations and the `todos` table are gone.
  - The instructions are `backend/instructions/claim.md` only; `get_instructions` returns `{claim}`. They tell the agent to work out an approval with `calculate_payout`, record the decision, and leave payment to the system.
- Usage: `model_calls` holds each model reply's tokens and OpenRouter cost, and `claim_work` holds each claim graph invocation's working seconds, each with a nullable `run_id`. The default model is `openai/gpt-6-luna` with low reasoning effort; `MODEL_NAME` overrides it with no reasoning effort.
- `agent/`:
  - `agent/dispatcher.py` is a no-model LangGraph `StateGraph`: its `list_claims` node chooses waiting and in-progress queue claims oldest `submitted_on` first and saves them on the run, `fan_out` sends one `Send` per claim, and the worker calls only `claim.work_claim(claim_id, run_id)` with `max_concurrency` N. The worker retries rate limits and timeouts through `RetryPolicy`, leaves a claim `in_progress` for the next dispatch when retries run out, and retries any other failure once in the same dispatch; a second failure refers it. The dispatcher keeps no checkpoints of its own.
  - `agent/claim.py` keeps the claim graph's `agent`, `tools`, `check`, `approval` and `pay` nodes, its tools (`get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `calculate_payout`, `record_decision`) and 30-call limit. Its model node records every reply's tokens and OpenRouter cost with `record_model_call`. The harness `claim.work_claim` starts a waiting claim or carries on an `in_progress` claim on its saved thread, opens its own `SqliteSaver` connection with WAL and a 30-second busy timeout and closes it in a `finally`, and records each graph invocation's working seconds with `record_work_time`. A rate limit or timeout passes through without settling the claim; any other error releases it through `claim.fail`. A claim resumed by a new run updates its checkpointed `run_id` before continuing.
  - `agent/service.py` is the agent's FastAPI web service, started by `npm run dev` on port 8002. It has `GET /health`, `POST /dispatches` (body `{n}`, 202 with `run_id`, 409 while another dispatch or evaluation runs), `POST /claims/{claim_id}/resume` (202) and later evaluation start. On startup it marks running runs stopped and resumes only claims with a saved sign-off, tracking claims it is resuming so a dispatch skips them. When dispatch work ends it calls `finish_run` and clears the active run.
  - Model: `openai/gpt-6-luna` at low reasoning effort by default, or the model in `MODEL_NAME` with no reasoning effort set; `main.model_settings()` returns both values and the service records them on a run.
  - Tracing: `agent/tracing.py` sends work to Langfuse when `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and `LANGFUSE_BASE_URL` are set in `.env`; `LANGFUSE_TRACING_ENABLED=false` turns it off and tests disable it.
    - Every claim's work is its own `claim-agent` trace in a session whose id is the claim's thread id. Worked in a run, the trace's metadata carries `claim_id`, `thread_id`, `run_id` and `langfuse_tags: [run_id]`, and the trace is tagged with the run id; worked alone it has no `run_id` or tag.
    - Model calls and tool calls are recorded as observations, with middleware hook spans filtered out. `tracing.flush()` runs at the end of command-line and service work.
  - `uv run -m agent CLM-1001` works one claim with no run id. The CLI loads `.env` only when run as the command; queue runs from the command line are gone.
- `dashboard/`: React and Vite in the brand styling, light and dark.
  - Queue (`#/`): every claim with its state, decision and payout, counts per state, an N selector (1 to 25, default 3) and "Start dispatch" button with refusal and service-down messages, and the Dispatch panel showing the latest dispatch's claims, status, model cost, work time, elapsed time and finished summary. Refreshes every three seconds.
  - Claim (`#/claims/<id>`): the claim, policy, earlier claims, decision, payment, sections read, attempts and steps. "Run the agent" starts a waiting claim. A claim waiting for sign-off has a handler picker and "Sign off". After sign-off the claim shows as in progress with who signed off and when, and that the agent is paying, while the page keeps polling every second. A paid claim shows the amount, paid time, signer and sign-off time.
  - Instructions (`#/instructions`): the claim agent's instructions, read only.
- `e2e/`: Playwright tests with a stand-in agent service (`e2e/agent-stub.mjs`) on port 8003, their own database and checkpoints file in `e2e/test-results/`, and `UNDERCOVER_AGENT` pointed at the stand-in. They cover the queue, a claim, live steps, the under-limit payout, the sign-off showing in progress and reaching the stand-in, starting a dispatch with N from the dashboard, a reading step, and the claim instructions.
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
  - `uv run -m agent CLM-1001` works one claim with no run id.
- Environment settings: `UNDERCOVER_DB` (default `undercover.db`), `UNDERCOVER_CHECKPOINTS` (default `checkpoints.db`), `UNDERCOVER_AGENT` (default `http://127.0.0.1:8002`), `MODEL_NAME` (default `openai/gpt-6-luna`).
- To start from fresh data, run `npm run seed` (or stop everything and delete `undercover.db` and `checkpoints.db`).
- `npm run check` runs every check.

## Not built yet

As the spec says: sign-in, real payments and messages to customers, and skills for scoring the agent against `data/evals/`. Rejecting a held payout as a handler comes later.
