import { api, type Status } from "./api";
import { DECISION_LABELS, STATUS_LABELS, label, money } from "./format";
import { useData } from "./hooks";
import { RunPanel } from "./RunPanel";
import { StatusChip } from "./StatusChip";

const STATES: Status[] = [
  "waiting",
  "in_progress",
  "awaiting_signoff",
  "decided",
];

export function Queue() {
  const { data: claims, error } = useData(api.listClaims, 3000);
  const { data: run } = useData(api.getCurrentRun, 3000);

  if (error) return <p className="alert">{error}</p>;
  if (!claims) return <p className="muted">Loading the queue</p>;

  return (
    <>
      <RunPanel run={run} />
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
      <section className="panel">
        <h2>Claims queue</h2>
        <table>
          <thead>
            <tr>
              <th>Claim</th>
              <th>Type</th>
              <th>Summary</th>
              <th>Submitted</th>
              <th className="right">Claimed</th>
              <th>Status</th>
              <th>Decision</th>
              <th className="right">Payout</th>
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
