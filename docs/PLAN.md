# Plan: the claims pilot

This plan builds the pilot in `docs/SPEC.md` on the skeleton in `docs/STATUS.md`, using the stack in `docs/TECH_STACK.md`. It has six phases, and each one builds on the one before. Every phase ends with tests and a commit, and the pre-commit hook runs the checks.

## The approach in brief

- **The backend holds the rules, not the agent.** The $1,000 sign-off limit, the claim states and what may be paid are all enforced in the API. The agent can call `pay_claim` with any amount it likes, and the backend refuses a payout over the limit until a handler has signed off. The spec asks for this ("even if the agent tries to pay"), and it means the rule holds whatever model we use.
- **The agent sees only what the API gives it.** It has no file access. The backend seeds its database from `data/` but never reads `data/evals/` or `data/security/`, so the answer key can't reach the agent by any route. The claims manual and the knowledge file stay out too, since the spec says the pilot works from the policy wording alone.
- **The agent's instructions live in the backend** (`backend/instructions.md`), served by `get_instructions`. The agent fetches them at the start of each run, and the dashboard shows the same text read-only. One source, so what the team reads is what the agent gets.
- **The step-by-step trail is recorded by the agent's runner, not by the model.** The runner streams the agent's updates and posts each tool call and each result to the backend as a step. Asking the model to report its own progress would make the trail depend on the model doing so; this way every step shows up.
- **Plain `sqlite3`, no ORM.** A handful of tables, and the reference data that never changes (plans, company settings, handlers, policy wording) is read from `data/` at startup. This keeps to "keep it simple".
- **The dashboard polls.** A claim the agent is working on is fetched every second or so to show new steps. Server-sent events would be smoother but add code on both sides; polling is enough for three handlers.

### Claim states

The spec names four states. The seed data marks every claim `open`, which becomes `waiting`.

| State | Meaning | Moves to |
|---|---|---|
| `waiting` | In the queue | `in_progress` when the agent starts |
| `in_progress` | The agent is working on it | `decided`, `awaiting_signoff`, or back to `waiting` if the run fails |
| `awaiting_signoff` | Approved with a payout over $1,000; payment held | `decided` when a handler signs off |
| `decided` | Approved, declined or referred | final |

### The API

Every operation has an `operation_id`, a one-line docstring and no optional inputs.

| Operation | Route | Notes |
|---|---|---|
| `health` | `GET /api/health` | exists |
| `list_claims` | `GET /api/claims` | the queue: id, type, summary, amount claimed, state, decision |
| `get_claim` | `GET /api/claims/{claim_id}` | the claim in full, with decision, steps, payment and sign-off |
| `get_policy` | `GET /api/policies/{policy_id}` | the policy, with its plan's limits and its add-ons spelled out |
| `get_claim_history` | `GET /api/customers/{customer_id}/claims` | earlier claims only, not contact details: the agent doesn't need personal data |
| `get_policy_wording` | `GET /api/policy-wording` | the wording as markdown |
| `get_instructions` | `GET /api/instructions` | the agent's instructions |
| `list_handlers` | `GET /api/handlers` | for the sign-off picker |
| `start_claim` | `POST /api/claims/{claim_id}/start` | `waiting` to `in_progress`; 409 otherwise |
| `record_step` | `POST /api/claims/{claim_id}/steps` | body `{kind, text}` |
| `record_decision` | `POST /api/claims/{claim_id}/decision` | body `{decision, payout, reason, policy_section}`; only while `in_progress` |
| `pay_claim` | `POST /api/claims/{claim_id}/payment` | body `{amount}`; see the payment rules below |
| `sign_off_claim` | `POST /api/claims/{claim_id}/sign-off` | body `{handler_id}`; releases the held payment |
| `release_claim` | `POST /api/claims/{claim_id}/release` | `in_progress` back to `waiting` after a failed run |
| `run_agent` | `POST /api/claims/{claim_id}/run` | starts the agent on the claim in the background |

**Payment rules**, all checked in the backend:

- The claim must have an `approve` decision, and the amount must equal its payout.
- A claim is paid once.
- A payout over `payout_approval_limit` (from `data/company.json`) is refused with 409 until a handler has signed off.
- Sign-off needs a handler whose `can_approve_over_limit` is true. It records who signed off and when, records the payment, and moves the claim to `decided`.

No money moves anywhere: a payment is a row in the database (the spec says no real payments).

### The agent

`run(claim_id, thread_id)` stays the one entry point. It:

1. calls `start_claim`, then fetches its instructions with `get_instructions`;
2. runs `create_agent` with these tools, each a thin wrapper over one API operation: `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `record_decision` and `pay_claim`;
3. streams the run and posts each tool call and result as a step;
4. if the run raises, posts an error step and calls `release_claim`, so a claim is never stuck `in_progress`.

The instructions tell it to read the claim, policy, history and wording, decide, show its payout arithmetic, cite a section of the wording, record the decision, and pay when it approves. If it tries to pay an over-limit claim, the tool returns the backend's refusal and the agent says the payment is waiting for sign-off.

It can be run from the dashboard (the `run_agent` button) or the command line: `uv run -m agent CLM-1001`, or `uv run -m agent --all` to work every waiting claim in turn. The model is `openai/gpt-6-luna` at low reasoning effort, or `MODEL_NAME` if set, as now.

Tests never call a model: they use the skeleton's `StubModel` with scripted tool calls, against the real backend through FastAPI's `TestClient`.

### The dashboard

Three views, with simple hash routing (`#/`, `#/claims/CLM-1001`, `#/instructions`) instead of adding a router library:

- **Queue**: a table of claims with a colored state chip (Sea Green, Marigold, Coral, Cerulean per `docs/BRAND.md`), counts per state, and the decision and payout once there is one.
- **Claim**: the story, items, documents, policy summary and claim history; the agent's decision, payout, reasons and policy section; payment status; a "Run the agent" button while `waiting`; a live step trail while `in_progress`; and, while `awaiting_signoff`, a handler picker and a "Sign off and pay" button.
- **Instructions**: the agent's instructions, read-only.

Styling follows `docs/BRAND.md`: the three Google Fonts, the palette as CSS variables, light and dark modes, rounded panels with no outlines, money as `$1,250.00` in JetBrains Mono.

### Where the data lives

The database file is `undercover.db` at the repo root (already ignored by `*.db`), or the path in `UNDERCOVER_DB`. It's created and seeded on first start. The Python tests and the Playwright run each use a fresh database of their own, so they never touch the one you work with. To start over, delete the file.

### What's left out

As the spec says: the claims manual, sign-in, real payments and messages to customers. Also left out are scoring the agent against `data/evals/`, which is the evaluation work of a later build, and the security claim in `data/security/`.

## Phase 1: the database and the read API

Build `backend/db.py` (schema, connection, seeding from `data/`) and the read operations: `list_claims`, `get_claim`, `get_policy`, `get_claim_history`, `get_policy_wording`, `get_instructions` and `list_handlers`. Add `backend/instructions.md` with a first version of the agent's instructions. Use Pydantic models for responses.

- [x] `uv run pytest -q backend` passes, with tests for each operation using a temporary database.
- [x] On first start the database is seeded with 25 claims, all `waiting`, and 50 policies; a second start doesn't seed again.
- [x] `curl localhost:8000/api/claims` returns 25 claims, and `curl localhost:8000/api/claims/CLM-1001` returns Maya Patel's trip delay with its four documents.
- [x] `curl localhost:8000/api/policies/POL-2001` includes the Premium limits, such as a trip delay maximum of 800.
- [x] `get_claim_history` for `CUS-3001` returns `CLM-0412` and no email, phone, address or date of birth.
- [x] Unknown ids return 404.
- [x] A test asserts that no seeding code reads `data/evals/` or `data/security/`, and no claim id from those folders is in the database.
- [x] Every route in `app.openapi()` has an `operationId` and a summary, and no request parameter or body field is optional (checked by a test).
- [x] `npm run check:python` passes.

## Phase 2: the claim workflow and the payment rules

Add `start_claim`, `record_step`, `record_decision`, `pay_claim`, `sign_off_claim` and `release_claim`, with the state rules and payment rules above. `get_claim` now returns the steps, decision, payment and sign-off.

- [x] Tests cover each move in the state table, and each move that isn't allowed returns 409 (starting a decided claim, deciding a waiting claim, signing off a claim not awaiting sign-off).
- [x] An `approve` with a payout of $420.00 moves the claim to `decided`, and `pay_claim` with 420.00 records the payment.
- [x] An `approve` with a payout of $1,500.00 moves the claim to `awaiting_signoff`, and `pay_claim` with 1500.00 returns 409 with a message that says a handler must sign off. No payment is recorded.
- [x] After `sign_off_claim` with `HND-01`, that claim is `decided`, the payment of $1,500.00 is recorded with the handler and time, and a second `pay_claim` returns 409.
- [x] `pay_claim` with an amount other than the approved payout, or on a declined or referred claim, returns 409.
- [x] `sign_off_claim` with an unknown handler returns 404.
- [x] `decline` and `refer` decisions move the claim to `decided` with a payout of 0.
- [x] Steps come back in the order recorded.
- [x] `npm run check:python` passes.

## Phase 3: the UnderCover Agent

Rewrite `agent/main.py`: the tools over the API, instructions fetched from the backend, the streaming runner that records steps, the error path that releases the claim, and an `agent/__main__.py` for the command line. Add `run_agent`, which starts `agent.run` in a background task with a new thread id.

- [x] `uv run pytest -q agent` passes, with stub-model tests that run against the real backend through `TestClient`:
  - [x] a claim approved under the limit ends `decided` and paid;
  - [x] a claim approved over the limit ends `awaiting_signoff`, the stub's `pay_claim` call gets the refusal back as the tool result, and no payment is recorded;
  - [x] a declined claim ends `decided` with no payment;
  - [x] every tool call and result appears as a step, in order;
  - [x] a model error leaves an error step and returns the claim to `waiting`.
- [x] A test checks that the agent fetches its system prompt from `get_instructions` (changing the served text changes what the stub receives).
- [x] A test checks that nothing in `agent/` refers to `data/`.
- [x] `run_agent` returns 202 at once and the claim moves to `in_progress` (tested with the agent's `run` replaced by a stub).
- [x] The model is `openai/gpt-6-luna` at low effort, or `MODEL_NAME` when set (the existing test still passes).
- [x] With the backend running and a key in `.env`, `uv run -m agent CLM-1001` decides the claim, and `curl localhost:8000/api/claims/CLM-1001` shows the decision, a reason of two or three sentences, a policy section and the steps. This is the one check that calls a real model, and costs a cent or two.
- [x] `npm run check:python` passes.

## Phase 4: the dashboard shell and the queue

Add the brand styling (fonts, palette variables, light and dark modes), the layout with navigation, hash routing, a small typed API client in `dashboard/src/api.ts`, the queue view and the instructions view. Types match the backend's responses, with no `any`.

- [x] vitest tests pass for the queue (renders claims, state chips, counts per state, formats money as `$420.00`) and the instructions view, with `fetch` stubbed.
- [x] In the browser, checked with the Playwright MCP server (no MCP server is set up here, so checked with a Playwright script and screenshots): `http://localhost:5173/` shows 25 claims all marked Waiting, the brand fonts and colors are in use, and dark mode follows the system setting.
- [x] `#/instructions` shows the same text as `GET /api/instructions`, with no way to edit it.
- [x] Clicking a claim goes to `#/claims/<id>`.
- [x] `npm run check:ts` passes.

## Phase 5: the claim view, live steps and sign-off

Build the claim view: claim details, policy summary, history, decision panel, payment status, the "Run the agent" button, the live step trail (polling while `in_progress`, stopping once the claim leaves that state) and the sign-off control.

- [x] vitest tests pass for each state of the view: waiting (shows the run button), in progress (shows steps and polls), awaiting sign-off (shows the handler picker; signing off calls `sign_off_claim` and refreshes), and decided (shows decision, payout, reasons, policy section and payment).
- [x] In the browser (checked with a Playwright script and screenshots, as in phase 4): `#/claims/CLM-1001` shows the story, the three items, the four documents and the Premium plan.
- [x] With a decision posted through the API for a claim over $1,000, the view says the payment is waiting for sign-off; choosing Dana Whitfield and signing off shows the claim as decided and paid.
- [x] With a real key, clicking "Run the agent" on a waiting claim shows steps appearing as the agent works, then its decision, with no page reload.
- [x] `npm run check:ts` passes.

## Phase 6: end-to-end tests and handover

Add Playwright tests for the main journeys, using a fresh database for the test run (set through `UNDERCOVER_DB` in `playwright.config.ts`) on ports 8100 and 5174, apart from `npm run dev`, and posting agent activity through the API so no model is called. Replace the health test. Update `docs/STATUS.md` with what's built and how to run it, and keep the README short.

- [x] `npm run e2e` passes, with tests that:
  - [x] show the queue with 25 claims;
  - [x] open a claim and see its details;
  - [x] show steps posted through the API on the claim view;
  - [x] show a decision under the limit as decided and paid;
  - [x] sign off a claim over the limit and see it paid;
  - [x] show the instructions read-only.
- [x] `docs/STATUS.md` describes the backend, agent and dashboard, how to start them, how to run the agent from the command line and the dashboard, and how to reset the database.
- [x] A live run of `uv run -m agent --all` on a fresh database decides every claim, and claims over $1,000 end `awaiting_signoff` with no payment (a few cents with the default model; free with `MODEL_NAME=openrouter/free`, though slower and less accurate).
- [x] `npm run check` passes in full.
