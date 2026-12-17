import { useState } from "react";
import {
  api,
  type Evaluation,
  type EvaluationMeasures,
  type SetName,
} from "./api";
import {
  RUN_STATUS_LABELS,
  SET_LABELS,
  duration,
  grade,
  modelCost,
  money,
  percent,
} from "./format";
import { useData } from "./hooks";
import { PageHeader } from "./PageHeader";

const AGENT_COUNTS = Array.from({ length: 25 }, (_, index) => index + 1);

function measureCells(measures: EvaluationMeasures) {
  return [
    percent(measures.decision_accuracy),
    percent(measures.accuracy),
    grade(measures.grade),
    money(measures.cost_of_mistakes),
    percent(measures.straight_through),
    modelCost(measures.model_cost_per_claim),
    duration(measures.time_per_claim),
    duration(measures.run_time),
  ];
}

function EvaluationRow({ evaluation }: Readonly<{ evaluation: Evaluation }>) {
  const cells = measureCells(evaluation.measures);
  return (
    <tr>
      <td className="mono">
        <a href={`#/scoreboard/${evaluation.evaluation_id}`}>
          {evaluation.evaluation_id}
        </a>
      </td>
      <td>
        <span className={`chip chip-run-${evaluation.status}`}>
          {RUN_STATUS_LABELS[evaluation.status]}
        </span>
      </td>
      <td>
        {SET_LABELS[evaluation.set_name]}
        {evaluation.tiny ? " (tiny)" : ""}
      </td>
      <td className="right mono">{evaluation.n}</td>
      <td className="mono">{evaluation.model}</td>
      <td>{evaluation.reasoning_effort}</td>
      {cells.map((value, index) => (
        <td key={index} className="right money">
          {value}
        </td>
      ))}
    </tr>
  );
}

export function Scoreboard() {
  const {
    data: evaluations,
    error,
    reload,
  } = useData(api.listEvaluations, 3000);
  const [n, setN] = useState(3);
  const [setName, setSetName] = useState<SetName>("evaluation");
  const [tiny, setTiny] = useState(false);
  const [startError, setStartError] = useState<string>();

  const startEvaluation = () => {
    setStartError(undefined);
    api
      .startEvaluation(n, setName, tiny)
      .then(reload)
      .catch((reason: unknown) => {
        setStartError(String(reason));
      });
  };

  return (
    <>
      <PageHeader
        title="Scoreboard"
        description="Evaluate the claim agent on the evaluation and held-out sets and compare the measures."
      />
      <section className="panel" aria-label="Start an evaluation">
        <h2>Start an evaluation</h2>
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
          <label>
            Evaluation set{" "}
            <select
              aria-label="Evaluation set"
              value={setName}
              onChange={(event) => {
                setSetName(event.target.value as SetName);
              }}
            >
              <option value="evaluation">Evaluation</option>
              <option value="held_out">Held-out</option>
            </select>
          </label>
          <label>
            Claims to work{" "}
            <select
              aria-label="Claims to work"
              value={tiny ? "tiny" : "whole"}
              onChange={(event) => {
                setTiny(event.target.value === "tiny");
              }}
            >
              <option value="whole">Whole set</option>
              <option value="tiny">Five tiny claims</option>
            </select>
          </label>
          <button type="button" onClick={startEvaluation}>
            Start evaluation
          </button>
        </div>
        {startError && <p className="alert">{startError}</p>}
      </section>
      {error && (
        <>
          <p className="alert">{error}</p>
          <button type="button" onClick={reload}>
            Try again
          </button>
        </>
      )}
      <section className="panel" aria-label="Evaluations">
        <h2>Evaluations</h2>
        {!evaluations && !error && <p className="muted">Loading evaluations</p>}
        {evaluations?.length === 0 && (
          <>
            <p className="muted">No evaluations yet</p>
            <p className="muted">
              Start an evaluation above to see its measures here.
            </p>
          </>
        )}
        {evaluations && evaluations.length > 0 && (
          <table>
            <thead>
              <tr>
                <th>Evaluation</th>
                <th>Status</th>
                <th>Set</th>
                <th className="right">N</th>
                <th>Model</th>
                <th>Effort</th>
                <th className="right">Decision accuracy (%)</th>
                <th className="right">Accuracy (%)</th>
                <th className="right">Grade (0-3)</th>
                <th className="right">Cost of mistakes (USD)</th>
                <th className="right">Straight through (%)</th>
                <th className="right">Cost per claim (USD)</th>
                <th className="right">Time per claim</th>
                <th className="right">Run time</th>
              </tr>
            </thead>
            <tbody>
              {evaluations.map((evaluation) => (
                <EvaluationRow
                  key={evaluation.evaluation_id}
                  evaluation={evaluation}
                />
              ))}
            </tbody>
          </table>
        )}
      </section>
    </>
  );
}
