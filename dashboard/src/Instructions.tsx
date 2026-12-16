import { api } from "./api";
import { useData } from "./hooks";

export function Instructions() {
  const { data, error } = useData(api.getInstructions);

  if (error) return <p className="alert">{error}</p>;
  return (
    <section className="panel">
      <h2>The agent&apos;s instructions</h2>
      <p className="muted">
        Read only. These are the instructions the UnderCover Agent works from.
      </p>
      <h3>Running the queue</h3>
      <pre className="instructions" aria-label="Queue instructions">
        {data?.queue ?? "Loading"}
      </pre>
      <h3>Working a claim</h3>
      <pre className="instructions" aria-label="Claim instructions">
        {data?.claim ?? "Loading"}
      </pre>
    </section>
  );
}
