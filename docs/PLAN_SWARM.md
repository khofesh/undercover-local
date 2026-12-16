# Plan: a swarm of claim agents and a scoreboard

This plan builds the brief in `docs/SWARM.md` on the durable-state build in `docs/PLAN_DURABLE.md`. The durable build is on the `week2day3` branch; the `main` checkout at planning time still points at the harness build, so bring the durable build into the working branch (or implement on `week2day3`) before phase 1. It has six phases, and each one builds on the one before. Every phase ends with tests and a commit, and the pre-commit hook runs the checks. `docs/PLAN.md`, `docs/PLAN_HARNESS.md` and `docs/PLAN_DURABLE.md` stay as they are.

> SIDENOTE: For consistency with the course, please read `labs/week2day4.ipynb` and build the dispatcher in the same style as the lab. Where the lab and this brief differ, follow the brief. Include this sidenote in your plan too.

## The approach in brief

- **GPT-6 Luna becomes the default.** `agent/main.py` uses `openai/gpt-6-luna` with low reasoning effort. `MODEL_NAME` still overrides it; an overridden model runs with no reasoning effort set. A small `model_settings()` helper returns the model name and reasoning effort (`low`, or `none` when `MODEL_NAME` is set) so a dispatch or evaluation can record both. The claim agent's graph, tools and instructions stay as they are apart from recording usage and time.
- **Usage is recorded against its run, or against no run.** Two new backend tables hold the records:
  - `model_calls`: one row per model reply, with `claim_id`, nullable `run_id`, model name, prompt/completion/total tokens and `cost` from OpenRouter's `usage` (the lab reads `message.response_metadata["token_usage"]`). The claim graph's model node posts it through `record_model_call`.
  - `claim_work`: one row per stretch of working time on a claim, with `claim_id`, nullable `run_id` and `seconds`. The harness records it around each claim graph invocation in a `finally`, including failed attempts. Waiting at a sign-off interrupt happens between invocations, so the wait is never counted. A single claim from the CLI or claim page records `run_id` as `null`; a dispatch or evaluation records its own id. A claim resumed by a new dispatch has its checkpointed `run_id` updated before it continues, so new calls and time belong to the new run and older calls stay with the stopped one.
  - Each run's totals are sums over rows with its `run_id`, so failed attempts in that run are included. The run panel shows the dispatch's model cost and time, and the scoreboard uses the same records for cost per claim, time per claim and whole-run time.
- **The dispatcher replaces the queue agent.** `agent/dispatcher.py` is the fifth part of the agent, beside `main.py`, `claim.py`, `service.py` and `tracing.py`. It is a LangGraph `StateGraph` with no model, in the lab's style:
  - A `list_claims` node chooses the claims and a conditional `fan_out` returns one `Send("work_claim", ...)` per claim. The worker node runs with `max_concurrency` set to N in the invoke config.
  - For a dispatch, the list node takes every queue claim that is `waiting` or `in_progress`, oldest `submitted_on` first, and skips any claim the service is currently resuming after a sign-off. It records the chosen claims on the run through the backend so the run panel can show them. For an evaluation, the list node takes that evaluation's copies that are waiting or in progress. Evaluation copies are never selected by a dispatch.
  - The worker calls one function, `claim.work_claim(claim_id, run_id)`, and nothing else in the claim agent. The function carries on a claim that is `in_progress` on its saved thread, or starts a `waiting` claim, so later we can point it at an agent in the cloud. Each claim keeps its own thread, never one shared thread or a subgraph, because a claim can wait days for a sign-off. The dispatcher is compiled without a checkpointer and saves no progress of its own; each claim saves its own, and the next dispatch finishes what a stopped one left.
- **Problems are put right, in layers.**
  - The worker has a `RetryPolicy` whose `retry_on` is LangChain's `ModelRateLimitError` and `ModelTimeoutError`. The harness function lets those two through without releasing the claim, so each retry resumes the claim on its saved thread from its last checkpoint as the same attempt. The backend's idempotent decision and payment operations make a repeated step safe.
  - When the retries run out, the worker's `error_handler` leaves the claim `in_progress` for the next dispatch, so the dispatch still finishes and the next dispatch carries the claim on as the same attempt.
  - Any other error fails the claim as today: the harness releases it through `claim.fail`, which returns it to `waiting` on its first failure. The worker then tries a released claim once more in the same dispatch; a second failure refers it, as today. One bad claim never stops the dispatch, and no claim is decided or paid twice.
  - A claim that approves over $1,000 stops at its approval interrupt and is `awaiting_signoff`; the worker is done and does not wait for a handler.
- **Each claim run has its own checkpointer connection.** `SqliteSaver` locks around every read and write, so a shared saver would make 25 claim agents take turns. The harness opens a fresh saver on its own connection to `UNDERCOVER_CHECKPOINTS` or `checkpoints.db` for each claim run and closes it in a `finally`. `agent/checkpoints.py` keeps WAL and the 30-second busy timeout on every connection, and `agent/service.py` stops using one shared saver. The backend keeps WAL and its 30-second busy timeout too. Writes are short transactions and never held open during a model call or HTTP request. This is what keeps a busy swarm from failing with `database is locked`.
- **The service starts dispatches and evaluations.** `backend/agent_service.py` is the backend's client for the agent service at `UNDERCOVER_AGENT` (default `http://127.0.0.1:8002`). The backend's `start_dispatch` and `start_evaluation` operations pass only N (and the set and tiny flag for an evaluation) to the service and write nothing beforehand. The service checks under a lock that no dispatch or evaluation is already running and returns 409 if one is; otherwise it creates the run through the backend, starts the work in the background and answers 202 at once. If the service is unreachable, the backend returns 503 with a message that the agent service is not running. The service marks any run still `running` as `stopped` when it starts, leaves mid-work claims for the next dispatch, resumes only claims with a saved sign-off, and tracks which claims it is resuming so a dispatch skips them. The dashboard reaches the service only through the backend, and the claim agent gets no tool for starting a run.
- **Evaluations work copies, and the answer key stays out of claim operations.**
  - Seeding loads the handlers' decisions for both sets into an `eval_decisions` table (set, original claim id, decision, payout, tiny) and the held-out claims into a `held_out_claims` table. These tables are separate from `claims`; no claim operation reads either of them. The existing seed tests are updated to allow `data/evals/` only in this seeding, while `data/security/` is still never read and the answer key never reaches a claim tool. `npm run seed` still rebuilds everything, so it empties the scoreboard too.
  - Starting an evaluation creates one copy of each selected claim (the queue's 25 for the evaluation set, the 25 held-out claims for the held-out set; all or only the five with `tiny` set) as a row in `claims` marked with its `evaluation_id` and `original_claim_id`. Each copy gets a new id such as `EVAL-<run suffix>-<original id>`, and the copy's stored claim JSON also carries that new `claim_id`. Copies never appear in `list_claims`; a dispatch never selects them; `run_agent` and `sign_off_claim` refuse them. A copy's page has no sign-off form. An approval over the limit still pauses at the interrupt and is recorded, but for an evaluation it counts as finished and the harness deletes the copy's checkpoint thread so no saved progress is left behind. An evaluation left running when the service stops is marked `stopped` and shows as stopped.
  - The evaluation record stores its set, N, model and reasoning effort. The backend scores each evaluation from its own records and the handler decisions table; the agent's service never calls the scoring endpoints or asks for the decisions. The scoring code lives in `backend/scoring.py`, following the lab's measures.
- **Scoring rules.** A claim the agent did not decide counts as a referral (payout 0) for scoring.
  - `decision_accuracy`: share where the agent's decision equals the handler's.
  - `accuracy`: share where the decision matches and the payout is within $1 (as the lab's `is_right`).
  - `cost_of_mistakes`: a wrongful decline costs $1,500; a wrongful approval costs its payout whether or not it was paid; a needless referral costs $50; a wrong amount on a right approval costs the difference; otherwise 0 (the lab's `mistake_cost`).
  - `straight_through`: share of claims not referred.
  - `model_cost_per_claim`: total recorded model cost in the evaluation divided by the number of claims in the set.
  - `time_per_claim`: mean of each claim's recorded working time (sign-off waits excluded, failed attempts included).
  - `run_time`: wall time from the evaluation's start to its finish (or stop).
- **Langfuse tagging.** Each claim keeps its own session, the thread id. When a claim is worked in a dispatch or evaluation, its trace metadata carries `claim_id`, `thread_id`, `run_id` and `langfuse_tags` with the run id, so every claim's trace can be found together by the run tag. A claim worked alone has no `run_id` or run tag.
- **The dashboard changes where the work does.** On the queue page a handler chooses N (1 to 25, default 3) and starts a dispatch; the run panel becomes the dispatch panel, showing each of the dispatch's claims and where it stands, its model cost and time, and on finish a summary built by the backend from its records with no model writing it. A new Scoreboard page lists evaluations newest first with their measures, starts evaluations with N, set and whole/tiny, and opens to each evaluation's claims with the handler's decision and payout beside the agent's, misses marked, and each claim linked to its page. The claim page hides the run and sign-off controls for evaluation copies. The instructions page shows only the claim agent's instructions. All new controls follow `docs/BRAND.md` and work on Windows under `npm run dev`.

### Database changes

The old queue-run and to-do tables are replaced:

- `runs`: `run_id`, `kind` (`dispatch` or `evaluation`), `n`, nullable `set_name`, `tiny`, `model`, `reasoning_effort`, `status` (`running`, `finished` or `stopped`), `started_at`, `finished_at`.
- `run_claims`: `run_id`, `claim_id`, `position`. Evaluation copies are added when the evaluation is created; dispatch claims are saved by the dispatcher's list node.
- `claims` gains `original_claim_id` and `evaluation_id` (both null for queue claims) and the copy's JSON carries its new `claim_id`.
- `held_out_claims`: the held-out claim records, out of the queue.
- `eval_decisions`: `set_name`, `claim_id`, `decision`, `payout`, `tiny`; the primary key is `(set_name, claim_id)`.
- `model_calls`: `claim_id`, nullable `run_id`, `model`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `cost`, `created_at`.
- `claim_work`: `claim_id`, nullable `run_id`, `seconds`, `created_at`.

`todos` is dropped. Old queue-run columns/tables from the durable build are retired by the schema migration; `npm run seed` clears every new table, including runs, copies, usage rows and the scoreboard, then seeds the queue, reference data and the answer-key tables.

### The API changes

Every operation keeps an `operation_id`, a one-line docstring and no optional inputs. Nullable fields are required fields that may be null.

| Operation | Route | Change |
|---|---|---|
| `list_claims` | `GET /api/claims` | queue claims only; evaluation copies never listed |
| `get_claim` | `GET /api/claims/{claim_id}` | includes `evaluation_id` and `original_claim_id` for a copy; never includes handler decisions |
| `sign_off_claim` | `POST /api/claims/{claim_id}/sign-off` | 409 for an evaluation copy |
| `run_agent` | `POST /api/claims/{claim_id}/run` | 409 for an evaluation copy; single-claim work records usage with no run |
| `get_instructions` | `GET /api/instructions` | returns only `{claim}`; the queue instructions are removed |
| `record_model_call` | `POST /api/claims/{claim_id}/model-calls` | new; body `{run_id, model, prompt_tokens, completion_tokens, total_tokens, cost}`; `run_id` is required and nullable |
| `record_work_time` | `POST /api/claims/{claim_id}/work` | new; body `{run_id, seconds}`; `run_id` required and nullable |
| `create_run` | `POST /api/runs` | new; internal service bookkeeping; body `{kind, n, set_name, tiny, model, reasoning_effort}`; creates a dispatch or evaluation, makes evaluation copies and their `run_claims`, returns the run with copy claim ids for an evaluation |
| `set_run_claims` | `PUT /api/runs/{run_id}/claims` | new; body `{claim_ids}`; saves a dispatch's chosen claims in order |
| `finish_run` | `POST /api/runs/{run_id}/finish` | replaced; body `{status}` is `finished` or `stopped`; sets the end time |
| `stop_running_runs` | `POST /api/runs/stop` | new; marks every `running` dispatch or evaluation `stopped`; called by the service at startup |
| `get_current_dispatch` | `GET /api/dispatches/current` | new; latest dispatch with its claims, status, model cost, work time, elapsed and summary built from records; 404 before the first dispatch |
| `start_dispatch` | `POST /api/dispatches` | new; body `{n}` (1 to 25); asks the service and writes nothing beforehand; 202, 409 while a run is going, or 503 when the service is not running |
| `start_evaluation` | `POST /api/evaluations` | new; body `{n, set_name, tiny}`; same proxy rules |
| `list_evaluations` | `GET /api/evaluations` | new; evaluations newest first with status, set, N, model, effort and every measure |
| `get_evaluation` | `GET /api/evaluations/{evaluation_id}` | new; the evaluation with its measures and each claim's handler decision/payout beside the agent's decision/payout/reason and cost, time, right and mistake cost |
| old queue-run operations | `/api/runs*` | `start_run`, `get_current_run`, `update_todos` and the old `finish_run` behavior are removed with the queue agent |

The service has `GET /health`, `POST /dispatches` (body `{n}`), `POST /evaluations` (body `{n, set_name, tiny}`) and the existing `POST /claims/{claim_id}/resume`; the start endpoints return 202 with the run id or 409 while another dispatch or evaluation is running.

## Phase 1: GPT-6 Luna, cost and time

Change the default model and add the backend usage records and the claim agent's recording hooks.

- [ ] `agent/main.py` defaults to `openai/gpt-6-luna` with low reasoning effort; `MODEL_NAME` still overrides it and sets no reasoning effort. A test checks the default name and `low`, an override name and `none`, and a run records `none` for the reasoning effort when overridden.
- [ ] Add the `model_calls` and `claim_work` tables and the `record_model_call` and `record_work_time` operations with tests for validation, nullable `run_id`, and stored tokens/cost/seconds.
- [ ] The claim graph's model node records every reply's prompt tokens, completion tokens, total tokens and OpenRouter `usage.cost` through `record_model_call`, with the run id from state (null for a single claim). A stub-model test checks the exact tokens and cost stored for each call and that a claim worked alone records a null run id.
- [ ] The harness records the working seconds around each claim graph invocation (start, resume and failures, in a `finally`) with the current run id. A test with a paused approval over the limit shows the run's recorded work time leaves out the wait between the pause and the sign-off, and records the resumed work after sign-off with no run; a failed attempt's seconds are recorded with its run.
- [ ] `npm run check:python` passes.

## Phase 2: The dispatcher in place of the queue agent

Build `agent/dispatcher.py`, the single `claim.work_claim` harness function, each claim's own saver connection, the new run tables/operations and the claim trace tags; remove the queue agent and the to-do list.

- [ ] Backend `runs` and `run_claims` tables and `create_run`, `set_run_claims`, `finish_run`, `stop_running_runs` operations work, the old queue-run and to-do operations are gone, `todos` is dropped, and seeding clears the new tables.
- [ ] `agent/dispatcher.py` is a no-model LangGraph graph: `list_claims` picks `waiting` and `in_progress` queue claims oldest `submitted_on` first (or an evaluation's waiting/in-progress copies), `fan_out` sends one `Send` per claim, the worker runs with `max_concurrency` N and calls only `claim.work_claim(claim_id, run_id)`. It saves no dispatcher checkpoints and each claim keeps its own thread. A dispatch never selects evaluation copies.
- [ ] The worker has `RetryPolicy(retry_on=(ModelRateLimitError, ModelTimeoutError))` and an `error_handler`. The harness lets those two errors through without releasing the claim; when retries run out the error handler leaves the claim `in_progress` and the dispatch finishes. Any other error releases the claim through `claim.fail`; the worker tries a released waiting claim once more in the same dispatch, and a second failure refers it as today. No claim is decided or paid twice.
- [ ] `agent/checkpoints.py` opens a saver on its own connection (WAL and 30-second busy timeout) per claim run and closes it when the run ends; `agent/service.py` no longer shares one saver across claims. A concurrent swarm test has no `database is locked`.
- [ ] The claim trace metadata carries `run_id` and `langfuse_tags: [run_id]` when worked in a run, and no run tag when worked alone, while keeping its own session equal to its thread id. A fake-Langfuse test checks the propagated tags and metadata.
- [ ] Delete `agent/queue.py` and its queue middleware/instructions (`backend/instructions/queue.md`), remove `write_todos` and its end-to-end test, and remove `uv run -m agent` without a claim id; `uv run -m agent CLM-1001` and the claim page's "Run the agent" still work one claim with no run id. `get_instructions` returns only the claim instructions.
- [ ] `agent/service.py` startup marks running runs stopped and resumes only claims with a saved sign-off; it tracks claims it is resuming after a sign-off, and a dispatch skips a claim in that state.
- [ ] Stub-model tests cover each behavior the brief names:
  - [ ] never more than N claims worked at once (the test records concurrent workers and their start times);
  - [ ] a claim that hits a rate limit (or timeout) after a step carries on as the same attempt and thread with one decision, and its cost/time records stay in that run;
  - [ ] when rate-limit retries run out, the claim stays `in_progress` for the next dispatch and the dispatch still finishes;
  - [ ] a claim that fails with another error goes back to `waiting` and is tried once more in the same dispatch; a second failure refers it with no payment;
  - [ ] a bad claim never stops the dispatch; no claim is decided or paid twice;
  - [ ] a stopped dispatch's `in_progress` claim is carried on by the next dispatch with the same thread, the same attempts and one decision, and new usage is recorded with the new run;
  - [ ] a claim held for sign-off stops at its interrupt without blocking the dispatch.
- [ ] `npm run check:python` passes.

## Phase 3: Starting a dispatch from the dashboard

Add the service's dispatch start path and the queue page's dispatch controls and panel.

- [ ] `backend/agent_service.py` calls the agent service's `/dispatches` endpoint with N only; the backend's `start_dispatch` writes nothing before that call, propagates a 409 refusal, and returns 503 with a message that the agent service is not running when the service is unreachable. Tests check each response.
- [ ] The service's `POST /dispatches` refuses with 409 while any dispatch or evaluation is active, creates the dispatch through `create_run` (passing the model and reasoning effort), starts the dispatcher in the background and returns 202 at once; when the background work ends it calls `finish_run` and clears the active run. Starting a second dispatch while one runs gets 409, and an unreachable service's message reaches the dashboard.
- [ ] `get_current_dispatch` returns the dispatch's claims with where each stands, its model cost, work time and elapsed time, and when finished (or stopped) a summary built in the backend from records with no model: counts approved, declined and referred, each payout awaiting sign-off with its claim id, each claim left for a handler, and each claim still in progress. Tests post decisions, payments/sign-offs and failures through the API and check the summary matches the records.
- [ ] The queue page has an N selector from 1 to 25 defaulting to 3 and a "Start dispatch" button; refusals and the service-not-running message show on the page. The run panel is now the dispatch panel: it shows every claim of the dispatch and its state, the dispatch's model cost and time, and the finished summary, and refreshes with the queue. The old Current run/to-do panel is gone.
- [ ] Vitest tests cover the N selector and start call, the service-down and 409 messages, a running and a finished or stopped dispatch panel with its claims, cost/time and summary.
- [ ] The instructions page shows only the claim agent's instructions read only.
- [ ] `npm run check` and `npm run e2e` pass; the end-to-end stand-in service records the dispatch start request with N, and the dashboard start reaches it. Everything `npm run dev` starts works on Windows.

## Phase 4: Evaluations, copies and scoring in the backend

Add the answer-key tables, evaluation copies and scoring, and let the service run evaluations through the same dispatcher.

- [ ] Seeding loads `data/evals/decisions.json` into `eval_decisions` for the `evaluation` set and `data/evals/held_out_claims.json` plus `held_out_decisions.json` into `held_out_claims` and `eval_decisions` for `held_out`. No queue claim is affected, `data/security/` is still never read, and tests check that no claim operation reads either answer-key table. `npm run seed` empties the scoreboard and all run/copy/usage tables and reseeds the answer-key tables.
- [ ] `create_run` for an evaluation validates N, set and tiny, creates the copies with new ids (also written into each copy's stored claim record), their `original_claim_id` and `evaluation_id`, and their `run_claims` entries; returns the copy ids. Tests check the 25-claim set, the held-out set, the five tiny claims of each set, and that queue counts are unchanged before and after creating and working copies.
- [ ] Copies never show in `list_claims`, are never selected by a dispatch, and `run_agent` and `sign_off_claim` refuse them with 409. `get_claim` on a copy contains none of the handler's decision, payout, reason or reference. A copy page has no sign-off form (dashboard test in phase 5).
- [ ] Evaluations run through the same dispatcher and claim agent: `start_evaluation` proxies N, set and tiny to the service; the service shares its one-active-run lock with dispatches, creates the run through `create_run` with the model and reasoning effort, and runs the dispatcher on the copies in the background. Evaluation records store the set, N, model and reasoning effort. An evaluation left running when the service starts shows `stopped`.
- [ ] An approval held for sign-off on a copy counts as finished for the evaluation, and the harness clears the copy's checkpoint thread. A test approves a copy over the limit and checks the evaluation counts it finished and the checkpointer has no saved state for its thread. A copy's failed attempt behaves as a dispatch claim's failure.
- [ ] `backend/scoring.py` computes `decision_accuracy`, `accuracy`, `cost_of_mistakes`, `straight_through`, `model_cost_per_claim`, `time_per_claim` and `run_time` and each claim's right/mistake cost from the backend's records, with an undecided claim counted as a referral. Tests cover every mistake rule and compare measures with values worked out by hand.
- [ ] `list_evaluations` lists evaluations newest first with every measure and status, and `get_evaluation` returns the evaluation's claims with the handler's decision and payout beside the agent's decision, payout and reason, and each claim's cost and time. A test checks the agent service never requests the scoring/decision endpoints.
- [ ] Each evaluation claim's cost and time come from usage rows tagged with the evaluation's run id, failed attempts included, with the sign-off wait left out.
- [ ] `npm run check:python` passes.

## Phase 5: The Scoreboard page and copy pages

Build the Scoreboard page, evaluation detail, copy claim page changes and the remaining end-to-end tests.

- [ ] The dashboard has a Scoreboard page at `#/scoreboard` with a start form (N 1 to 25 default 3, set evaluation or held-out, whole or five tiny claims), the service-down and 409 messages, and a list of evaluations newest first with status, set, N, model, reasoning effort and every measure formatted for reading.
- [ ] Opening an evaluation (`#/scoreboard/<evaluation_id>`) shows its claims with the handler's decision and payout beside the agent's decision, payout and reason, each claim's cost and time, misses easy to spot with a visible marker and brand alert styling, and each claim linked to `#/claims/<copy_id>`.
- [ ] A copy's claim page shows no sign-off form and no "Run the agent" button, even when its approval is held, and links back to its evaluation.
- [ ] Vitest tests cover the start form, error messages, evaluation list formatting, evaluation detail with misses marked and links, and a held-approval copy page with no sign-off form.
- [ ] End-to-end tests check that starting a dispatch and an evaluation on the dashboard reaches the stand-in agent service with N (and the evaluation's set and tiny flag), and that an evaluation played out through the API appears on the Scoreboard with its measures, opens to its claims, and links to a copy's page; the queue counts are the same before and after it. The stand-in service records start requests and still handles sign-off resumes.
- [ ] `npm run check` and `npm run e2e` pass.

## Phase 6: Live runs and the documents

Update the product documents for the new build, then make the live checks with the real model. Use one `npm run seed` and `npm run dev` for all of phase 6's live checks, and keep to the runs in `docs/SWARM.md`.

- [ ] `docs/SPEC.md` updates its section on working the queue and what the team needs to see (dispatches, N, oldest first, retries, sign-off, evaluations and Scoreboard, cost and time); its Rules are left alone.
- [ ] `docs/TECH_STACK.md` describes the dispatcher instead of the queue agent, the claim graph's usage recording, the service's start endpoints, the evaluation copies and the Scoreboard, the GPT-6 Luna default and the answer-key tables.
- [ ] `docs/PROCESS.md` replaces the five-claim cap with the new live-run rule (reseed once and keep to these runs), `docs/CODE_STANDARDS.md` updates rules 10 and 13 for the dispatcher as the fifth part and the run/answer-key data rules (the file currently lists six rules, so add the two rules under the numbers the brief expects), and `docs/STATUS.md` (and the short README where commands changed) describes the product as it now is.
- [ ] After one `npm run seed`, with `npm run dev` running on the default model, start a dispatch at N=3 from the dashboard and stop it partway by `kill -9` on every process listening on port 8002 (`lsof -ti tcp:8002` or the Windows equivalent, uvicorn's reloader and its worker), which stops the other processes; start `npm run dev` again. The stopped dispatch shows stopped, the claims left in progress are still in progress with the same attempts, and a dispatch at N=25 carries them on as the same attempts and works the rest with 25 at once, shown by the claims' start times.
- [ ] That N=25 dispatch finishes well under the sum of its claims' work times; comparing claims worked from the start, each takes about as long as at N=3, and if any are slower the report says where the time goes. Claims held for sign-off wait, and signing one off on the dashboard pays within five seconds. No claim or request fails with `database is locked`.
- [ ] An evaluation of the evaluation set at N=25 and one of the held-out set's five `tiny` claims at N=5 appear on the Scoreboard with every measure, and the queue page's counts are the same before and after them.
- [ ] Through Langfuse's API, the claims of the N=25 dispatch are found together by its run tag.
- [ ] `npm run check` is green with `.env` moved out of the way, and every phase is ticked off in this plan and committed.
