import { useState } from "react";
import {
  api,
  type ProposalDecision,
  type ProposalKind,
  type Round,
} from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { modelCost } from "./format";
import { useData } from "./hooks";
import { PageHeader } from "./PageHeader";
import {
  ProposalPanel,
  RecipeVersionList,
  RoundStage,
  RoundsList,
} from "./ImprovementParts";
import { useHandler } from "./session";
import { VersionChart } from "./VersionChart";

interface PendingDecision {
  roundId: string;
  kind: ProposalKind;
  decision: ProposalDecision;
  reason: string;
}

function StartRoundPanel({
  handlerName,
  canAct,
  busy,
  openRoundId,
  onStart,
}: Readonly<{
  handlerName: string;
  canAct: boolean;
  busy: boolean;
  openRoundId: string | undefined;
  onStart: () => void;
}>) {
  return (
    <section className="panel" aria-label="Start a round">
      <h2>Start a round</h2>
      {!canAct && (
        <p className="notice">
          {handlerName} cannot start or stop a round. Only a handler who can
          sign off payouts over the limit can.
        </p>
      )}
      {openRoundId !== undefined && (
        <p className="muted">
          A round is already open ({openRoundId}). Wait for it to finish or stop
          it first.
        </p>
      )}
      {canAct && (
        <button
          type="button"
          disabled={busy || openRoundId !== undefined}
          onClick={onStart}
        >
          Start round
        </button>
      )}
    </section>
  );
}

function OpenRoundPanel({
  round,
  canAct,
  busy,
  onStop,
  onDecision,
}: Readonly<{
  round: Round;
  canAct: boolean;
  busy: boolean;
  onStop: (roundId: string) => void;
  onDecision: (
    kind: ProposalKind,
    decision: ProposalDecision,
    reason: string,
  ) => void;
}>) {
  return (
    <section className="panel" aria-label="Open round">
      <div className="version-head">
        <h2>Open round</h2>
        <span className="mono">{round.round_id}</span>
      </div>
      <RoundStage round={round} />
      <p className="muted">
        Cost so far: <span className="money">{modelCost(round.cost)}</span>
      </p>
      {round.stage === "first_evaluations" && (
        <p>
          First evaluations: {round.first_evaluations_done} of{" "}
          {round.first_evaluations_total} (remaining:{" "}
          {round.first_evaluations_remaining.join(", ") || "none"})
        </p>
      )}
      {round.stage === "evaluations" && (
        <p>
          Evaluations: {round.evaluations_done} of {round.evaluations_total},
          version {round.tried_version}
        </p>
      )}
      {canAct && (
        <button
          type="button"
          className="secondary"
          disabled={busy}
          onClick={() => {
            onStop(round.round_id);
          }}
        >
          Stop round
        </button>
      )}
      {round.proposal && (
        <ProposalPanel
          proposal={round.proposal}
          busy={busy}
          onDecision={onDecision}
        />
      )}
    </section>
  );
}

export function Improvement() {
  const handler = useHandler();
  const {
    data: rounds,
    error,
    reload: reloadRounds,
  } = useData(api.listRounds, 2000);
  const { data: recipes, reload: reloadRecipes } = useData(
    api.listRecipes,
    5000,
  );
  const { data: versions, reload: reloadVersions } = useData(
    api.listConfigVersions,
    3000,
  );
  const [actionError, setActionError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<PendingDecision>();

  const reloadAll = () => {
    reloadRounds();
    reloadRecipes();
    reloadVersions();
  };

  if (error) {
    return (
      <>
        <PageHeader
          title="Improvement"
          description="Start a round so the improver can propose and test changes to the claim agent. Every change waits for your approval."
        />
        <p className="alert">{error}</p>
        <button type="button" onClick={reloadRounds}>
          Try again
        </button>
      </>
    );
  }
  if (!rounds) {
    return (
      <>
        <PageHeader
          title="Improvement"
          description="Start a round so the improver can propose and test changes to the claim agent. Every change waits for your approval."
        />
        <p className="muted">Loading rounds and results</p>
      </>
    );
  }

  const openRound = rounds.find((round) => round.status === "open");
  const canAct = handler.can_approve_over_limit;
  const runAction = (action: () => Promise<unknown>) => {
    setActionError(undefined);
    setBusy(true);
    action()
      .then(reloadAll)
      .catch((reason: unknown) => {
        setActionError(String(reason));
      })
      .finally(() => {
        setBusy(false);
      });
  };
  const requestDecision = (
    kind: ProposalKind,
    decision: ProposalDecision,
    reason: string,
  ) => {
    if (!openRound) return;
    setActionError(undefined);
    setPending({ roundId: openRound.round_id, kind, decision, reason });
  };
  const confirmDecision = () => {
    if (!pending) return;
    setBusy(true);
    api
      .decideProposal(
        pending.roundId,
        pending.kind,
        pending.decision,
        pending.reason,
      )
      .then(() => {
        setPending(undefined);
        reloadAll();
      })
      .catch((reason: unknown) => {
        setPending(undefined);
        setActionError(String(reason));
      })
      .finally(() => {
        setBusy(false);
      });
  };

  return (
    <>
      <PageHeader
        title="Improvement"
        description="Start a round so the improver can propose and test changes to the claim agent. Every change waits for your approval."
      />
      {actionError && <p className="alert">{actionError}</p>}
      <StartRoundPanel
        handlerName={handler.name}
        canAct={canAct}
        busy={busy}
        openRoundId={openRound?.round_id}
        onStart={() => {
          runAction(api.startRound);
        }}
      />
      {openRound && (
        <OpenRoundPanel
          round={openRound}
          canAct={canAct}
          busy={busy}
          onStop={(roundId) => {
            runAction(() => api.stopRound(roundId));
          }}
          onDecision={requestDecision}
        />
      )}
      <section className="panel" aria-label="Version chart">
        <h2>Held-out scores by version</h2>
        <VersionChart versions={versions ?? []} />
      </section>
      <section className="panel" aria-label="Rounds">
        <h2>Rounds</h2>
        <RoundsList rounds={rounds} />
      </section>
      <section className="panel" aria-label="Recipe versions">
        <h2>Recipe versions</h2>
        {!recipes ? (
          <p className="muted">Loading recipe versions</p>
        ) : (
          <RecipeVersionList recipes={recipes} />
        )}
      </section>
      {pending && (
        <ConfirmDialog
          title={
            pending.decision === "approve"
              ? `Approve this ${pending.kind}?`
              : `Reject this ${pending.kind}?`
          }
          message={
            pending.decision === "approve"
              ? "The proposal takes effect when the improver continues."
              : `Reject the ${pending.kind} with this reason: "${pending.reason}".`
          }
          confirmLabel={
            pending.decision === "approve"
              ? "Approve proposal"
              : "Reject proposal"
          }
          busy={busy}
          onConfirm={confirmDecision}
          onCancel={() => {
            setPending(undefined);
          }}
        />
      )}
    </>
  );
}
