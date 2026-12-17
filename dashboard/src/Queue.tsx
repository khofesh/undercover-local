import { useState } from "react";
import { api, type Status } from "./api";
import { DispatchPanel } from "./DispatchPanel";
import { DECISION_LABELS, STATUS_LABELS, label, money } from "./format";
import { useData } from "./hooks";
import { PageHeader } from "./PageHeader";
import { StatusChip } from "./StatusChip";

const STATES: Status[] = [
  "waiting",
  "in_progress",
  "awaiting_signoff",
  "decided",
];

const AGENT_COUNTS = Array.from({ length: 25 }, (_, index) => index + 1);

export function Queue() {
  const {
    data: claims,
    error,
    reload: reloadClaims,
  } = useData(api.listClaims, 3000);
  const { data: dispatch, reload: reloadDispatch } = useData(
    api.getCurrentDispatch,
    3000,
  );
  const [n, setN] = useState(3);
  const [startError, setStartError] = useState<string>();

  if (error) {
    return (
      <>
        <PageHeader
          title="Claims queue"
          description="Start a dispatch or open a claim to see the agent's work."
        />
        <p className="alert">{error}</p>
        <button type="button" onClick={reloadClaims}>
          Try again
        </button>
      </>
    );
  }
  if (!claims) {
    return (
      <>
        <PageHeader
          title="Claims queue"
          description="Start a dispatch or open a claim to see the agent's work."
        />
        <p className="muted">Loading the queue</p>
      </>
    );
  }

  const startDispatch = () => {
    setStartError(undefined);
    api
      .startDispatch(n)
      .then(() => {
        reloadDispatch();
        reloadClaims();
      })
      .catch((reason: unknown) => {
        setStartError(String(reason));
      });
  };

  return (
    <>
      <PageHeader
        title="Claims queue"
        description="Start a dispatch to work the waiting claims, or open a claim to see its decision and steps."
      />
      <section className="panel" aria-label="Start a dispatch">
        <h2>Start a dispatch</h2>
        <div className="dispatch-controls">
          <label>
            Claim agents at once{" "}
            <select
              aria-label="Claim agents at once"
              value={n}
              onChange={(event) => {
                setN(Number(event.target.value));
              }}
            >
              {AGENT_COUNTS.map((count) => (
                <option key={count} value={count}>
                  {count}
                </option>
              ))}
            </select>
          </label>
          <button type="button" onClick={startDispatch}>
            Start dispatch
          </button>
        </div>
        {startError && <p className="alert">{startError}</p>}
      </section>
      <DispatchPanel dispatch={dispatch} />
      <div className="tiles">
        {STATES.map((state) => (
          <div className="tile" key={state}>
            <StatusChip status={state} />
            <strong aria-label={`${STATUS_LABELS[state]} count`}>
              {claims.filter((c) => c.status === state).length}
            </strong>
          </div>
        ))}
      </div>
      <section className="panel" aria-label="Claims">
        {claims.length === 0 && (
          <p className="muted">No claims in the queue yet.</p>
        )}
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Type</th>
              <th>Summary</th>
              <th>Submitted</th>
              <th className="right">Claimed (USD)</th>
              <th>Status</th>
              <th>Decision</th>
              <th className="right">Payout (USD)</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((claim) => (
              <tr key={claim.claim_id}>
                <td className="mono">
                  <a href={`#/claims/${claim.claim_id}`}>{claim.claim_id}</a>
                </td>
                <td>{label(claim.claim_type)}</td>
                <td>{claim.summary}</td>
                <td className="mono">{claim.submitted_on}</td>
                <td className="right money">{money(claim.amount_claimed)}</td>
                <td>
                  <StatusChip status={claim.status} />
                </td>
                <td>
                  {claim.decision && (
                    <span className={`decision-${claim.decision}`}>
                      {DECISION_LABELS[claim.decision]}
                    </span>
                  )}
                </td>
                <td className="right money">
                  {claim.payout === null ? "" : money(claim.payout)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
