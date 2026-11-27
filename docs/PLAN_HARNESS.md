# Plan: the agent's harness

This plan builds the brief in `docs/HARNESS.md` on the pilot in `docs/STATUS.md`. It has six phases, each building on the one before. Every phase ends with tests and a commit, and the pre-commit hook runs the checks. `docs/PLAN.md` stays as it is.

## The approach in brief

The pilot's code did the organizing: a Python loop fed the agent one claim at a time, and the agent got the whole wording every time. Now the agent organizes the work, and our code becomes its **harness**: the tools it can call, the middleware around its model calls, the instructions it follows, and the rules the backend enforces whatever the model does.

- **Two agents, both built with `create_agent`.** A *queue agent* plans and runs the queue. A *claim agent* works one claim from a clean start. The queue agent's tool `work_claim(claim_id)` builds a new claim agent, runs it to the end and returns one line. This is the subagent pattern without another framework, as the brief asks: a subagent is just an agent called from inside a tool.
- **Why a fresh claim agent per claim.** Each claim agent starts with only its instructions and one claim id, so a claim's work never sees the 30 tool results of the claim before it. The queue agent only ever sees one line per claim, so its context grows by a line per claim instead of a whole claim's work, and each step costs about the same at claim 25 as at claim 1.
- **Rules live in code, not in the prompt.** The pilot kept the $1,000 rule in the backend; we do the same for the new rules:
  - *The cap* is enforced by `work_claim`, which refuses a new claim once the run has started its cap. The instructions mention the cap, but the model can't exceed it.
  - *Two failures and it goes to a handler* is enforced by the backend: `release_claim` counts attempts, and the second failure refers the claim.
  - *Never decided or paid twice* is already enforced by the backend (`start_claim` only from `waiting`, `record_decision` only from `in_progress`, one payment per claim). We add tests that try, and make `start_claim` a single conditional update so two workers can't both start a claim.
  - *The check for missed claims* is middleware: when the queue agent tries to finish while a waiting claim it could still work remains, the harness sends it back with the list.
- **The to-do list is the agent's, stored by the backend.** The queue agent writes its plan with a `write_todos` tool. LangChain's built-in `TodoListMiddleware` keeps the list in the agent's memory only and has no "left for a handler" status, so we write our own small tool that saves the list to the backend, where the dashboard can show it.
- **Look things up by section.** The claim agent no longer gets the whole wording. Two tools let it browse like a handler with a binder: `list_sections(document)` gives the contents of the wording or the manual, and `read_section(document, section)` gives one section. The runner records each section read as a `reading` step, and the claim page lists them.
- **Problems are handled in layers.** Each layer catches what the one before misses:
  1. *Provider errors and timeouts*: the model client has a timeout, and LangChain's `ModelRetryMiddleware` retries a failed model call with backoff.
  2. *A failing tool*: backend errors already go back to the model as the tool's result, so it can correct itself (as in the pilot).
  3. *A runaway claim*: `ModelCallLimitMiddleware` stops a claim agent after a set number of model calls.
  4. *A claim that fails anyway*: `work_claim` catches every error, releases the claim with the reason and tells the queue agent in one line. The run goes on. The backend sends the claim back to the queue the first time and refers it the second.
  5. *A queue agent that stops early*: the missed-claims middleware above.
- **The model** becomes `deepseek/deepseek-v4.1-flash` at low reasoning effort; `MODEL_NAME` still overrides it. Both agents use it.

### Claim states and attempts

The four states stay. A claim gains an `attempts` count.

| Event | Result |
|---|---|
| A run fails on a waiting claim for the first time | back to `waiting`, `attempts` 1, an error step says why |
| It fails a second time, in this run or a later one | `decided` with a `refer` decision, payout 0, a reason saying the agent failed twice and why, and the policy section "Left for a handler" |

We use a `refer` decision for "left for a handler" because a referral already means "a person needs to look at this" in the spec and the manual, and it keeps the four states the team knows. The reason makes clear it was the system, not a judgment on the claim.

### The API changes

Every operation keeps an `operation_id`, a one-line docstring and no optional inputs.

| Operation | Route | Change |
|---|---|---|
| `list_sections` | `GET /api/documents/{document}/sections` | new; `document` is `policy_wording` or `claims_manual`; returns each section's number and title |
| `read_section` | `GET /api/documents/{document}/sections/{section}` | new; one section as markdown; 404 for an unknown document or section |
| `get_instructions` | `GET /api/instructions` | now returns `{queue, claim}`, the two sets of instructions |
| `release_claim` | `POST /api/claims/{claim_id}/release` | now takes `{reason}`, records the error step, counts the attempt, and refers the claim on the second failure |
| `start_run` | `POST /api/runs` | new; body `{limit}`; creates a run and returns it |
| `get_current_run` | `GET /api/runs/current` | new; the latest run with its to-do list and summary; 404 before the first run |
| `update_todos` | `PUT /api/runs/{run_id}/todos` | new; body `{todos: [{task, status}]}`; replaces the list |
| `finish_run` | `POST /api/runs/{run_id}/finish` | new; body `{summary}` |

To-do statuses are `pending`, `in_progress`, `done` and `handler` (left for a handler). `get_policy_wording` stays for the dashboard and older callers, but the agent no longer has it as a tool. `get_claim` and `list_claims` return `attempts`.

The instructions move to `backend/instructions/queue.md` and `backend/instructions/claim.md`.

### The agent

`agent/main.py` keeps the shared parts (the backend client, the model, steps); the claim agent goes in `agent/claim.py` and the queue agent in `agent/queue.py`.

**Claim agent**, `run(claim_id, thread_id)`: as in the pilot, it starts the claim, runs and records every step, with these changes. Its tools are `get_claim`, `get_policy`, `get_claim_history`, `list_sections`, `read_section`, `record_decision` and `pay_claim`. Its middleware is `ModelRetryMiddleware` and `ModelCallLimitMiddleware`. It no longer releases the claim itself: it raises, and its caller releases. It returns its one-line report, and raises if the claim is still `in_progress` at the end.

**Queue agent**, `run_queue(limit, thread_id)`: the runner calls `start_run`, builds the queue agent and runs it, then calls `finish_run` with the agent's last reply as the summary (or with the error, if the queue agent itself fails). Its tools, built for this run:

- `list_waiting_claims()`: the waiting claims with id, type, amount and attempts so far, and how many more this run may start.
- `write_todos(todos)`: saves the to-do list.
- `work_claim(claim_id)`: refuses if the cap is reached; otherwise runs a fresh claim agent and returns its line, such as `CLM-1001: approve, $420.00, paid`, or `CLM-1007: failed (timeout); back in the queue for one more try`, or `... failed twice; left for a handler`. A retry doesn't count against the cap again.

Its middleware is `ModelRetryMiddleware` and the missed-claims check, an `after_model` hook: if the model replies without a tool call while waiting claims remain that the run may still work, it adds a message listing them and jumps back to the model, at most twice so it can't loop.

**Command line**: `uv run -m agent` works every waiting claim, `uv run -m agent --limit 5` caps the run, and `uv run -m agent CLM-1001` works one claim with the claim agent (releasing it on failure). The dashboard's "Run the agent" button still works one claim.

**Tests** never call a model. The runners take the model as an argument, as now: tests pass a scripted stub for the queue agent and a function that returns a scripted stub per claim (or one that fails), against the real backend through `TestClient`.

### The instructions

Two documents, written from the policy wording and the claims manual, never from `data/evals/`:

- *Queue*: list the waiting claims, write a to-do list with one item per claim it will work within the cap, plus checking for missed claims and writing the summary; keep it up to date; work claims one at a time with `work_claim`; retry a claim that failed once; mark a claim that failed twice as left for a handler; check for missed claims; finish with a short summary for the handlers (claims worked, decisions, payouts waiting for sign-off, claims left for a handler).
- *Claim*: the order of work from manual section 4, using `list_sections` and `read_section` to find the benefit, its exclusions, the general exclusions and the manual's rules; the manual's rules on required documents, repeat claims, meals without receipts, wild animals and the other interpretation notes, as things to look up rather than copied in; the payout order; the decision and how to record it; the sign-off rule.

### The dashboard

- **Queue page**: a "Current run" panel above the queue: when it started, its cap, the to-do list with a chip per status (Sea Green done, Marigold in progress, Coral left for a handler, muted to do) and the summary once finished. It polls with the queue every three seconds.
- **Claim page**: a "Sections read" panel listing the claim's `reading` steps, and the number of attempts when there were any.
- **Instructions page**: both sets of instructions, under "Running the queue" and "Working a claim".

### Before a live run

The schema gains a column and two tables, so stop the backend and delete `undercover.db` to reseed before using the new build. Every live run in this plan is reseeded first and capped at five claims, as the brief asks.

## Phase 1: the documents by section, and attempts

Add section parsing for the wording and the manual (split on `## ` headings), `list_sections` and `read_section`. Add `attempts` to claims, make `start_claim` a single conditional update, and change `release_claim` to take a reason, record the error step, count the attempt and refer on the second failure. Split the instructions into `queue.md` and `claim.md` (first drafts here; written in full in phase 3) and return both from `get_instructions`.

- [x] `uv run pytest -q backend` passes.
- [x] `curl localhost:8000/api/documents/claims_manual/sections` lists 14 sections, starting `{"section": "1", "title": "Purpose and scope"}`; the wording lists 12.
- [x] `curl localhost:8000/api/documents/claims_manual/sections/9` returns "Repeat claims" and nothing from section 10.
- [x] An unknown document, or section 99, returns 404; `data/evals` can't be reached as a document (tested).
- [x] Releasing a claim once returns it to `waiting` with `attempts` 1 and an error step with the reason.
- [x] Releasing it a second time leaves it `decided` with a `refer` decision, payout 0, the reason in the decision, and no payment.
- [x] Starting a claim that isn't waiting returns 409; deciding it twice returns 409; paying it twice returns 409 (tested).
- [x] `get_instructions` returns `queue` and `claim`.
- [x] The existing test that every operation has an `operationId`, a summary and no optional inputs still passes with the new routes.
- [x] `npm run check:python` passes.

## Phase 2: runs and the to-do list

Add the `runs` and `todos` tables and `start_run`, `get_current_run`, `update_todos` and `finish_run`.

- [x] `uv run pytest -q backend` passes.
- [x] `get_current_run` returns 404 before any run.
- [x] `POST /api/runs` with `{"limit": 5}` returns a run with an id, the limit, a start time, an empty to-do list and no summary.
- [x] `PUT` of three to-dos replaces the list, and `get_current_run` returns them in order with their statuses; a status outside the four returns 422.
- [x] `finish_run` records the summary and the finish time; a second run becomes the current one.
- [x] `npm run check:python` passes.

## Phase 3: the claim agent

Move the claim agent to `agent/claim.py` with the section tools, `reading` steps, `ModelRetryMiddleware`, `ModelCallLimitMiddleware`, a timeout on the model client, the new default model and the release-by-caller behavior. Write `claim.md` in full from the wording and the manual.

- [x] `uv run pytest -q agent` passes, with stub-model tests against the real backend:
  - [x] the pilot's tests still pass in their new form: approve and pay, over the limit held, decline, every step recorded in order, instructions from the backend;
  - [x] a `read_section` call records a `reading` step naming the document and the section, such as "Claims manual: 9. Repeat claims";
  - [x] a model that fails once and then succeeds still decides the claim (the retry middleware);
  - [x] a model that keeps calling tools is stopped by the call limit, and the run raises;
  - [x] finishing without a decision raises.
- [x] The default model is `deepseek/deepseek-v4.1-flash` at low effort, and `MODEL_NAME` overrides it (tested).
- [x] The claim agent has no `get_policy_wording` tool (tested).
- [x] `claim.md` is written from the wording and the manual; nothing in `agent/` or `backend/` refers to `data/evals` (tested, as now).
- [x] With the backend running on a reseeded database and a key in `.env`, `uv run -m agent CLM-1001` decides the claim, and its steps show `list_sections` and `read_section` calls and `reading` steps, not a call for the whole wording.
- [x] `npm run check:python` passes.

## Phase 4: the queue agent

Build `agent/queue.py`: `run_queue` with `list_waiting_claims`, `write_todos` and `work_claim`, the cap, failure handling, the missed-claims middleware and the summary. Write `queue.md` in full. Update `agent/__main__.py` for `uv run -m agent`, `--limit` and a claim id.

- [x] `uv run pytest -q agent` passes, with stub-model tests for each behavior the brief names:
  - [x] **the to-do list is stored**: the queue agent's `write_todos` calls show up in `get_current_run`, in order, with their statuses;
  - [x] **the cap**: a run with a limit of 2 works two claims, `work_claim` refuses a third with a message about the cap, and the other 23 stay `waiting`;
  - [x] **a failed claim doesn't stop the run**: with a claim agent that fails on one claim, the next claim is still worked and decided;
  - [x] **a failed claim is tried again**: the failed claim goes back to `waiting` with `attempts` 1, and a second `work_claim` on it in the same run decides it;
  - [x] **two failures go to a handler**: a claim that fails twice ends `decided` as `refer`, `work_claim` reports it as left for a handler, and nothing is paid;
  - [x] **the missed-claims check**: a queue agent that tries to finish after one claim with a limit of 2 is sent back with the list of waiting claims, and after it works the second claim the run finishes; a queue agent that keeps trying to finish is let go after two reminders;
  - [x] the queue agent's last reply is saved as the run's summary, and an error in the queue agent itself finishes the run with the error and leaves no claim `in_progress`.
- [x] `uv run -m agent --help` shows the claim id and `--limit`.
- [x] `npm run check:python` passes.

## Phase 5: the dashboard

Add the "Current run" panel to the queue page, the "Sections read" panel and attempts to the claim page, and both sets of instructions to the instructions page. Update the types in `dashboard/src/api.ts`, with no `any`. Add Playwright tests that post a run and to-dos through the API.

- [x] vitest tests pass for: the run panel (no run yet; a run with to-dos in each of the four statuses; a finished run with its summary), the sections read panel, attempts on the claim page, and the two instructions sections.
- [x] `npm run e2e` passes, with new tests that post a run and to-dos through the API and see them on the queue page, update a to-do and see it change without a reload, post a `reading` step and see it under "Sections read", and see both sets of instructions.
- [x] In the browser (checked with a Playwright script and screenshots, as in the pilot), the run panel and its chips follow `docs/BRAND.md` in light and dark mode.
- [x] `npm run check:ts` passes.

## Phase 6: the live run and the documents

Update `docs/SPEC.md` (the manual is now used, looked up by section; it leaves "Not for now"), `docs/TECH_STACK.md` (the two agents, the default model, no other agent framework) and `docs/STATUS.md` (what's built and the new commands). Then the live run.

- [x] After reseeding, with `npm run dev` running, `uv run -m agent --limit 5` works five claims on its own, writes a to-do list, and finishes with a short summary for the handlers.
- [x] During that run, the queue page shows the to-do list filling in and being ticked off (screenshots taken during the run), and each worked claim's page shows its steps and the sections it read.
- [x] After the run, exactly five claims have left `waiting` (or a claim that failed twice is referred), and the other twenty are still `waiting`; any approval over $1,000 is `awaiting_signoff` with no payment.
- [x] `docs/SPEC.md`, `docs/TECH_STACK.md` and `docs/STATUS.md` describe the product as it now is, including `uv run -m agent`, `--limit` and a claim id.
- [x] `npm run check` passes in full.
