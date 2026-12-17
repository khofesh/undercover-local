import { useCallback, useState } from "react";
import { api, type Claim, type Step } from "./api";
import { DECISION_LABELS, label, money } from "./format";
import { useData } from "./hooks";
import { useHandler } from "./session";

export function Details({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel">
      <h2>The claim</h2>
      <p className="quote">{claim.story}</p>
      <dl>
        <dt>Type</dt>
        <dd>{label(claim.claim_type)}</dd>
        <dt>Incident</dt>
        <dd>
          <span className="mono">{claim.incident_date}</span>,{" "}
          {claim.incident_location}
        </dd>
        <dt>Submitted</dt>
        <dd className="mono">{claim.submitted_on}</dd>
        {claim.attempts > 0 && (
          <>
            <dt>Attempts</dt>
            <dd aria-label="Attempts">{claim.attempts}</dd>
          </>
        )}
      </dl>
      <h3>Items claimed</h3>
      <table>
        <tbody>
          {claim.items.map((item) => (
            <tr key={item.description}>
              <td>{item.description}</td>
              <td>{label(item.category)}</td>
              <td className="right money">{money(item.amount)}</td>
            </tr>
          ))}
          <tr>
            <td>
              <strong>Total claimed</strong>
            </td>
            <td />
            <td className="right money">
              <strong>{money(claim.amount_claimed)}</strong>
            </td>
          </tr>
        </tbody>
      </table>
      <h3>Documents</h3>
      {claim.documents.map((document) => (
        <div className="document" key={document.name}>
          <strong>{document.name}</strong>{" "}
          <span className="muted">{label(document.type)}</span>
          <p>{document.content}</p>
        </div>
      ))}
    </section>
  );
}

export function PolicyPanel({ policyId }: Readonly<{ policyId: string }>) {
  const load = useCallback(() => api.getPolicy(policyId), [policyId]);
  const { data: policy, error } = useData(load);
  if (error) {
    return (
      <section className="panel">
        <h2>Policy</h2>
        <p className="alert">{error}</p>
      </section>
    );
  }
  if (!policy) {
    return (
      <section className="panel">
        <h2>Policy</h2>
        <p className="muted">Loading the policy</p>
      </section>
    );
  }
  const addOns = policy.add_on_details.map((a) => a.name).join(", ");
  return (
    <section className="panel">
      <h2>Policy</h2>
      <dl>
        <dt>Policy</dt>
        <dd className="mono">{policy.policy_id}</dd>
        <dt>Plan</dt>
        <dd>{policy.plan_details.name}</dd>
        <dt>Add-ons</dt>
        <dd>{addOns || "None"}</dd>
        <dt>Bought</dt>
        <dd className="mono">{policy.purchased_on}</dd>
        <dt>Trip</dt>
        <dd>
          {policy.trip.destination},{" "}
          <span className="mono">
            {policy.trip.departs_on} to {policy.trip.returns_on}
          </span>
        </dd>
        <dt>Trip cost</dt>
        <dd className="money">{money(policy.trip.trip_cost)}</dd>
        <dt>Travelers</dt>
        <dd>{policy.travelers.join(", ")}</dd>
      </dl>
    </section>
  );
}

export function HistoryPanel({ customerId }: Readonly<{ customerId: string }>) {
  const load = useCallback(() => api.getClaimHistory(customerId), [customerId]);
  const { data: history, error } = useData(load);
  if (error) {
    return (
      <section className="panel">
        <h2>Earlier claims</h2>
        <p className="alert">{error}</p>
      </section>
    );
  }
  if (!history) {
    return (
      <section className="panel">
        <h2>Earlier claims</h2>
        <p className="muted">Loading earlier claims</p>
      </section>
    );
  }
  return (
    <section className="panel">
      <h2>Earlier claims</h2>
      {history.length === 0 && <p className="muted">None</p>}
      {history.map((c) => (
        <p key={c.claim_id}>
          <span className="mono">{c.filed_on}</span> {c.summary}.{" "}
          {label(c.outcome)},{" "}
          <span className="money">{money(c.amount_paid)}</span>
        </p>
      ))}
    </section>
  );
}

function PaymentStatus({ claim }: Readonly<{ claim: Claim }>) {
  if (claim.payment) {
    const signer = claim.signoff ?? claim.payment;
    const signedOff = Boolean(signer.handler_name && signer.signed_off_at);
    return (
      <p>
        Paid <span className="money">{money(claim.payment.amount)}</span> on{" "}
        <span className="mono">{claim.payment.paid_at}</span>
        {signedOff && (
          <>
            , signed off by {signer.handler_name} on{" "}
            <span className="mono">{signer.signed_off_at}</span>
          </>
        )}
      </p>
    );
  }
  if (claim.status === "awaiting_signoff") {
    return (
      <p className="notice">
        {claim.evaluation_id
          ? "This evaluation copy's payout is over $1,000 and is held. It counts as finished for the evaluation."
          : "The payout is over $1,000, so the payment is held until a handler signs off."}
      </p>
    );
  }
  if (claim.signoff) {
    return (
      <p>
        Signed off by {claim.signoff.handler_name} on{" "}
        <span className="mono">{claim.signoff.signed_off_at}</span>. The agent
        is paying the claim.
      </p>
    );
  }
  return claim.decision?.decision === "approve" ? (
    <p className="muted">Not paid yet</p>
  ) : null;
}

function SignOffForm({
  claim,
  onDone,
}: Readonly<{ claim: Claim; onDone: () => void }>) {
  const handler = useHandler();
  const [error, setError] = useState<string>();

  if (!handler.can_approve_over_limit) {
    return (
      <p className="notice">
        {handler.name} cannot sign off payouts over the limit. Only a handler
        who can approve payouts over the limit can sign off.
      </p>
    );
  }

  const signOff = () => {
    api
      .signOff(claim.claim_id)
      .then(onDone)
      .catch((reason: unknown) => {
        setError(String(reason));
      });
  };

  return (
    <div className="signoff">
      <button type="button" onClick={signOff}>
        Sign off
      </button>
      <span className="muted">as {handler.name}</span>
      {error && <p className="alert">{error}</p>}
    </div>
  );
}

export function DecisionPanel({
  claim,
  onChange,
}: Readonly<{ claim: Claim; onChange: () => void }>) {
  const { decision } = claim;
  return (
    <section className="panel">
      <h2>Decision</h2>
      {decision ? (
        <>
          <p>
            <span className={`decision-${decision.decision}`}>
              {DECISION_LABELS[decision.decision]}
            </span>
            {decision.decision === "approve" && (
              <>
                {" "}
                for <span className="money">{money(decision.payout)}</span>
              </>
            )}
          </p>
          <p className="quote">{decision.reason}</p>
          <dl>
            <dt>Policy section</dt>
            <dd>{decision.policy_section}</dd>
            <dt>Decided</dt>
            <dd className="mono">{decision.decided_at}</dd>
          </dl>
          <PaymentStatus claim={claim} />
          {claim.status === "awaiting_signoff" && !claim.evaluation_id && (
            <SignOffForm claim={claim} onDone={onChange} />
          )}
        </>
      ) : (
        <p className="muted">No decision yet</p>
      )}
    </section>
  );
}

const STEP_LABELS: Record<Step["kind"], string> = {
  tool_call: "Calls",
  tool_result: "Result",
  message: "Agent",
  reading: "Reading",
  error: "Error",
};

export function SectionsPanel({ claim }: Readonly<{ claim: Claim }>) {
  const readings = claim.steps.filter((step) => step.kind === "reading");
  return (
    <section className="panel">
      <h2>Sections read</h2>
      {readings.length === 0 ? (
        <p className="muted">No sections read yet</p>
      ) : (
        <ul className="sections" aria-label="Sections read">
          {readings.map((step, index) => (
            <li key={index}>{step.text}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function StepsPanel({ claim }: Readonly<{ claim: Claim }>) {
  return (
    <section className="panel">
      <h2>What the agent did</h2>
      {claim.status === "in_progress" && (
        <p className="muted">The agent is working on this claim</p>
      )}
      {claim.steps.length === 0 ? (
        <p className="muted">No steps yet</p>
      ) : (
        <ol className="steps" aria-label="Agent steps">
          {claim.steps.map((step, index) => (
            <li className={`step step-${step.kind}`} key={index}>
              <span className="step-kind">{STEP_LABELS[step.kind]}</span>
              <span className="step-text">{step.text}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
