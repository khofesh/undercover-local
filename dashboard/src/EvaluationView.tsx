import { useCallback } from "react";
import { api, type EvaluationClaim } from "./api";
import {
  DECISION_LABELS,
  RUN_STATUS_LABELS,
  SET_LABELS,
  duration,
  grade,
  modelCost,
  money,
  percent,
  yesNo,
} from "./format";
import { useData } from "./hooks";
import { PageHeader } from "./PageHeader";

function ClaimRow({ claim }: Readonly<{ claim: EvaluationClaim }>) {
  return (
    <tr className={claim.right ? "" : "miss-row"}>
      <td className="mono">
        <a href={`#/claims/${claim.claim_id}`}>{claim.claim_id}</a>
        <span className="original-claim">{claim.original_claim_id}</span>
      </td>
      <td>
        <span className={`decision-${claim.handler_decision}`}>
          {DECISION_LABELS[claim.handler_decision]}
        </span>
      </td>
      <td className="right money">{money(claim.handler_payout)}</td>
      <td>
        {claim.agent_decision ? (
          <span className={`decision-${claim.agent_decision}`}>
            {DECISION_LABELS[claim.agent_decision]}
          </span>
        ) : (
          <span className="muted">Not decided</span>
        )}
      </td>
      <td className="right money">
        {claim.agent_payout === null ? "" : money(claim.agent_payout)}
      </td>
      <td className="reason">{claim.agent_reason ?? ""}</td>
      <td>
        {claim.graded ? (
          <span>
            <strong>{claim.letter}</strong> {grade(claim.grade)}
          </span>
        ) : (
          <span className="muted">Not graded</span>
        )}
      </td>
      <td>{yesNo(claim.same_grounds)}</td>
      <td>{yesNo(claim.same_section)}</td>
      <td className="right money">{modelCost(claim.cost)}</td>
      <td className="right mono">{duration(claim.seconds)}</td>
      <td>
        {claim.right ? (
          <span className="right-chip">Right</span>
        ) : (
          <span className="miss-chip">Miss</span>
        )}
      </td>
    </tr>
  );
}

export function EvaluationView({
  evaluationId,
}: Readonly<{ evaluationId: string }>) {
  const load = useCallback(
    () => api.getEvaluation(evaluationId),
    [evaluationId],
  );
  const { data: evaluation, error, reload } = useData(load, 3000);

  if (error) {
    return (
      <>
        <PageHeader
          title="Evaluation"
          description="The measures and each claim's result for one evaluation run."
        />
        <p className="alert">{error}</p>
        <button type="button" onClick={reload}>
          Try again
        </button>
      </>
    );
  }
  if (!evaluation) {
    return (
      <>
        <PageHeader
          title="Evaluation"
          description="The measures and each claim's result for one evaluation run."
        />
        <p className="muted">Loading the evaluation</p>
      </>
    );
  }

  const { measures } = evaluation;
  return (
    <>
      <p>
        <a href="#/scoreboard">Back to the scoreboard</a>
      </p>
      <PageHeader
        title="Evaluation"
        description="The measures and each claim's result for one evaluation run."
      />
      <div className="claim-head">
        <span className="mono">{evaluation.evaluation_id}</span>
        <span className={`chip chip-run-${evaluation.status}`}>
          {RUN_STATUS_LABELS[evaluation.status]}
        </span>
      </div>
      <section className="panel" aria-label="Evaluation details">
        <h2>Details</h2>
        <dl>
          <dt>Set</dt>
          <dd>
            {SET_LABELS[evaluation.set_name]}
            {evaluation.tiny ? " (tiny)" : ""}
          </dd>
          <dt>At once</dt>
          <dd>{evaluation.n} claim agents</dd>
          <dt>Model</dt>
          <dd className="mono">{evaluation.model}</dd>
          <dt>Effort</dt>
          <dd>{evaluation.reasoning_effort}</dd>
          <dt>Started</dt>
          <dd className="mono">{evaluation.started_at}</dd>
          <dt>Finished</dt>
          <dd className="mono">{evaluation.finished_at ?? "Not yet"}</dd>
          <dt>Decision accuracy</dt>
          <dd>{percent(measures.decision_accuracy)}</dd>
          <dt>Accuracy</dt>
          <dd>{percent(measures.accuracy)}</dd>
          <dt>Average grade</dt>
          <dd>{grade(measures.grade)}</dd>
          <dt>Cost of mistakes</dt>
          <dd className="money">{money(measures.cost_of_mistakes)}</dd>
          <dt>Straight through</dt>
          <dd>{percent(measures.straight_through)}</dd>
          <dt>Model cost per claim</dt>
          <dd className="money">{modelCost(measures.model_cost_per_claim)}</dd>
          <dt>Judge cost</dt>
          <dd className="money">{modelCost(evaluation.judge_cost)}</dd>
          <dt>Time per claim</dt>
          <dd className="mono">{duration(measures.time_per_claim)}</dd>
          <dt>Run time</dt>
          <dd className="mono">{duration(measures.run_time)}</dd>
        </dl>
      </section>
      <section className="panel" aria-label="Evaluation claims">
        <h2>Claims</h2>
        <table className="evaluation-claims">
          <thead>
            <tr>
              <th>Claim</th>
              <th>Handler</th>
              <th className="right">Handler payout (USD)</th>
              <th>Agent</th>
              <th className="right">Agent payout (USD)</th>
              <th>Reason</th>
              <th>Grade</th>
              <th>Same grounds</th>
              <th>Same section</th>
              <th className="right">Cost (USD)</th>
              <th className="right">Time</th>
              <th>Result</th>
            </tr>
          </thead>
          <tbody>
            {evaluation.claims.map((claim) => (
              <ClaimRow key={claim.claim_id} claim={claim} />
            ))}
          </tbody>
        </table>
      </section>
    </>
  );
}
