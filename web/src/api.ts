export type Status =
  | "investigating"
  | "waiting for approval"
  | "approved"
  | "rejected"
  | "repaired"
  | "not repaired"
  | "healthy"
  | "unknown"
  | "needs a person";

export interface IncidentRow {
  id: string;
  alert: string;
  status: Status;
  opened_at: string;
  working: boolean;
}

export interface Look {
  result: string;
  tool: string;
  arguments: Record<string, string | number | boolean | null>;
  parts: { text: string; proof: boolean }[];
}

export type Step = Look | { refused: string };

export interface Change {
  id: string;
  service: string;
  what: string;
  before: string;
  after: string;
}

export interface Incident extends IncidentRow {
  problem: string | null;
  steps: Step[];
  diagnosis: {
    outcome: "fault" | "healthy" | "unknown";
    service: string | null;
    cause: string | null;
    explanation: string;
    evidence: { result: string; quote: string }[];
  } | null;
  change: Change | null;
  note: string | null;
  tool_calls: number;
  requests: number;
  tokens: number;
}

interface Answer {
  right: boolean;
  outcome: "fault" | "healthy" | "unknown";
  service: string | null;
  cause: string | null;
}

export interface EvaluationResult {
  model: string;
  lines: { name: string; agent: string; one_question: string }[];
  cases: {
    name: string;
    service: string | null;
    cause: string | null;
    agent: Answer;
    one_question: Answer;
  }[];
}

async function send<T>(path: string, body?: unknown): Promise<T> {
  let answer: Response;
  try {
    answer = await fetch(`/api${path}`, body === undefined ? undefined : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error("The agent's program does not answer. Start it with: uv run python -m oncall.api");
  }
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : `Error ${answer.status}`);
  }
  return data as T;
}

export const api = {
  evaluation: () => send<EvaluationResult | null>("/evaluation"),
  list: () => send<IncidentRow[]>("/incidents"),
  get: (id: string) => send<Incident>(`/incidents/${id}`),
  open: (alert: string) => send<{ id: string }>("/incidents", { alert }),
  goOn: (id: string) => send(`/incidents/${id}/continue`, {}),
  decide: (id: string, decision: "approve" | "reject", changeId: string) =>
    send(`/incidents/${id}/decision`, { decision, change_id: changeId }),
};
