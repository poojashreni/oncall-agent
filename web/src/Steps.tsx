import { useEffect, useRef } from "react";
import type { Incident, Look } from "./api";
import { readable } from "./Finding";
import { describe } from "./words";

export function Steps({ incident }: { incident: Incident }) {
  return (
    <section className="steps" aria-label="Steps">
      <h3>What the agent did</h3>
      <ol>
        {incident.steps.map((step, i) => (
          <li key={i}>
            {"refused" in step ? (
              <p className="refused">
                Its answer was not accepted: <span>{step.refused}</span>
              </p>
            ) : (
              <LookStep look={step} />
            )}
          </li>
        ))}
        {incident.working && !incident.diagnosis && (
          <li className="thinking">Choosing the next step</li>
        )}
      </ol>
    </section>
  );
}

function LookStep({ look }: { look: Look }) {
  const text = useRef<HTMLPreElement>(null);
  const hasProof = look.parts.some((part) => part.proof);

  // Results can be long, so bring the marked part into view inside its own box.
  const showProof = () => {
    const mark = text.current?.querySelector("mark");
    if (mark && text.current) text.current.scrollTop = mark.offsetTop - 48;
  };
  useEffect(showProof, [hasProof]);

  return (
    <details id={look.result} open={hasProof} onToggle={showProof}>
      <summary>
        <span className="number">{look.result}</span>
        {describe(look)}
      </summary>
      <pre ref={text} tabIndex={0}>
        {look.parts.map((part, i) =>
          part.proof ? <mark key={i}>{readable(part.text)}</mark> : readable(part.text),
        )}
      </pre>
    </details>
  );
}
