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
      <pre className="instructions" aria-label="Agent instructions">
        {data?.text ?? "Loading"}
      </pre>
    </section>
  );
}
