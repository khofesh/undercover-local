import { useState } from "react";
import type {
  ProposalDecision,
  ProposalKind,
  RecipeVersion,
  Round,
  RoundProposal,
  RoundSettings,
  RoundStatus,
} from "./api";
import { DiffLines } from "./Diff";
import { duration, label, modelCost, money, percent } from "./format";
import { useHandler } from "./session";

const STATUS_LABELS: Record<RoundStatus, string> = {
  open: "Open",
  finished: "Finished",
  stopped: "Stopped",
};

function statusClass(status: Round["status"]): string {
  if (status === "open") return "chip-run-running";
  if (status === "finished") return "chip-run-finished";
  return "chip-run-stopped";
}

export function RoundStage({ round }: Readonly<{ round: Round }>) {
  let stageText = label(round.stage);
  if (round.stage === "first_evaluations") {
    stageText = `First evaluations ${String(round.first_evaluations_done)} of ${String(round.first_evaluations_total)}`;
  } else if (round.stage === "evaluations") {
    stageText = `Evaluations ${String(round.evaluations_done)} of ${String(round.evaluations_total)}`;
  } else if (round.stage === "improver_working") {
    stageText = "Improver working";
  } else if (round.stage === "change_waiting") {
    stageText = "Change waiting for approval";
  } else if (round.stage === "verdict") {
    stageText = "Verdict recorded";
  } else if (round.stage === "recipe_waiting") {
    stageText = "Recipe waiting for approval";
  } else if (round.stage === "finished") {
    stageText = "Finished";
  } else if (round.stage === "stopped") {
    stageText = "Stopped";
  }
  return (
    <div className="stage-row">
      <span className={`chip ${statusClass(round.status)}`}>
        {STATUS_LABELS[round.status]}
      </span>
      <span className="stage-text">{stageText}</span>
    </div>
  );
}

function scoreValue(name: string, value: number | null): string {
  if (value === null) return "Not recorded";
  if (name === "cost_per_claim") return modelCost(value);
  if (name === "seconds_per_claim") return duration(value);
  if (name === "cost_of_mistakes") return money(value);
  if (name === "grade") return value.toFixed(2);
  return percent(value);
}

export function ScoresSummary({
  scores,
  labelText,
}: Readonly<{
  scores: Record<string, number | null> | null;
  labelText: string;
}>) {
  if (!scores || Object.keys(scores).length === 0) {
    return (
      <p className="muted" aria-label={labelText}>
        {labelText}: not recorded
      </p>
    );
  }
  return (
    <div className="score-summary" aria-label={labelText}>
      <strong>{labelText}</strong>
      <span>
        {Object.entries(scores)
          .map(([name, value]) => `${label(name)} ${scoreValue(name, value)}`)
          .join(" · ")}
      </span>
    </div>
  );
}

function ProposalContent({ proposal }: Readonly<{ proposal: RoundProposal }>) {
  if (proposal.kind === "change") {
    return (
      <>
        <dl className="run-meta">
          <dt>Model</dt>
          <dd>
            <span className="mono">{proposal.model_before}</span> to{" "}
            <span className="mono">{proposal.model_after}</span>
          </dd>
          <dt>Reasoning effort</dt>
          <dd>
            {proposal.reasoning_effort_before} to{" "}
            {proposal.reasoning_effort_after}
          </dd>
        </dl>
        <DiffLines lines={proposal.instructions_diff} label="Change diff" />
      </>
    );
  }
  return <DiffLines lines={proposal.instructions_diff} label="Recipe diff" />;
}

export function ProposalPanel({
  proposal,
  busy,
  onDecision,
}: Readonly<{
  proposal: RoundProposal;
  busy: boolean;
  onDecision: (
    kind: ProposalKind,
    decision: ProposalDecision,
    reason: string,
  ) => void;
}>) {
  const handler = useHandler();
  const [rejectionReason, setRejectionReason] = useState("");
  const title =
    proposal.kind === "change"
      ? "Change waiting for approval"
      : "Recipe waiting for approval";
  return (
    <section className="panel proposal-panel" aria-label={title}>
      <h2>{title}</h2>
      <p className="quote">{proposal.reason}</p>
      <ProposalContent proposal={proposal} />
      {!handler.can_approve_over_limit ? (
        <p className="notice">
          {handler.name} cannot approve or reject proposals. Only a handler who
          can sign off payouts over the limit can.
        </p>
      ) : (
        <div className="proposal-actions">
          <label>
            Rejection reason
            <input
              type="text"
              aria-label="Rejection reason"
              value={rejectionReason}
              placeholder="Why this proposal should be rejected"
              onChange={(event) => {
                setRejectionReason(event.target.value);
              }}
            />
          </label>
          <div className="actions-row">
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                onDecision(proposal.kind, "approve", "");
              }}
            >
              Approve
            </button>
            <button
              type="button"
              className="secondary"
              disabled={busy || rejectionReason.trim() === ""}
              onClick={() => {
                onDecision(proposal.kind, "reject", rejectionReason.trim());
              }}
            >
              Reject
            </button>
          </div>
        </div>
      )}
    </section>
  );
}

function SettingsUsed({ settings }: Readonly<{ settings: RoundSettings }>) {
  return (
    <dl className="round-settings">
      <dt>Approval limit</dt>
      <dd className="money">{money(settings.approval_limit)}</dd>
      <dt>Objectives</dt>
      <dd>
        Accuracy at least {percent(settings.objectives.accuracy)}, grade at
        least {settings.objectives.grade.toFixed(2)}
      </dd>
      <dt>Noise</dt>
      <dd>
        Accuracy {settings.noise.accuracy}, grade {settings.noise.grade}, cost{" "}
        {settings.noise.cost_per_claim}, time {settings.noise.seconds_per_claim}
      </dd>
      <dt>Tolerance</dt>
      <dd>
        Accuracy {settings.tolerance.accuracy}, grade {settings.tolerance.grade}
        , cost {settings.tolerance.cost_per_claim}, time{" "}
        {settings.tolerance.seconds_per_claim}
      </dd>
      <dt>Spending limit</dt>
      <dd className="money">{modelCost(settings.spending_limit)}</dd>
      <dt>Claim agents at once</dt>
      <dd className="mono">{settings.evaluation_concurrency}</dd>
    </dl>
  );
}

function ApprovalsList({ round }: Readonly<{ round: Round }>) {
  if (round.approvals.length === 0) {
    return <p className="muted">No approvals or rejections.</p>;
  }
  return (
    <ul className="approval-list" aria-label="Approvals and rejections">
      {round.approvals.map((approval, index) => (
        <li key={`${approval.proposal_kind}-${String(index)}`}>
          <strong>{label(approval.decision)}</strong> {approval.proposal_kind}{" "}
          by {approval.handler_name} on{" "}
          <span className="mono">{approval.decided_at}</span>
          {approval.reason ? `: ${approval.reason}` : ""}
        </li>
      ))}
    </ul>
  );
}

function verdictText(round: Round): string {
  if (round.verdict === "kept") return "Kept";
  if (round.verdict === "rolled_back") return "Rolled back";
  return "No verdict";
}

function verdictClass(round: Round): string {
  if (round.verdict === "kept") return "decision-approve";
  if (round.verdict === "rolled_back") return "decision-decline";
  return "muted";
}

export function RoundCard({ round }: Readonly<{ round: Round }>) {
  return (
    <article className="round-card" aria-label={`Round ${round.round_id}`}>
      <div className="version-head">
        <h3 className="mono">{round.round_id}</h3>
        <RoundStage round={round} />
      </div>
      <dl>
        <dt>Recipe version</dt>
        <dd>{round.recipe_version}</dd>
        <dt>Version tried</dt>
        <dd>
          {round.tried_version === null
            ? "No version tried"
            : `Version ${String(round.tried_version)}`}
        </dd>
        <dt>Reason</dt>
        <dd>{round.reason ?? "No reason recorded."}</dd>
        <dt>Verdict</dt>
        <dd>
          <span className={verdictClass(round)}>{verdictText(round)}</span>
          {round.why ? `: ${round.why}` : ""}
        </dd>
        <dt>Held-out before</dt>
        <dd>
          <ScoresSummary
            scores={round.held_out_before}
            labelText="Held-out before"
          />
        </dd>
        <dt>Held-out after</dt>
        <dd>
          <ScoresSummary
            scores={round.held_out_after}
            labelText="Held-out after"
          />
        </dd>
        <dt>Cost</dt>
        <dd className="money">{modelCost(round.cost)}</dd>
        <dt>Started by</dt>
        <dd>
          {round.started_by} on <span className="mono">{round.started_at}</span>
        </dd>
        <dt>Finished</dt>
        <dd className="mono">{round.finished_at ?? "Not yet"}</dd>
        <dt>Settings used</dt>
        <dd>
          <SettingsUsed settings={round.settings} />
        </dd>
        <dt>Approvals and rejections</dt>
        <dd>
          <ApprovalsList round={round} />
        </dd>
      </dl>
    </article>
  );
}

export function RoundsList({ rounds }: Readonly<{ rounds: Round[] }>) {
  if (rounds.length === 0) {
    return (
      <p className="muted">
        No rounds yet. Start a round to improve the claim agent.
      </p>
    );
  }
  return (
    <div className="round-list">
      {rounds.map((round) => (
        <RoundCard key={round.round_id} round={round} />
      ))}
    </div>
  );
}

export function RecipeVersionList({
  recipes,
}: Readonly<{ recipes: RecipeVersion[] }>) {
  if (recipes.length === 0) {
    return <p className="muted">No recipe versions yet.</p>;
  }
  return (
    <div className="round-list">
      {recipes.map((recipe) => (
        <article
          className="version-card"
          key={recipe.version}
          aria-label={`Recipe version ${String(recipe.version)}`}
        >
          <h3>Recipe version {recipe.version}</h3>
          <dl>
            <dt>Reason</dt>
            <dd>{recipe.reason}</dd>
            <dt>Proposed by</dt>
            <dd>
              {recipe.proposed_by} on{" "}
              <span className="mono">{recipe.created_at}</span>
            </dd>
            <dt>Approved by</dt>
            <dd>
              {recipe.approved_by} on{" "}
              <span className="mono">{recipe.approved_at}</span>
            </dd>
          </dl>
          <h4>
            {recipe.version === 1
              ? "The initial recipe"
              : `Changes from version ${String(recipe.version - 1)}`}
          </h4>
          {recipe.version === 1 ? (
            <p className="muted">The initial recipe.</p>
          ) : (
            <DiffLines
              lines={recipe.diff}
              label={`Recipe version ${String(recipe.version)} diff`}
            />
          )}
          <details>
            <summary>Recipe text</summary>
            <pre className="instructions">{recipe.recipe}</pre>
          </details>
        </article>
      ))}
    </div>
  );
}
