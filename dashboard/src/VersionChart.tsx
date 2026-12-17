import type { ConfigVersion } from "./api";

const WIDTH = 560;
const HEIGHT = 260;
const LEFT = 52;
const RIGHT = 24;
const TOP = 28;
const BOTTOM = 42;

function formatAccuracy(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

function formatGrade(value: number): string {
  return value.toFixed(2);
}

export function VersionChart({
  versions,
}: Readonly<{ versions: ConfigVersion[] }>) {
  const scored = versions
    .flatMap((version) => {
      const accuracy = version.held_out_scores?.accuracy;
      if (accuracy === null || accuracy === undefined) return [];
      const grade = version.held_out_scores?.grade;
      return [
        {
          version: version.version,
          accuracy,
          grade: grade ?? 0,
        },
      ];
    })
    .sort((a, b) => a.version - b.version);
  if (scored.length === 0) {
    return (
      <p className="muted">
        No held-out scores yet. Start a round to evaluate a version.
      </p>
    );
  }
  const plotWidth = WIDTH - LEFT - RIGHT;
  const plotHeight = HEIGHT - TOP - BOTTOM;
  const x = (index: number) =>
    scored.length === 1
      ? LEFT + plotWidth / 2
      : LEFT + (index * plotWidth) / (scored.length - 1);
  const accuracyY = (value: number) => TOP + (1 - value) * plotHeight;
  const gradeY = (value: number) => TOP + (1 - value / 3) * plotHeight;
  const accuracyPoints = scored
    .map(
      (row, index) =>
        `${x(index).toFixed(1)},${accuracyY(row.accuracy).toFixed(1)}`,
    )
    .join(" ");
  const gradePoints = scored
    .map(
      (row, index) => `${x(index).toFixed(1)},${gradeY(row.grade).toFixed(1)}`,
    )
    .join(" ");
  const gridLines = [0, 0.5, 1];
  return (
    <svg
      className="version-chart"
      viewBox={`0 0 ${String(WIDTH)} ${String(HEIGHT)}`}
      role="img"
      aria-label="Held-out accuracy and grade by version"
    >
      <title>Held-out accuracy and grade by version</title>
      {gridLines.map((fraction) => (
        <g key={fraction}>
          <line
            x1={LEFT}
            x2={WIDTH - RIGHT}
            y1={TOP + fraction * plotHeight}
            y2={TOP + fraction * plotHeight}
            className="chart-grid"
          />
          <text
            x={LEFT - 8}
            y={TOP + fraction * plotHeight + 4}
            textAnchor="end"
            className="chart-axis-label"
          >
            {`${String(Math.round((1 - fraction) * 100))}%`}
          </text>
        </g>
      ))}
      <text x={LEFT} y={18} className="chart-legend chart-legend-accuracy">
        Accuracy
      </text>
      <text x={LEFT + 82} y={18} className="chart-legend chart-legend-grade">
        Grade
      </text>
      <polyline points={accuracyPoints} className="chart-line-accuracy" />
      <polyline points={gradePoints} className="chart-line-grade" />
      {scored.map((row, index) => (
        <g key={row.version}>
          <circle
            cx={x(index)}
            cy={accuracyY(row.accuracy)}
            r={4}
            className="chart-point-accuracy"
          >
            <title>
              {`Version ${String(row.version)} accuracy ${formatAccuracy(row.accuracy)}`}
            </title>
          </circle>
          <circle
            cx={x(index)}
            cy={gradeY(row.grade)}
            r={4}
            className="chart-point-grade"
          >
            <title>
              {`Version ${String(row.version)} grade ${formatGrade(row.grade)}`}
            </title>
          </circle>
          <text
            x={x(index)}
            y={HEIGHT - 14}
            textAnchor="middle"
            className="chart-axis-label"
          >
            {`v${String(row.version)}`}
          </text>
        </g>
      ))}
    </svg>
  );
}
