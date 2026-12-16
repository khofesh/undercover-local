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

- Starting a waiting claim moves it to `in_progress` on a fresh agent thread. Its attempt count is unchanged.
- The agent reads the claim, the customer's policy and earlier claims, finds and reads the sections of the policy wording and claims manual it needs, works out an approved payout with the backend's payout rules, and records its decision.
- An approval within the $1,000 limit is paid by the system as part of the agent's work and the claim becomes `decided`. An approval over the limit is recorded as `awaiting_signoff`: the agent saves its progress and pauses until a handler signs off.
- A handler signs off a held payout on the dashboard. The sign-off records who signed off and when, and the claim returns to `in_progress`. The agent picks the claim up from where it paused, pays it and moves it to `decided`. The payment records the handler and the sign-off time. If the agent is not running when the handler signs off, its next run picks the claim up. A handler can only sign off for now; rejecting a held payout comes later.
- If the agent is stopped partway through a claim, the claim stays `in_progress`. The next time the agent runs, it carries on from the last saved step on the same thread without counting a new attempt.
- A claim that fails with an error returns to `waiting` with its attempt count increased and starts again on a fresh thread next time. A second failure refers the claim to a handler.
- Decisions and payments are recorded once. A repeat of the same decision or payment is treated as done; a different decision or payment amount is refused.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off or decided.
- Each claim in full, with the agent's decision and its reasons.
- What the agent is doing on a claim while it works, step by step.
- The agent's instructions, read only.

## Rules

- A payout over $1,000 needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording and the claims manual.
- Our handlers' own decisions on these claims are in `data/evals/`. We use them to check the agent's work. The agent must never see them.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual. The held-out claims in `data/evals/` are for checking the agent later and stay out of the queue.

## Not for now

- No sign-in. Everyone who uses the screens sees everything.
- No real payments.
- No messages to customers.