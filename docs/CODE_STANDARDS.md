# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.

## Agent and data

7. The improver is a sixth part of the agent, `agent/improver.py`, with its own backend client, `agent/improver_client.py`. Its tools reach the backend only through that client. The claim agent's client in `agent/main.py` keeps no way to read scores or the handlers' decisions. The improver may read the handlers' decisions and reasons on the evaluation set, never the held-out set's claims, reasons or references.
8. The backend holds the rules: payout limits, the keep-or-roll-back rule, spending limits, round records, configuration and recipe versions, settings and sessions. The agent asks the backend through its API; code chooses claims, evaluates changes and keeps or rolls back versions.
9. Handler actions are checked in the backend with the signed-in handler's session. Only a handler with `can_approve_over_limit` may sign off over-limit payouts, start or stop a round, approve or reject proposals or change settings.
10. The agent has six parts: `main.py`, `claim.py`, `service.py`, `tracing.py`, `dispatcher.py` and `improver.py`, with the improver's client in `improver_client.py`. The dispatcher is a no-model LangGraph graph, and its worker calls only `claim.work_claim`, so the claim agent can later move to the cloud.
11. The claim agent's configuration and the improver's recipe are versioned records owned by the backend. The judge is `backend/judge.py` only, because the backend holds the handlers' decisions and reasons. The dashboard reads everything it shows from the backend's records.
12. Keep the judge and the improver bounded: grading calls run in parallel with a timeout and retries off; the improver has a model-call cap, `parallel_tool_calls=False`, and human approval on its two propose tools.
13. Runs and the answer key stay apart. Usage and work time are recorded with the run they happened in, or with none; `eval_decisions` and `held_out_claims` are read only for evaluations, scoring and the improver's allowed evaluation-set view, never by claim operations or the claim agent. The held-out set's reasons and claims never leave the backend. Evaluation copies never show in the queue and are never chosen by a dispatch.
14. Write the instructions around the improver's recipe as goals, not scripts. The recipe is data the improver follows; the instructions say what the claim agent works from, what a change may not do (name a claim), and what the improver is aiming for.
