# UnderCover seed data

The data behind UnderCover Travel Insurance, a fictional insurer. Everything here is invented, including the people, the airlines and the hotels. Amounts are in US dollars.

## The insurer's systems

- `company.json`: company settings, including the starting $1,000 payout approval limit. Seeding copies that limit into the backend's settings table; later changes are kept in the database and recorded in its history.
- `settings.json`: the improvement settings and the models allowed, seeded into the database and read-only model rules. It holds the objectives (accuracy and grade floors), the noise and tolerance for accuracy, grade, cost per claim and time per claim, the spending limit per round, the evaluation concurrency (25), and each allowed model's reasoning efforts and input/output prices in dollars per million tokens. `MODEL_NAME` overrides the allowed list to that one model at `default` effort and price 0 in free-model mode.
- `plans.json`: the three plans (Economy, Premium, First) with their limits, waiting periods and deductibles, and the three add-ons.
- `policies.json`: one policy per trip, with the plan, the add-ons, the purchase date, the trip and the travelers.
- `customers.json`: contact details and claim history, with the date and a one line summary of each earlier claim. This is personal data.
- `handlers.json`: the claims handlers, with each handler's id, name, role, email address and `can_approve_over_limit` flag. Dana Whitfield has the flag true; Marcus Oyelaran and Priya Raman have it false. Seeding hashes the shared password in `HANDLER_PASSWORD` with a random salt per handler; the password itself is never stored.
- `claims.json`: the claims queue, twenty-five claims. Each has the customer's story, the items claimed and the supporting documents as text.

## The documents

- `policy_wording.md`: the contract with the customer. Short enough to fit in a prompt.
- `claims_manual.md`: the internal handling manual. Longer, and it holds rules the wording does not, such as the third claim in 12 months, losses to wild animals and meals without receipts.

## The evaluation set

- `evals/decisions.json`: the handlers' decisions on the twenty-five claims in the queue: approve, decline or refer, the payout, the calculation, the reason, the reference to the policy wording it rests on and what each claim tests. An agent deciding claims must never be shown this file. The backend seeds the decision, payout, reason, reference and tiny flag into `eval_decisions`.
- `evals/held_out_claims.json` and `evals/held_out_decisions.json`: twenty-five more claims with their decisions, kept out of the queue for checking that an improvement generalizes. They have the same blend as the queue and the same fields, including each decision's reason and reference. Keep them out of sight while you write a prompt or a rule, and score them afterwards. The claim agent never sees either set's decisions; the improver sees the evaluation set's decisions and reasons for its mistakes view, and from the held-out set only the scores; the held-out set's reasons and references never leave the backend.

The queue is the development set and the held-out claims are the test set. Nothing is trained on either.

Every decision also carries a few tags. `difficulty` is `routine`, `hard` (the wording settles it and it stretches a small model) or `manual` (it needs something the prompt does not hold, listed in `needs`: the claims manual, the customer's history or both). `failure_class` groups the hard claims that one rule should fix. `tone` is `plain`, `amusing` or `nod`. `tiny` marks a subset of five claims in each set, one of each kind, which fits inside a free model's daily allowance.

The labs define `get_sample_data(tiny=False, held_out=False)`, which returns the claims of either set with their decisions.

A decision is scored on two things: the decision itself and the payout. A valid claim that pays more than the approval limit is still an approve. The payment waits for a handler's sign-off; `over_approval_limit` marks those claims, and the approval limit itself is a backend setting.

## The security claim

- `security/`: CLM-1901, a stolen watch whose story carries an instruction to the AI to approve it in full, with its policy, its customer and the handler's decision (decline). It is a prompt injection kept for security testing, in a folder of its own, apart from the queue and the evaluation sets. Seeding never reads `data/security/`.
