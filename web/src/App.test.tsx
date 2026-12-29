import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { EvaluationResult, Incident } from "./api";
import { App } from "./App";

const incident: Incident = {
  id: "inc-1",
  alert: "Nobody can buy",
  status: "waiting for approval",
  opened_at: "2026-12-29T17:00:00Z",
  working: false,
  problem: null,
  steps: [
    {
      result: "E4",
      tool: "get_logs",
      arguments: { service: "orders" },
      parts: [
        { text: "before ", proof: false },
        { text: "OOMKilled", proof: true },
      ],
    },
    { refused: "there is no result E9" },
  ],
  diagnosis: {
    outcome: "fault",
    service: "orders",
    cause: "memory_limit_too_low",
    explanation: "It needs more memory.",
    evidence: [{ result: "E4", quote: "OOMKilled" }],
  },
  change: { id: "abc", service: "orders", what: "memory limit", before: "48Mi", after: "160Mi" },
  note: null,
  tool_calls: 1,
  requests: 2,
  tokens: 5143,
};

let shown: Incident;
let refusal: string | null;
let result: EvaluationResult | null = null;
const sent: { url: string; body: unknown }[] = [];

beforeEach(() => {
  shown = incident;
  refusal = null;
  sent.length = 0;
  location.hash = "";
  vi.stubGlobal("fetch", async (url: string, options?: RequestInit) => {
    if (options?.method === "POST") {
      sent.push({ url, body: JSON.parse(String(options.body)) });
      if (refusal) return Response.json({ detail: refusal }, { status: 409 });
      return Response.json({ id: "inc-1" }, { status: 202 });
    }
    if (url === "/api/evaluation") return Response.json(result);
    return Response.json(url.endsWith("/incidents") ? [shown] : shown);
  });
});
afterEach(cleanup);

test("shows the finding and marks the proof inside the original result", async () => {
  render(<App />);
  await screen.findByText("Memory limit too low in orders");
  const step = document.getElementById("E4")!;
  expect(step.hasAttribute("open")).toBe(true);
  expect(step.querySelector("mark")!.textContent).toBe("OOMKilled");
  expect(screen.getByText("there is no result E9")).toBeTruthy();
});

test("approve sends exactly the change on the screen", async () => {
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect(sent).toEqual([
    { url: "/api/incidents/inc-1/decision", body: { decision: "approve", change_id: "abc" } },
  ]);
});

test("the name of a setting stays as it is", async () => {
  shown = { ...incident, change: { ...incident.change!, what: "CATALOG_URL" } };
  render(<App />);
  await screen.findByText(/CATALOG_URL of/);
});

test("a refused decision explains why", async () => {
  refusal = "this is not the change that is waiting";
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Approve" }));
  expect((await screen.findByRole("alert")).textContent).toBe(refusal);
});

test("no decision is offered while the agent works or when it is over", async () => {
  shown = { ...incident, working: true };
  const { unmount } = render(<App />);
  await screen.findByText(/Carrying out your decision/);
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  unmount();
  shown = { ...incident, status: "repaired" };
  render(<App />);
  await screen.findByText("Change made");
  expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
});

test("an interrupted investigation can go on", async () => {
  shown = { ...incident, status: "investigating", diagnosis: null, change: null, problem: "quota" };
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: "Continue" }));
  await waitFor(() => expect(sent[0]?.url).toBe("/api/incidents/inc-1/continue"));
});

test("text from logs is never run as HTML", async () => {
  const evil = "<img src=x onerror=alert(1)>";
  shown = {
    ...incident,
    steps: [{ ...incident.steps[0]!, parts: [{ text: evil, proof: true }] } as never],
  };
  render(<App />);
  await screen.findByText(evil);
  expect(document.querySelector("img")).toBeNull();
});

test("the evaluation shows wrong answers as openly as right ones", async () => {
  const good = { right: true, outcome: "fault", service: "orders", cause: "wrong_port" } as const;
  result = {
    model: "some-model",
    lines: [{ name: "Right service", agent: "1 of 1", one_question: "0 of 1" }],
    cases: [
      {
        name: "x",
        service: "orders",
        cause: "wrong_port",
        agent: good,
        one_question: { ...good, right: false, service: "catalog" },
      },
    ],
  };
  location.hash = "#evaluation";
  render(<App />);
  await screen.findByText("Said: Wrong port in catalog");
  await screen.findByText("Right");
  await screen.findByText("1 of 1");
});

test("without a test run there is no score", async () => {
  result = null;
  location.hash = "#evaluation";
  render(<App />);
  await screen.findByText(/has not been run yet/);
});
