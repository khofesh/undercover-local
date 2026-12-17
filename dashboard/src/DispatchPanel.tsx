import type { Dispatch, DispatchSummary } from "./api";
import {
  DECISION_LABELS,
  RUN_STATUS_LABELS,
  duration,
  label,
  modelCost,
  money,
} from "./format";
import { StatusChip } from "./StatusChip";

function Summary({ summary }: Readonly<{ summary: DispatchSummary }>) {
  return (
    <div className="dispatch-summary" aria-label="Dispatch summary">
      <h3>Summary</h3>
      <div className="summary-counts">
        <span>
          Approved <strong>{summary.approved}</strong>
        </span>
        <span>
          Declined <strong>{summary.declined}</strong>
        </span>
        <span>
          Referred <strong>{summary.referred}</strong>
        </span>
      </div>
      <dl>
        <dt>Waiting for sign-off</dt>
        <dd>
          {summary.awaiting_signoff.length === 0
            ? "None"
            : summary.awaiting_signoff.map((entry) => (
                <span key={entry.claim_id} className="summary-claim">
                  <span className="mono">{entry.claim_id}</span>{" "}
                  <span className="money">{money(entry.payout)}</span>
                </span>
              ))}
        </dd>
        <dt>Left for a handler</dt>
        <dd>
          {summary.left_for_handler.length === 0
            ? "None"
            : summary.left_for_handler.join(", ")}
        </dd>
        <dt>Still in progress</dt>
        <dd>
          {summary.in_progress.length === 0
            ? "None"
            : summary.in_progress.join(", ")}
        </dd>
      </dl>
    </div>
  );
}

export function DispatchPanel({
  dispatch,
}: Readonly<{ dispatch: Dispatch | null | undefined }>) {
  return (
    <section className="panel" aria-label="Dispatch">
      <h2>Dispatch</h2>
      {dispatch === undefined && <p className="muted">Loading the dispatch</p>}
      {dispatch === null && (
        <>
          <p className="muted">No dispatch yet</p>
          <p className="muted">Choose N above and start a dispatch.</p>
        </>
      )}
      {dispatch && (
        <>
          <dl className="run-meta">
            <dt>Status</dt>
            <dd>
              <span className={`chip chip-run-${dispatch.status}`}>
                {RUN_STATUS_LABELS[dispatch.status]}
              </span>
            </dd>
            <dt>At once</dt>
            <dd>{dispatch.n} claim agents</dd>
            <dt>Started</dt>
            <dd className="mono">{dispatch.started_at}</dd>
            <dt>Model cost</dt>
            <dd className="money">{modelCost(dispatch.model_cost)}</dd>
            <dt>Work time</dt>
            <dd className="mono">{duration(dispatch.work_time)}</dd>
            <dt>Elapsed</dt>
            <dd className="mono">{duration(dispatch.elapsed)}</dd>
          </dl>
          {dispatch.claims.length === 0 ? (
            <p className="muted">No claims chosen yet</p>
          ) : (
            <table className="dispatch-claims">
              <thead>
                <tr>
                  <th>Claim</th>
                  <th>Type</th>
                  <th>Summary</th>
                  <th>Status</th>
                  <th>Decision</th>
                  <th className="right">Payout (USD)</th>
                </tr>
              </thead>
              <tbody>
                {dispatch.claims.map((claim) => (
                  <tr key={claim.claim_id}>
                    <td className="mono">
                      <a href={`#/claims/${claim.claim_id}`}>
                        {claim.claim_id}
                      </a>
                    </td>
                    <td>{label(claim.claim_type)}</td>
                    <td>{claim.summary}</td>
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
          )}
          {dispatch.summary && <Summary summary={dispatch.summary} />}
        </>
      )}
    </section>
  );
}
