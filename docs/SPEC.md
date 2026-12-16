# The claims pilot

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The pilot

We want an AI agent, the UnderCover Agent, to work the queue the way a handler does. For each claim it should:

- read the claim, the customer's policy and claim history
- find and read the sections of the policy wording and the claims manual it needs, rather than being handed the whole documents
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy or the manual

Our goal is to handle claims straight through, as accurately as our handlers do.

## Working the queue

A claim is `waiting`, `in_progress`, `awaiting_signoff` or `decided`.

- A handler starts a dispatch from the queue page, choosing N, the number of claim agents that work at once, from 1 to 25 (3 to start with). Code chooses the claims, not a model: every queue claim that is `waiting` or `in_progress`, oldest `submitted_on` first. Only one dispatch or evaluation runs at a time. If the agent's service is not running, the dashboard says so.
- Claim agents work the chosen claims in parallel, each claim on its own thread, up to N at once. For each claim the agent reads the claim, the customer's policy and earlier claims, finds and reads the sections of the policy wording and claims manual it needs, works out an approved payout with the backend's payout rules, and records its decision.
- Starting a waiting claim moves it to `in_progress` on a fresh agent thread. Its attempt count is unchanged.
- An approval within the $1,000 limit is paid by the system as part of the agent's work and the claim becomes `decided`. An approval over the limit is recorded as `awaiting_signoff`: the agent saves its progress and pauses until a handler signs off.
- A handler signs off a held payout on the dashboard. The sign-off records who signed off and when, and the claim returns to `in_progress`. The agent picks the claim up from where it paused, pays it and moves it to `decided`. The payment records the handler and the sign-off time. If the agent is not running when the handler signs off, its next dispatch or its service startup picks the claim up. A handler can only sign off for now; rejecting a held payout comes later.
- If a dispatch or the agent is stopped partway through a claim, the claim stays `in_progress`. The next dispatch carries it on from the last saved step on the same thread without counting a new attempt.
- A claim that hits a rate limit or timeout waits and carries on from where it got to as the same attempt. When those retries run out, the claim stays in progress for the next dispatch. A claim that fails with any other error returns to `waiting` with its attempt count increased and starts again on a fresh thread; its dispatch tries it once more, and a second failure refers the claim to a handler.
- Decisions and payments are recorded once. A repeat of the same decision or payment is treated as done; a different decision or payment amount is refused.
- Every model call records its tokens and cost, and the agent records the time it spends working on each claim, leaving out any wait for a sign-off. The records show which dispatch or evaluation they belong to, or none when a claim is worked alone. A dispatch's records give its model cost and work time.
- A handler can start an evaluation on the Scoreboard, on the evaluation set (the 25 queue claims) or the held-out set, whole or just its five tiny claims, with N from 1 to 25. An evaluation works copies of the claims through the same dispatcher and claim agent. Copies never show in the queue, are never chosen by a dispatch, and cannot be signed off. An approval held for sign-off on a copy counts as finished. An evaluation stopped partway shows as stopped.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off or decided.
- A dispatch panel with its claims and where each stands, its model cost, work time and elapsed time, and on finishing a summary built from the records: how many claims were approved, declined and referred, each payout waiting for sign-off, each claim left for a handler and each claim still in progress.
- Each claim in full, with the agent's decision and its reasons, the sections it read and its steps.
- The agent's instructions, read only.
- A Scoreboard listing evaluations newest first with status, set, N, model, reasoning effort and the measures: decision accuracy, accuracy, cost of mistakes, straight-through rate, model cost per claim, time per claim and run time. Each evaluation opens to its claims with the handler's decision and payout beside the agent's, each claim's cost and time, and misses marked, with each claim linked to its page.

## Rules

- A payout over $1,000 needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording and the claims manual.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims and our handlers' decisions in `data/evals/` are for evaluations and stay out of the queue and out of claim work.

## Not for now

- No sign-in. Everyone who uses the screens sees everything.
- No real payments.
- No messages to customers.