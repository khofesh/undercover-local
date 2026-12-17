import { api, type ConfigDiff, type ConfigVersion } from "./api";
import { DiffLines } from "./Diff";
import { label, percent } from "./format";
import { useData } from "./hooks";
import { PageHeader } from "./PageHeader";

function scoreValue(name: string, value: number | null): string {
  if (value === null) return "Not graded";
  if (name === "cost_per_claim") return `$${value.toFixed(4)}`;
  if (name === "seconds_per_claim") return `${value.toFixed(1)}s`;
  if (name === "cost_of_mistakes") return `$${value.toFixed(2)}`;
  if (name === "grade") return value.toFixed(2);
  return percent(value);
}

function HeldOutScores({
  scores,
}: Readonly<{ scores: Record<string, number | null> | null }>) {
  if (!scores || Object.keys(scores).length === 0) {
    return <p className="muted">No held-out scores yet.</p>;
  }
  return (
    <dl className="scores">
      {Object.entries(scores).map(([name, value]) => (
        <div key={name}>
          <dt>{label(name)}</dt>
          <dd className="mono">{scoreValue(name, value)}</dd>
        </div>
      ))}
    </dl>
  );
}

function ModelChange({ diff }: Readonly<{ diff: ConfigDiff }>) {
  if (diff.model_before === null && diff.reasoning_effort_before === null) {
    return null;
  }
  return (
    <div className="model-change">
      <p>
        Model: <span className="mono">{diff.model_before}</span> to{" "}
        <span className="mono">{diff.model_after}</span>
      </p>
      <p>
        Reasoning effort:{" "}
        <span className="mono">{diff.reasoning_effort_before}</span> to{" "}
        <span className="mono">{diff.reasoning_effort_after}</span>
      </p>
    </div>
  );
}

function VersionCard({ version }: Readonly<{ version: ConfigVersion }>) {
  return (
    <article
      className="version-card"
      aria-label={`Version ${String(version.version)}`}
    >
      <div className="version-head">
        <h3>Version {version.version}</h3>
        {version.current && <span className="chip chip-decided">Current</span>}
      </div>
      <dl>
        <dt>Model</dt>
        <dd className="mono">{version.model}</dd>
        <dt>Reasoning effort</dt>
        <dd>{version.reasoning_effort}</dd>
        <dt>Reason</dt>
        <dd>{version.reason}</dd>
        <dt>Proposed by</dt>
        <dd>
          {version.proposed_by} on{" "}
          <span className="mono">{version.created_at}</span>
        </dd>
        <dt>Approved by</dt>
        <dd>
          {version.approved_by} on{" "}
          <span className="mono">{version.approved_at}</span>
        </dd>
      </dl>
      <h4>Held-out scores</h4>
      <HeldOutScores scores={version.held_out_scores} />
      <h4>
        Changes from{" "}
        {version.version === 1
          ? "the initial version"
          : `version ${String(version.version - 1)}`}
      </h4>
      {version.version === 1 ? (
        <p className="muted">The initial configuration.</p>
      ) : (
        <>
          <ModelChange diff={version.diff} />
          <DiffLines
            lines={version.diff.instructions}
            label={`Version ${String(version.version)} diff`}
          />
        </>
      )}
    </article>
  );
}

export function Configuration() {
  const { data: versions, error, reload } = useData(api.listConfigVersions);

  if (error) {
    return (
      <>
        <PageHeader
          title="Configuration"
          description="The instructions, model and reasoning effort the claim agent works from, in versions."
        />
        <p className="alert">{error}</p>
        <button type="button" onClick={reload}>
          Try again
        </button>
      </>
    );
  }
  if (!versions) {
    return (
      <>
        <PageHeader
          title="Configuration"
          description="The instructions, model and reasoning effort the claim agent works from, in versions."
        />
        <p className="muted">Loading the configuration</p>
      </>
    );
  }
  const current = versions.find((version) => version.current) ?? versions.at(0);
  return (
    <>
      <PageHeader
        title="Configuration"
        description="The instructions, model and reasoning effort the claim agent works from, in versions."
      />
      {!current ? (
        <p className="muted">No configuration versions yet.</p>
      ) : (
        <section className="panel" aria-label="Current version">
          <div className="version-head">
            <h2>Current version: version {current.version}</h2>
          </div>
          <p className="muted">
            Model <span className="mono">{current.model}</span> at{" "}
            {current.reasoning_effort} reasoning effort.
          </p>
          <pre className="instructions" aria-label="Claim instructions">
            {current.instructions}
          </pre>
        </section>
      )}
      <section className="panel" aria-label="Versions">
        <h2>All versions</h2>
        {versions.length === 0 && <p className="muted">No versions yet.</p>}
        {versions.map((version) => (
          <VersionCard key={version.version} version={version} />
        ))}
      </section>
    </>
  );
}
