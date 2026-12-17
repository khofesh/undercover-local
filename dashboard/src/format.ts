import type { DecisionKind, RunStatus, SetName, Status } from "./api";

const dollars = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
});

const modelDollars = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: 2,
  maximumFractionDigits: 4,
});

export function money(amount: number): string {
  return dollars.format(amount);
}

export function modelCost(amount: number): string {
  return modelDollars.format(amount);
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60)
    return `${String(minutes)}m ${String(Math.round(seconds % 60))}s`;
  const hours = Math.floor(minutes / 60);
  return `${String(hours)}h ${String(minutes % 60)}m`;
}

export function label(value: string): string {
  const words = value.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export const STATUS_LABELS: Record<Status, string> = {
  waiting: "Waiting",
  in_progress: "In progress",
  awaiting_signoff: "Waiting for sign-off",
  decided: "Decided",
};

export const DECISION_LABELS: Record<DecisionKind, string> = {
  approve: "Approved",
  decline: "Declined",
  refer: "Referred",
};

export const RUN_STATUS_LABELS: Record<RunStatus, string> = {
  running: "Running",
  finished: "Finished",
  stopped: "Stopped",
};

export function percent(value: number): string {
  return `${(value * 100).toFixed(1)}%`;
}

export function grade(value: number | null): string {
  return value === null ? "Not graded" : value.toFixed(2);
}

export function yesNo(probability: number | null): string {
  if (probability === null) return "—";
  return probability >= 0.5 ? "Yes" : "No";
}

export const SET_LABELS: Record<SetName, string> = {
  evaluation: "Evaluation",
  held_out: "Held-out",
};
