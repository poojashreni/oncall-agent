import { useEffect, useState } from "react";
import { api, type EvaluationResult } from "./api";
import { plain } from "./words";

type Said = Pick<EvaluationResult["cases"][number], "service" | "cause">;

const fault = ({ service, cause }: Said) =>
  cause ? `${plain(cause)} in ${service}` : "Shop is healthy";

export function Evaluation() {
  const [result, setResult] = useState<EvaluationResult | null>();
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.evaluation().then(setResult, (problem: Error) => setError(problem.message));
  }, []);

  if (error) return <p className="problem" role="alert">{error}</p>;
  if (result === undefined) return null;
  if (result === null) {
    return (
      <p className="empty">
        The test set has not been run yet. Start it with: uv run python -m evals.run test --repair
      </p>
    );
  }
  return (
    <article className="evaluation">
      <h2>How often is the agent right?</h2>
      <p>
        {result.cases.length} cases that were never used to improve the agent. The comparison is the
        same model ({result.model}) with one question and everything the tools can show at once.
      </p>
      <table>
        <thead>
          <tr>
            <td />
            <th scope="col">Agent</th>
            <th scope="col">One question</th>
          </tr>
        </thead>
        <tbody>
          {result.lines.map((line) => (
            <tr key={line.name}>
              <th scope="row">{line.name}</th>
              <td>{line.agent}</td>
              <td>{line.one_question}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        <small>In brackets: where the true value probably lies (95%), because there are few cases.</small>
      </p>
      <h3>Every case</h3>
      <table>
        <thead>
          <tr>
            <th scope="col">What was wrong</th>
            <th scope="col">Agent</th>
            <th scope="col">One question</th>
          </tr>
        </thead>
        <tbody>
          {result.cases.map((item) => (
            <tr key={item.name}>
              <th scope="row">{fault(item)}</th>
              {[item.agent, item.one_question].map((answer, column) => (
                <td key={column} className={answer.right ? "right" : "wrong"}>
                  {answer.right
                    ? "Right"
                    : answer.outcome === "unknown"
                      ? "Did not know"
                      : `Said: ${fault(answer)}`}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </article>
  );
}
