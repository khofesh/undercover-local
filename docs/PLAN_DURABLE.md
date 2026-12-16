# Plan: durable state and approvals that wait

This plan builds the brief in `docs/DURABLE.md` on the product described in `docs/STATUS.md`, using the stack in `docs/TECH_STACK.md`. It has six phases, each building on the one before. Every phase ends with tests and a commit, and the pre-commit hook runs the checks. `docs/PLAN.md` and `docs/PLAN_HARNESS.md` stay as they are.

> SIDENOTE: For consistency with the course, please read `labs/week2day3.ipynb` and build the solution in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

The claim agent follows the lab's shape: a hand-written LangGraph graph with its own state, nodes and edges; `interrupt()` to wait for a sign-off; `SqliteSaver` with `durability="sync"`; and a payment step after the decision or after the sign-off. Where the brief differs from the lab, the brief wins: the payout rules live in the backend and the agent calls them as a tool, the approval limit is enforced by the backend rather than by the graph, the graph is behind an agent web service, the model call limit is 30, the queue agent stays on `create_agent`, and both databases use WAL.

## The approach in brief

- **UnderCover's payout rules live in the backend.** The rules in `labs/week2day1_payout.py` move into `backend/payout.py`. The backend takes the plans from `data/plans.json` and the approval limit from `data/company.json`, through the existing data loaders. A new API operation, `calculate_payout`, returns the calculation, the payout and whether the payout needs sign-off. The claim agent gets a `calculate_payout` tool that calls this operation. The backend still enforces the sign-off rule in `pay_claim`, whatever the agent or the tool says.
- **The claim agent becomes a hand-written LangGraph graph.** `agent/claim.py` replaces `create_agent` with a `StateGraph`. Its state holds the conversation, the claim id and the model call count. Its nodes are the model, the tools, a check after the conversation, the approval wait and the payment. The graph records every message, tool call, tool result and section read on the claim as a step, returns refusals from the backend to the model as tool results, retries a failed model call as the middleware did, and stops a runaway claim after 30 model calls. The claim agent loses its `pay_claim` tool; it keeps `calculate_payout` and `record_decision`, and its instructions change to match.
- **The graph waits only when the backend says to.** After the model finishes, the graph fetches the claim from the backend. A decline or referral ends the graph. An approval that the backend has marked `awaiting_signoff` goes to an `approval` node that calls `interrupt()`. An approval the backend has marked `decided` goes straight to the `pay` node. The graph never reads the approval limit or compares the payout with it. When the graph resumes after a sign-off, the `pay` node calls `pay_claim` on the backend, which checks the sign-off and records the payment.
- **Progress is saved after every step.** The graph is compiled with LangGraph's synchronous `SqliteSaver` checkpointer, configured with WAL and a 30-second lock wait. Its file is `checkpoints.db` at the repo root, or the path in `UNDERCOVER_CHECKPOINTS`, so it stays separate from the backend's `undercover.db`. Graph invocations use `durability="sync"`. A claim gets a fresh thread id each time `start_claim` starts it from waiting; the backend stores the current thread id on the claim. A stopped claim resumes on the same thread id, with the same attempt count and notes, so it never starts over. A claim that fails with an error is released to `waiting` as today and gets a new thread id when it next starts.
- **The agent has a small web service.** `agent/service.py` is a FastAPI service, started by `npm run dev` beside the backend and dashboard. Its address for the backend is `UNDERCOVER_AGENT`, defaulting to `http://127.0.0.1:8002`. The backend notifies it after a sign-off is committed; the service resumes that claim's thread in the background. If the service cannot be reached, the sign-off still stands and the claim stays `in_progress`; the next run of the agent picks it up. `uv run -m agent` still starts queue runs, and a run first carries on with any claim left `in_progress`, then finishes any previous run that was stopped. The service is a fourth part of the agent beside the other three, its own entry point in the cloud, and the graph's nodes take the place of the middleware.
- **Sign-off records an approval; payment is a separate step.** `sign_off_claim` checks the handler, records who signed off and when, and moves the claim to `in_progress`. It no longer records a payment. Only after that transaction commits does the backend notify the agent service, and it does not wait for the payment or fail the sign-off if the service is down. `pay_claim` records the payment, with the signing handler and sign-off time when there was one, and moves the claim to `decided`.
- **Nothing happens twice.** `record_decision` and `pay_claim` treat a repeat of the same decision or payment already stored for a claim as done and return the claim. A different decision on a decided claim, or a payment for a different amount, is still refused with 409. Checking and writing happen in one short transaction, started with `BEGIN IMMEDIATE`, or in one conditional update. The backend and the checkpointer both use WAL and wait up to 30 seconds for a lock, and no transaction is held open during a model call or an HTTP request.
- **Reseeding is a single backend operation.** `npm run seed` empties every table in the backend database and loads the queue, policies and customers from `data/` again, without deleting the database file, so it works while `npm run dev` is running. The checkpointer file is not touched; fresh thread ids keep new claims away from old checkpoints.
- **Tracing puts a claim's work in one Langfuse session.** The session id is the claim's thread id, which carries the claim id and its unique suffix. The graph's work before the pause and its resumed work after the sign-off use the same thread and session, and carry `claim_id`, `thread_id` and `run_id` as metadata. Tracing remains off in tests and when the Langfuse keys are absent.
- **The dashboard changes only where the workflow changed.** "Sign off and pay" becomes "Sign off". After sign-off, the claim shows as in progress while the agent pays, and a signed-off claim shows who signed off and when. A paid claim shows the payment time and the signer. Polling already refreshes an in-progress claim every second, so it keeps working.

### Claim states and flow

The four states stay. A claim also stores its current `thread_id` so a stopped or signed-off claim can be found again.

| Event | Result |
|---|---|
| `start_claim` on a `waiting` claim | `in_progress`, a fresh `thread_id` is generated and stored, attempts unchanged |
| `record_decision` approve over the limit | `awaiting_signoff`; the graph reaches `interrupt()` and stops, keeping its state |
| `record_decision` approve within the limit | `decided`; the graph runs its `pay` node |
| `record_decision` decline or refer | `decided`; the graph ends without payment |
| `sign_off_claim` on `awaiting_signoff` | sign-off row saved with handler and time, status `in_progress`, no payment; the service is notified after commit |
| `pay_claim` after sign-off | payment row saved with the sign-off handler and time, status `decided` |
| agent stopped partway through a claim | status stays `in_progress`; the next run resumes the same thread, attempts unchanged |
| agent fails with an error | claim returns to `waiting`, attempts increase, error step added; the next start uses a new thread |
| agent fails twice | `decided` with a `refer` decision, payout 0, as today |

The claim graph runs:

`START -> agent -> tools -> agent -> ... -> check -> (pay or approval -> pay or END)`

- The `agent` node calls the model with the tools, retries a failed model call, counts model calls against the limit of 30, and records the reply's steps.
- The `tools` node runs the tools and records each tool result and each `reading` step. Tool errors and backend refusals come back to the model as `ToolMessage` text, as they do today.
- The `check` node fetches the claim from the backend. If there is no decision and the claim is still `in_progress`, it raises, so the claim is released rather than left in progress. If the decision is approve and the claim is `awaiting_signoff`, it routes to `approval`; if the claim is `decided` with no payment, it routes to `pay`; if a payment already exists, it ends. Decline and refer end.
- The `approval` node calls `interrupt()` with the claim id, payout and reason. Its checkpoint is saved with the interrupt. On resume, the node re-runs, `interrupt()` returns the resume value, and the graph goes to `pay`.
- The `pay` node calls `pay_claim` with the approved payout. It reads the amount from the claim's decision in the backend. A repeated call after a crash is answered as already done.

### The payout rules

`backend/payout.py` holds the logic from `labs/week2day1_payout.py`: the benefit types, the line kinds, the per-item and add-on limits, the hotel and meal limits, the cash cap, what others paid, the deductible, the benefit maximum and trip-cost cap, and the floor at zero. The approval limit used for `needs_sign_off` comes from `data/company.json` through `db.company()`, not a module constant. The agent's `calculate_payout` tool sends the policy id, benefit, lines and amount paid by others to the backend and returns the backend's result. Its line arguments can have the same friendly defaults as the lab; the API request body has every field required.

### The API changes

Every operation keeps an `operation_id`, a one-line docstring and no optional inputs.

| Operation | Route | Change |
|---|---|---|
| `calculate_payout` | `POST /api/payout` | new; body `{policy_id, benefit, lines: [{description, amount, quantity, kind, nights, hours}], paid_by_others}`; returns `{calculation, payout, needs_sign_off}`; unknown policy is 404 |
| `start_claim` | `POST /api/claims/{claim_id}/start` | generates and stores a fresh `thread_id` on the claim; still one conditional update from `waiting` |
| `get_claim` | `GET /api/claims/{claim_id}` | includes the claim's `thread_id` and payment with sign-off details when present |
| `record_decision` | `POST /api/claims/{claim_id}/decision` | an identical repeat returns the claim as done; a different decision on a decided claim returns 409; checks and writes in one transaction |
| `pay_claim` | `POST /api/claims/{claim_id}/payment` | an identical repeat returns the claim as done; another amount returns 409; records the sign-off handler and time from `signoffs`; still refuses an over-limit payment without a sign-off with 409 |
| `sign_off_claim` | `POST /api/claims/{claim_id}/sign-off` | checks the handler, records the sign-off, moves the claim to `in_progress` and does not pay; commits, then notifies the agent service; returns the claim |
| `get_claim_history`, `list_claims`, runs, documents, instructions, handlers | existing routes | unchanged unless a field above is added |

The agent service has its own small API: `POST /claims/{claim_id}/resume` (operation id `resume_claim`) accepts a claim id, starts a background resume and returns 202, and `GET /health` reports that it is running.

### The databases and settings

- `backend/db.py` opens connections with `timeout=30`, `PRAGMA journal_mode=WAL` and `PRAGMA busy_timeout=30000`. Operations that check before writing use one `BEGIN IMMEDIATE` transaction or one conditional update.
- `agent/checkpoints.py` opens the checkpointer database at `UNDERCOVER_CHECKPOINTS` or `checkpoints.db`, with `check_same_thread=False`, `timeout=30`, `PRAGMA journal_mode=WAL` and `PRAGMA busy_timeout=30000`, and builds `SqliteSaver`. Both database files are already ignored by `*.db` and stay out of git.
- `npm run seed` runs a small module, `backend/seed.py`, which empties every table in the backend database and seeds from `data/` in one transaction. It is safe while the backend is running.
- `npm run dev` starts the backend, the agent service and the dashboard; `npm run dev` and `npm run seed` pass `.env` to their Python processes with `uv run --env-file .env`. The test commands never pass `.env`: import-time `load_dotenv` is removed from `agent/main.py`, the command-line entry point loads `.env` only when run as the command, and the test fixtures isolate the databases and disable tracing. Scripts stay Windows-compatible by using `uv run` commands and `.mjs` files.
- `npm run check` must stay green with `.env` moved out of the way.

### The agent service and queue recovery

- The backend calls `POST {UNDERCOVER_AGENT}/claims/{claim_id}/resume` in a background task after the sign-off transaction commits. It uses a short timeout and catches connection errors; the sign-off response is already saved and returned.
- `agent/service.py` resumes one claim at a time per claim, using the synchronous graph and the shared checkpointer. `resume_claim` fetches the claim from the backend. For a claim paused at the interrupt with a sign-off, it invokes the graph with `Command(resume=...)` on the claim's stored thread id. For a claim stopped mid-work, it invokes the graph on the same thread without starting a new attempt. It flushes tracing when done.
- On startup, the service tries to pick up claims left `in_progress` by a previous run. If the backend is not ready yet it retries briefly.
- `uv run -m agent` still runs the queue or one claim. Before a queue run starts, the runner lists claims and resumes any claim left `in_progress` using its stored thread id, without increasing attempts and without counting it against the new run's cap. It also finishes any previous run with no finish time, with a summary saying the run was stopped and picked up by the next run. Then it starts the new run.

### The dashboard

- The sign-off button says "Sign off". While the claim is `awaiting_signoff`, the handler picker and button show as today.
- After sign-off the claim is `in_progress` and the page keeps polling. The decision panel says who signed off and when, and that the agent is paying the claim.
- Once the payment is recorded, the claim is `decided` and the payment line shows the amount, paid time, and the handler and time the payout was signed off.
- Existing views and the queue work as before; the queue sees `in_progress` while the agent pays.

## Phase 1: the payout rules in the backend and the claim agent's tool

Add `backend/payout.py` with the rules and validation from `labs/week2day1_payout.py`, reading plans and the approval limit from the backend's data loaders. Add the `calculate_payout` API operation and models. Add the `calculate_payout` tool to the claim agent and update `backend/instructions/claim.md` to tell the agent to use the tool on an approved claim and record the payout it returns.

- [x] `uv run pytest -q backend agent` passes with tests for the payout rules: item and quantity limits, electronics add-on limit, hotel nights and rooms, meals without receipts, cash cap, amount paid by others, deductible, benefit maximum including the trip-cost cap, floor at zero, and rounding to cents.
- [x] A test changes the approval limit returned by `db.company()` and sees `needs_sign_off` change with it.
- [x] `curl -s -X POST localhost:8000/api/payout -H 'Content-Type: application/json' -d '{"policy_id":"POL-2001","benefit":"trip_delay","lines":[{"description":"Hotel","amount":245,"quantity":1,"kind":"expense","nights":0,"hours":0},{"description":"Meals","amount":95,"quantity":1,"kind":"expense","nights":0,"hours":0},{"description":"Taxi","amount":80,"quantity":1,"kind":"expense","nights":0,"hours":0}],"paid_by_others":0}'` returns a payout of 420.0 with `needs_sign_off` false.
- [x] An unknown policy id returns 404, and invalid benefit or line kinds return 422.
- [x] The OpenAPI test passes: every operation has an `operationId`, a description, and no optional request fields.
- [x] A stub-model test calls the claim agent's `calculate_payout` tool and records its calculation in the claim's steps; a test asserts the tool is in `TOOLS`.
- [x] Claim instructions mention using `calculate_payout` for an approval, and tests still pass with instructions served from the backend.
- [x] `npm run check:python` passes.

## Phase 2: Langfuse sessions for each claim

Extend `agent/tracing.py` so claim work carries a Langfuse session id equal to the claim's thread id, along with the existing trace name and metadata. Make sure a claim's observation is its own trace in that session rather than mixing claims from a queue run into one session, and that a resumed claim uses the same session id. Keep tracing off when keys are absent or `LANGFUSE_TRACING_ENABLED=false`, and flush at the end of command-line and service work.

- [ ] Unit tests with tracing disabled assert no client is created and no network is needed.
- [ ] A test with a stand-in for Langfuse asserts `session_id` is the thread id for claim work, metadata includes `claim_id`, `thread_id` and `run_id`, and two observations with the same thread id use the same session id.
- [ ] A test asserts a queue's own trace and its claims' sessions are separate, and that claim work from a queue run does not put all claims in one session.
- [ ] `npm run check:python` passes, including with `.env` not loaded by the test fixture.
- [ ] Live verification through Langfuse's API is part of Phase 6, after the graph and service exist.

## Phase 3: WAL, seeding and settings

Configure backend SQLite connections with WAL, a 30-second busy timeout and short transactions. Add `backend/seed.py` and the `npm run seed` script to empty every backend table and seed from `data/` in one transaction. Update the `package.json` development scripts for the agent service and `.env` passing, and remove import-time `.env` loading from the test path. Isolate test databases and checkpoints in `conftest.py`.

- [ ] A test calls seed twice on a temporary database and finds 25 waiting claims and 50 policies each time, with steps, decisions, payments, sign-offs, runs and todos cleared.
- [ ] A test holds one connection open while seeding from another and sees no `database is locked`; WAL and a busy timeout of 30000 are set on backend connections.
- [ ] A test asserts no seeding code reads `data/evals/` or `data/security/` and no held-out claim enters the queue.
- [ ] A concurrent write test (two connections writing short transactions) completes without `database is locked`.
- [ ] With `npm run dev` running, `npm run seed` completes and `curl localhost:8000/api/claims` returns 25 `waiting` claims with no steps, decisions or payments; running it again gives the same result.
- [ ] `npm run dev` and `npm run seed` pass `.env` to their Python processes; imports used by tests do not load `.env`; `uv run pytest -q` passes with `.env` moved aside and no Langfuse or OpenRouter keys.
- [ ] The new package scripts work on Windows (no shell-specific environment syntax) and `npm run check:python` passes.

## Phase 4: the claim graph, saved progress and idempotent records

Rewrite the claim agent in `agent/claim.py` as a hand-written `StateGraph` with the nodes and flow above, using `agent/checkpoints.py` and `SqliteSaver` with `durability="sync"`. Store the claim's current `thread_id` on `start_claim`, remove the `pay_claim` tool, keep `calculate_payout` and `record_decision`, and update the claim instructions for automatic payment and the sign-off wait. Make `record_decision` and `pay_claim` idempotent for an identical repeat and transactional. Have errored claims release as today; stopped claims keep `in_progress` and resume on the same thread.

- [ ] `uv run pytest -q backend agent` passes with stub-model tests for:
  - [ ] an approval within the limit is decided and paid automatically once, without the model calling `pay_claim`;
  - [ ] an approval the backend marks `awaiting_signoff` stops at the approval interrupt with no payment, and a test checks the saved graph state has the interrupt pending;
  - [ ] a decline and a referral are decided with no payment;
  - [ ] every tool call, tool result, reading step and message is recorded in order, including a `calculate_payout` call;
  - [ ] a tool error or refused decision comes back to the model as a tool result;
  - [ ] a failed model call is retried; a runaway claim stops after 30 model calls and is released to `waiting` with attempts 1;
  - [ ] finishing without recording a decision raises and releases on the error path.
- [ ] A crash-and-resume test stops a claim partway (an uncaught interruption after at least one checkpoint), then builds a new graph and checkpointer on the same file. Resuming the same thread continues from the last step, not from the start, with the same attempt count, one decision and one payment.
- [ ] A claim that fails with an error returns to `waiting` with attempts increased; its next start gets a new `thread_id` and starts a fresh graph; old checkpoints are not reused.
- [ ] Backend tests assert an identical repeated `record_decision` or `pay_claim` returns the claim as done with no duplicate row, a different decision returns 409, a payment for another amount returns 409, and the payment still refuses an over-limit payout until a sign-off exists.
- [ ] A test asserts every fresh `start_claim` gets a new thread id and a reseed does not reuse an old thread id; `UNDERCOVER_CHECKPOINTS` is honored and test checkpoints stay in `tmp_path`.
- [ ] The claim agent has no `pay_claim` tool, its instructions tell it the system pays approvals and waits for sign-off, and it still reads no files from `data/`.
- [ ] `npm run check:python` passes.

## Phase 5: sign-off resumes and pays, the agent service, and the dashboard

Change `sign_off_claim` to record the handler and time, set `in_progress`, and notify the agent service after commit without waiting for payment. Add `agent/service.py` with its resume endpoint, startup recovery and per-claim serialization. Make queue runs recover claims left `in_progress` and finish a stopped earlier run. Update the dashboard and its types for the new sign-off flow and handler/time display.

- [ ] A backend test signs off a held claim and sees `in_progress`, a saved sign-off row with handler and time, and no payment; the payment is still refused to a handler without authority and to an unknown handler.
- [ ] A stub for the agent service receives the resume call only after the claim is committed as `in_progress`; an unreachable service still leaves the sign-off saved with 200 and `in_progress`.
- [ ] Calling `pay_claim` after sign-off records the payment once, moves the claim to `decided`, and the payment response carries the handler and sign-off time; a second payment call is treated as done; a different amount is 409.
- [ ] A stub-model service test resumes a paused claim on the same thread, pays it once, ends `decided` with the handler and time, and leaves one decision and one payment.
- [ ] A stopped mid-claim claim is picked up by the service/next run with the same thread and attempt count; a signed-off claim is picked up when the service was away; a failed claim still returns to `waiting` with attempts increased and starts fresh next time.
- [ ] A queue run with unfinished earlier run and an `in_progress` claim first resumes that claim and marks the earlier run finished with a summary; the new run's cap counts only newly started waiting claims.
- [ ] `POST /claims/{claim_id}/resume` returns 202 and works through `TestClient`; repeated resumes for the same claim do not create a second decision or payment.
- [ ] Dashboard vitest tests pass for: the "Sign off" button; signing off shows the claim in progress and keeps polling; the decision panel shows the signer and time; a paid claim shows amount, paid time, handler and sign-off time; existing queue and claim tests still pass.
- [ ] `npm run check:python` and `npm run check:ts` pass.

## Phase 6: end-to-end tests, live checks and handover

Add a stand-in agent service for the end-to-end tests on port 8003 and point the test backend's `UNDERCOVER_AGENT` at it. Update Playwright configuration to use its own backend database and checkpoints file and never call the development agent service. Update the e2e tests for the new workflow. Update `docs/SPEC.md`'s section on working the queue without changing its Rules, plus `docs/TECH_STACK.md`, `docs/PROCESS.md`, `docs/STATUS.md` and the README where needed.

- [ ] `npm run e2e` passes. Its sign-off test selects a handler on the dashboard, clicks "Sign off", sees the claim show in progress, and checks that the stand-in on port 8003 received the resume call for that claim; it never contacts the service on port 8002. The under-limit, decision, queue, run, steps, reading and instructions tests still pass with the updated wording.
- [ ] `npm run check` passes with `.env` moved out of the way, with no Langfuse or OpenRouter keys needed; every Python and TypeScript test uses stubs and no model.
- [ ] After `npm run seed` and `npm run dev`, a live run capped at five claims on the default model works five claims. A claim over the limit waits for sign-off; signing it off on the dashboard (checked with the Playwright MCP server, or a Playwright script and screenshots if the MCP server is not set up) shows it as paid within five seconds, with the handler and the time.
- [ ] Killing a live run after a claim's first steps and starting the next run carries that claim on with the same thread, attempts unchanged and one decision.
- [ ] During a live run, no request or agent step fails with `database is locked`, and the dashboard keeps refreshing while the agent works.
- [ ] Through Langfuse's API, the held claim's session id is its thread id and contains traces from before the pause and after the sign-off.
- [ ] `docs/SPEC.md`, `docs/TECH_STACK.md`, `docs/PROCESS.md` and `docs/STATUS.md` describe the product as it now is, including `npm run seed`, the agent service on port 8002, `UNDERCOVER_CHECKPOINTS`, the sign-off and payment flow, and the WAL databases.
- [ ] All phases are ticked off in this plan and committed without `--no-verify`.
