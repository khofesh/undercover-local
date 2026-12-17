function lineKind(line: string): string {
  if (line.startsWith("+")) return "add";
  if (line.startsWith("-")) return "remove";
  if (line.startsWith("@@")) return "hunk";
  return "context";
}

export function DiffLines({
  lines,
  label = "Diff",
}: Readonly<{ lines: string[]; label?: string }>) {
  if (lines.length === 0) {
    return <p className="muted">No line changes.</p>;
  }
  return (
    <pre className="diff" aria-label={label}>
      {lines.map((line, index) => (
        <span key={index} className={`diff-${lineKind(line)}`}>
          {line || " "}
          {"\n"}
        </span>
      ))}
    </pre>
  );
}
