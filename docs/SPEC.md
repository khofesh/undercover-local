# The claims platform

From the head of claims operations at UnderCover Travel Insurance.

## How claims work today

UnderCover sells travel insurance on three plans: Economy, Premium and First. Our three claims handlers work through a queue of claims by hand. For each claim, a handler reads the customer's story and documents and checks them against the policy and our policy wording. Then they approve the claim with a payout, decline it or refer it. A claim is referred when it needs someone's judgment or more information, as the claims manual explains.

## The platform

We want an AI claims platform, with the UnderCover Agent working the queue the way a handler does. For each claim it should:

- read the claim, the customer's policy and claim history
- find and read the sections of the policy wording and the claims manual it needs, rather than being handed the whole documents
- approve, decline or refer the claim
- work out the payout when it approves
- explain the decision in two or three sentences, along with the relevant section of the policy or the manual

Our goal is to handle claims straight through, as accurately as our handlers do. We will keep improving the agent with an improver, in versions, under our team's approval.

## Signing in

Our handlers sign in to the dashboard with their email address and the shared handler password from `HANDLER_PASSWORD`, which the backend checks itself. There is no sign-up. Every page needs a signed-in handler, and the header shows who is signed in, with a way to sign out. The backend checks the signed-in handler on every action a handler takes: signing off a payout, starting a dispatch, an evaluation or a round, stopping a round, approving or rejecting a proposal and changing a setting.

Dana Whitfield is our senior handler. Marcus Oyelaran and Priya Raman cannot sign off payouts over the limit, start or stop a round, approve or reject a proposal, or change a setting. When they look at a held payout, a round or the settings, the page says what they cannot do and why, and the backend refuses it too.

## Working the queue

A claim is `waiting`, `in_progress`, `awaiting_signoff` or `decided`.

- A signed-in handler starts a dispatch from the queue page, choosing N, the number of claim agents that work at once, from 1 to 25 (3 to start with). Code chooses the claims, not a model: every queue claim that is `waiting` or `in_progress`, oldest `submitted_on` first. Only one dispatch, evaluation or stretch of the improver's work runs at a time; refusals name what is running. If the agent's service is not running, the dashboard says so.
- Claim agents work the chosen claims in parallel, each claim on its own thread, up to N at once. For each claim the agent reads the claim, the customer's policy and earlier claims, finds and reads the sections of the policy wording and claims manual it needs, works out an approved payout with the backend's payout rules, and records its decision.
- Starting a waiting claim moves it to `in_progress` on a fresh agent thread. Its attempt count is unchanged.
- An approval within the approval limit is paid by the system as part of the agent's work and the claim becomes `decided`. An approval over the limit is recorded as `awaiting_signoff`: the agent saves its progress and pauses until a handler signs off. The approval limit is a setting, starting at $1,000, captured on each decision when it is recorded.
- A handler signs off a held payout on the dashboard. The sign-off records the signed-in handler and when, and the claim returns to `in_progress`. The agent picks the claim up from where it paused, pays it and moves it to `decided`. The payment records the handler and the sign-off time. If the agent is not running when the handler signs off, its next dispatch or its service startup picks the claim up. A handler can only sign off for now; rejecting a held payout comes later.
- If a dispatch or the agent is stopped partway through a claim, the claim stays `in_progress`. The next dispatch carries it on from the last saved step on the same thread without counting a new attempt.
- A claim that hits a rate limit or timeout waits and carries on from where it got to as the same attempt. When those retries run out, the claim stays in progress for the next dispatch. A claim that fails with any other error returns to `waiting` with its attempt count increased and starts again on a fresh thread; its dispatch tries it once more, and a second failure refers the claim to a handler.
- Decisions and payments are recorded once. A repeat of the same decision or payment is treated as done; a different decision or payment amount is refused.
- Every model call records its tokens and cost, and the agent records the time it spends working on each claim, leaving out any wait for a sign-off. The records show which dispatch or evaluation they belong to, or none when a claim is worked alone. A dispatch's records give its model cost and work time.
- A signed-in handler can start an evaluation on the Scoreboard, on the evaluation set (the 25 queue claims) or the held-out set, whole or just its five tiny claims, with N from 1 to 25. An evaluation works copies of the claims through the same dispatcher and claim agent. Copies never show in the queue, are never chosen by a dispatch, and cannot be signed off. An approval held for sign-off on a copy counts as finished. An evaluation stopped partway shows as stopped. A dispatch always uses the current configuration version, and so does an evaluation started on the Scoreboard; each records the version it used.

## Configuration, the judge and the improver

- **Configuration versions:** The claim agent works from a configuration: its instructions, model and reasoning effort. The backend keeps these in versions, starting at version 1. Each version records its reason, who proposed it, who approved it and when. A dispatch and a Scoreboard evaluation use the current version. The agent fetches only its instructions, model and reasoning effort, never scores.
- **The judge:** Each claim in an evaluation is graded against the handler's reason and reference by Jev, `typesafe/jev-1.13`, called from the backend. It gives a grade from F to A, a score from 0 to 3, and two checks of whether the agent gave the same grounds and the same section as the handler. The score is Jev's score and the letter is its most likely grade. A claim the agent did not decide is graded F without asking the judge; a claim the judge could not grade shows as not graded and is left out of the average. The judge's cost is recorded with the evaluation, apart from the claim agent's cost.
- **Improvement rounds:** On the Improvement page, a handler who can sign off over the limit starts a round, and can stop an open round. Only one round is open at a time, and it works to the settings as they stood when it started. A version's scores are the averages of the whole-set evaluations rounds ran on it; if the current version lacks one on the evaluation set and two on the held-out set, the round runs them first.
- The improver follows a versioned recipe, starting with the lab's first recipe. It reads the current version and its scores on both sets; the wrong claims and the five right ones it explained least well from the current version's latest evaluation-set evaluation, with our handlers' decisions and reasons beside the agent's and the judge's grade and checks; earlier rounds; the objectives, noise, tolerance and rule; spending left; and the models allowed. From the held-out set it sees only the scores, never the claims, reasons or references.
- The improver proposes a change with a reason. A proposal outside the allowed models, or one that names a claim in the instructions, goes back to the improver without reaching a handler. A waiting proposal shows the instruction diff and the model and reasoning effort before and after. A handler approves or rejects it; a rejection reason goes back to the improver, which may propose again. On approval the round runs the new version once on the evaluation set and twice on the held-out set. The backend keeps or rolls it back: a new version is kept when it meets the objectives, at least one measure improves by more than its noise and none gets worse by more than its tolerance. No graded claims, stopped evaluations or unaffordable evaluations roll it back. A kept version becomes the current version.
- The improver then proposes a new recipe, which a handler approves or rejects in the same way, shown as a diff. Each round records its recipe version, settings, version tried, reason, held-out scores before and after, verdict and why, approvals and rejections with handlers and times, and cost.
- A round stopped before its verdict leaves the current version unchanged; one stopped after keeps its verdict. A round where the improver proposes nothing finishes with no version tried.
- **Spending:** Each round has a spending limit covering the improver's calls, all its evaluations including the first ones, and the judge. An evaluation likely to cost more than what is left is refused, and once the limit is spent no new claim starts in its evaluations; an evaluation cut short shows as stopped.
- While a round waits for a handler, dispatches and evaluations can run. The improver's own evaluations are part of its work and never refused because of the one-run rule.

## Settings

Every signed-in handler can see the platform's settings. A handler who can sign off over the limit can change them; every change records who and when.

- the approval limit, $1,000 to start with
- the business objectives: floors on held-out accuracy and on the judge's grade
- the noise and the tolerance for accuracy, grade, cost per claim and time per claim
- the spending limit for each round
- how many claim agents work at once in the improver's evaluations

The allowed models, their reasoning efforts and prices are read-only from a file in `data/` and cannot be changed on the page. The appearance (light, dark or the same as the computer) is kept in each browser. A new approval limit applies to decisions recorded after it; earlier decisions keep their outcome.

## What the team needs to see

- The queue, with where each claim stands: waiting, in progress, waiting for sign-off or decided.
- A dispatch panel with its claims and where each stands, its model cost, work time and elapsed time, and on finishing a summary built from the records: how many claims were approved, declined and referred, each payout waiting for sign-off, each claim left for a handler and each claim still in progress.
- Each claim in full, with the agent's decision and its reasons, the sections it read and its steps.
- A Configuration page showing the current version, every version with its held-out scores, and what each version changed from the one before.
- A Scoreboard listing evaluations newest first with status, set, N, model, reasoning effort and the measures: decision accuracy, accuracy, average grade, cost of mistakes, straight-through rate, model cost per claim, judge cost, time per claim and run time. Each evaluation opens to its claims with the handler's decision and payout beside the agent's, each claim's grade and two checks shown as yes or no (or not graded), cost and time, and misses marked, with each claim linked to its page.
- An Improvement page showing where an open round has got to, waiting proposals with readable diffs, approve and reject controls, rounds newest first with all recorded fields and cost, a chart of held-out accuracy and grade for each version tried, and the recipe versions with diffs.
- A Settings page with the settings, read-only allowed models, change controls for authorized handlers and the appearance switch.
- The whole dashboard to an enterprise standard: clear page headers, consistent spacing and alignment, right-aligned numbers with units, colored-and-worded statuses, readable diffs, actionable loading, empty and error states, confirmation dialogs before changes to the agent or a setting, and light and dark modes following `docs/BRAND.md`.

## Rules

- A payout over the approval limit needs a handler's sign-off. The agent can approve such a claim, but the payment waits until a handler signs off. The system must block the payment until then, even if the agent tries to pay.
- Decisions follow the policy wording and the claims manual.
- Our handlers' own decisions on these claims are in `data/evals/`, with their reasons and references. We use them to check the agent's work. The claim agent must never see them. The improver may read the handlers' decisions and reasons on the evaluation set only; nothing in the agent reads the held-out set's, and the held-out set's reasons and claims never leave the backend. The dashboard shows both sets' decisions.
- Amounts are in US dollars.

## Our records

Everything is in `data/`, described in `data/README.md`: the claims queue, the policies, the customers, the plans, the handlers, the policy wording and the claims manual, and `settings.json` with the improvement settings and allowed models. The held-out claims and our handlers' decisions in `data/evals/` are for evaluations and stay out of the queue and out of claim work.

## Not for now

- No real payments.
- No messages to customers.
- Rejecting a held payout as a handler comes later.
