# Code standards

1. Keep it simple, do not overcomplicate.
2. Comments only when necessary.
3. Be concise: a short README and no emojis.
4. IMPORTANT: avoid overly defensive code. Handle exceptions only when necessary.
5. Use uv: ALWAYS `uv run`, NEVER `python3`.
6. TypeScript: strict mode, never `any`.

## Agent and data

10. The agent has five parts: `main.py`, `claim.py`, `service.py`, `tracing.py` and `dispatcher.py`. The dispatcher is a no-model LangGraph graph, and its worker calls only `claim.work_claim`, so the claim agent can later move to the cloud.

13. Runs and the answer key stay apart. Usage and work time are recorded with the run they happened in, or with none; `eval_decisions` and `held_out_claims` are read only for evaluations and scoring, never by claim operations or the agent service; evaluation copies never show in the queue and are never chosen by a dispatch.
