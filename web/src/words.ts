import type { Look, Status } from "./api";

export const STATUS: Record<Status, string> = {
  investigating: "Not finished",
  "waiting for approval": "Needs your decision",
  approved: "Approved",
  rejected: "Rejected",
  repaired: "Repaired",
  "not repaired": "Not repaired",
  healthy: "Shop is healthy",
  unknown: "Cause not found",
  "needs a person": "Needs a person",
};

const METRICS: Record<string, string> = {
  error_share: "the share of failed requests",
  response_time_p95: "response times",
  requests_per_second: "the number of requests",
  memory: "memory use",
  cpu: "CPU use",
};

/** What the agent did, in plain words. */
export function describe({ tool, arguments: a }: Look): string {
  const service = a.service ? ` of ${a.service}` : "";
  const time = a.minutes ? `, last ${a.minutes} minutes` : "";
  switch (tool) {
    case "list_services":
      return "Looked at all services";
    case "get_service_details":
      return `Read the settings${service}`;
    case "get_events":
      return `Read the Kubernetes events${service}${time}`;
    case "get_logs":
      return `Read the logs${service}${a.before_restart ? " from before the restart" : ""}`;
    case "get_metrics":
      return `Measured ${METRICS[String(a.metric)] ?? a.metric}${service}${time}`;
    case "get_traces":
      return `Followed ${a.kind ?? ""} requests${a.service ? ` through ${a.service}` : ""}${time}`;
    case "search_guides":
      return `Searched the repair guides for “${a.question}”`;
    default:
      return `Tried to use ${tool}`;
  }
}

export const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);

/** memory_limit_too_low becomes "Memory limit too low", cpu becomes CPU. Not for names of settings. */
export const plain = (name: string) =>
  capital(name.replaceAll("_", " ")).replace(/\bcpu\b/i, "CPU");

export const when = (time: string) =>
  new Date(time).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
