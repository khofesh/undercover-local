import type { Run, TodoStatus } from "./api";

const TODO_LABELS: Record<TodoStatus, string> = {
  pending: "To do",
  in_progress: "In progress",
  done: "Done",
  handler: "Left for a handler",
};

export function RunPanel({ run }: Readonly<{ run: Run | null | undefined }>) {
  return (
    <section className="panel" aria-label="Current run">
      <h2>Current run</h2>
      {run === undefined && <p className="muted">Loading the run</p>}
      {run === null && <p className="muted">No run yet</p>}
      {run && (
        <>
          <dl className="run-meta">
            <dt>Started</dt>
            <dd className="mono">{run.started_at}</dd>
            <dt>Cap</dt>
            <dd>{run.limit} claims</dd>
          </dl>
          {run.todos.length === 0 ? (
            <p className="muted">No to-dos yet</p>
          ) : (
            <ul className="todos" aria-label="Run to-dos">
              {run.todos.map((todo, index) => (
                <li key={`${String(index)}-${todo.task}`}>
                  <span className={`chip chip-todo-${todo.status}`}>
                    {TODO_LABELS[todo.status]}
                  </span>
                  <span>{todo.task}</span>
                </li>
              ))}
            </ul>
          )}
          {run.summary && (
            <div className="run-summary">
              <h3>Summary</h3>
              <p>{run.summary}</p>
            </div>
          )}
        </>
      )}
    </section>
  );
}
