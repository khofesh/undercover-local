import { useCallback, useState } from "react";
import { api, type Claim } from "./api";
import {
  DecisionPanel,
  Details,
  HistoryPanel,
  PolicyPanel,
  SectionsPanel,
  StepsPanel,
} from "./ClaimPanels";
import { useData } from "./hooks";
import { StatusChip } from "./StatusChip";

function changing(claim: Claim): boolean {
  const unpaid =
    claim.status === "decided" &&
    claim.decision?.decision === "approve" &&
    !claim.payment;
  return claim.status === "waiting" || claim.status === "in_progress" || unpaid;
}

export function ClaimView({ claimId }: Readonly<{ claimId: string }>) {
  const load = useCallback(() => api.getClaim(claimId), [claimId]);
  const [live, setLive] = useState(true);
  const { data: claim, error, reload } = useData(load, live ? 1000 : null);
  const [runError, setRunError] = useState<string>();

  if (claim && live !== changing(claim)) {
    setLive(changing(claim));
  }

  if (error) {
    return (
      <>
        <div className="claim-head page-head">
          <h1 className="mono">{claimId}</h1>
        </div>
        <p className="alert">{error}</p>
        <button type="button" onClick={reload}>
          Try again
        </button>
      </>
    );
  }
  if (!claim) {
    return (
      <>
        <div className="claim-head page-head">
          <h1 className="mono">{claimId}</h1>
        </div>
        <p className="muted">Loading the claim</p>
      </>
    );
  }

  const runAgent = () => {
    setRunError(undefined);
    api
      .runAgent(claimId)
      .then(reload)
      .catch((reason: unknown) => {
        setRunError(String(reason));
      });
  };

  return (
    <>
      <div className="claim-head page-head">
        <div>
          <h1 className="mono">{claim.claim_id}</h1>
          <p className="muted">
            The claim, the agent&apos;s decision and its work.
          </p>
        </div>
        <StatusChip status={claim.status} />
        <span>{claim.summary}</span>
        <div className="actions">
          {claim.status === "waiting" && !claim.evaluation_id && (
            <button type="button" onClick={runAgent}>
              Run the agent
            </button>
          )}
        </div>
      </div>
      {claim.evaluation_id && (
        <p className="notice evaluation-link">
          Evaluation copy of{" "}
          <span className="mono">{claim.original_claim_id}</span>.{" "}
          <a href={`#/scoreboard/${claim.evaluation_id}`}>View evaluation</a>
        </p>
      )}
      {runError && <p className="alert">{runError}</p>}
      <div className="columns">
        <div>
          <Details claim={claim} />
        </div>
        <div>
          <DecisionPanel claim={claim} onChange={reload} />
          <SectionsPanel claim={claim} />
          <StepsPanel claim={claim} />
          <PolicyPanel policyId={claim.policy_id} />
          <HistoryPanel customerId={claim.customer_id} />
        </div>
      </div>
    </>
  );
}
