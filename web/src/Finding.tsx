import { useState } from "react";
import type { Incident } from "./api";
import { capital, plain, STATUS } from "./words";

interface Props {
  incident: Incident;
  onDecide: (decision: "approve" | "reject", changeId: string) => Promise<void>;
  onGoOn: () => Promise<void>;
}

export function Finding({ incident, onDecide, onGoOn }: Props) {
  const { diagnosis, change, status, working, problem, note } = incident;
  const [sending, setSending] = useState(false);
  const send = async (action: () => Promise<void>) => {
    setSending(true);
    await action();
    setSending(false);
  };
  const waiting = status === "waiting for approval" && !working;
  const interrupted = !working && (status === "investigating" || status === "approved");

  return (
    <section className="finding" aria-label="Finding">
      <p className="state" data-status={working ? "working" : status} aria-live="polite">
        {working
          ? diagnosis
            ? "Carrying out your decision, then watching the shop for up to four minutes"
            : "Investigating"
          : STATUS[status]}
      </p>
      {problem && <p className="problem">{problem}</p>}
      {interrupted && (
        <button disabled={sending} onClick={() => send(onGoOn)}>
          Continue
        </button>
      )}

      {diagnosis && (
        <>
          {diagnosis.outcome === "fault" && (
            <h3>
              {plain(diagnosis.cause ?? "")} in {diagnosis.service}
            </h3>
          )}
          <p>{diagnosis.explanation}</p>
          {diagnosis.evidence.length > 0 && (
            <>
              <h4>Proof</h4>
              <ul className="proof">
                {diagnosis.evidence.map((item, i) => (
                  <li key={i}>
                    <button className="quote" onClick={() => show(item.result)}>
                      <mark>{readable(item.quote)}</mark>
                      <span>Show in {item.result}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </>
          )}
        </>
      )}

      {change && (
        <div className="change">
          <h4>{status === "repaired" ? "Change made" : "Suggested change"}</h4>
          <p>
            {capital(change.what)} of <b>{change.service}</b>
          </p>
          <dl>
            <div>
              <dt>From</dt>
              <dd>{change.before}</dd>
            </div>
            <div>
              <dt>To</dt>
              <dd>{change.after}</dd>
            </div>
          </dl>
          {waiting && (
            <div className="decision">
              <button
                className="approve"
                disabled={sending}
                onClick={() => send(() => onDecide("approve", change.id))}
              >
                Approve
              </button>
              <button disabled={sending} onClick={() => send(() => onDecide("reject", change.id))}>
                Reject
              </button>
              <small>Nothing in the shop changes until you approve.</small>
            </div>
          )}
        </div>
      )}
      {!working && note && <p>{note}</p>}
      <p className="cost">
        {incident.tool_calls} of 12 tool calls, {incident.requests} model requests,{" "}
        {incident.tokens.toLocaleString("en-GB")} tokens
      </p>
    </section>
  );
}

export const readable = (text: string) => text.replaceAll("\\n", "\n").replaceAll('\\"', '"');

function show(result: string) {
  const step = document.getElementById(result);
  if (step instanceof HTMLDetailsElement) step.open = true;
  step?.scrollIntoView({ block: "start" });
  step?.querySelector("summary")?.focus({ preventScroll: true });
}
