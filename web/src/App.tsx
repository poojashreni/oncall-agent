import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api, type Incident, type IncidentRow } from "./api";
import { Evaluation } from "./Evaluation";
import { Finding } from "./Finding";
import { Steps } from "./Steps";
import { STATUS, when } from "./words";

const EVALUATION = "evaluation";
const fromAddress = () => location.hash.slice(1) || null;

export function App() {
  const [rows, setRows] = useState<IncidentRow[] | null>(null);
  const [incident, setIncident] = useState<Incident | null>(null);
  const [selected, setSelected] = useState(fromAddress);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const changed = () => setSelected(fromAddress());
    addEventListener("hashchange", changed);
    return () => removeEventListener("hashchange", changed);
  }, []);

  const evaluation = selected === EVALUATION;
  const refresh = useCallback(async () => {
    try {
      const list = await api.list();
      const id = selected === EVALUATION ? undefined : (selected ?? list[0]?.id);
      const shown = id ? await api.get(id) : null;
      setRows(list);
      setIncident(shown);
      setError(null);
    } catch (problem) {
      setError((problem as Error).message);
    }
  }, [selected]);

  const working = rows?.some((row) => row.working) ?? false;
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const again = async () => {
      await refresh();
      if (!stopped) timer = setTimeout(again, working ? 1500 : 8000);
    };
    again();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [refresh, working]);

  const run = async (action: () => Promise<unknown>) => {
    try {
      await action();
    } catch (problem) {
      await refresh();
      setError((problem as Error).message);
      return;
    }
    await refresh();
  };

  const open = (alert: string) =>
    run(async () => {
      location.hash = (await api.open(alert)).id;
    });

  return (
    <div className="desk">
      <aside className="incidents">
        <h1>On-call agent</h1>
        <NewIncident busy={working} onOpen={open} />
        <nav aria-label="Results">
          <a href={`#${EVALUATION}`} aria-current={evaluation ? "page" : undefined}>
            <span className="row-status">How often is it right?</span>
          </a>
        </nav>
        <nav aria-label="Incidents">
          {rows?.map((row) => (
            <a
              key={row.id}
              href={`#${row.id}`}
              aria-current={row.id === incident?.id ? "page" : undefined}
            >
              <span className="row-alert">{row.alert}</span>
              <span className="row-status" data-status={row.working ? "working" : row.status}>
                {row.working ? "Working on it" : STATUS[row.status]}
              </span>
              <time dateTime={row.opened_at}>{when(row.opened_at)}</time>
            </a>
          ))}
        </nav>
      </aside>
      <main>
        {error && (
          <p className="problem" role="alert">
            {error}
          </p>
        )}
        {evaluation && <Evaluation />}
        {!evaluation && rows?.length === 0 && (
          <p className="empty">No incidents yet. Describe what customers notice to start one.</p>
        )}
        {!evaluation && incident && (
          <>
            <header>
              <h2>{incident.alert}</h2>
              <p>
                {incident.id}, opened {when(incident.opened_at)}
              </p>
            </header>
            <Finding
              key={incident.id}
              incident={incident}
              onDecide={(decision, changeId) =>
                run(() => api.decide(incident.id, decision, changeId))
              }
              onGoOn={() => run(() => api.goOn(incident.id))}
            />
            <Steps key={`${incident.id}-steps`} incident={incident} />
          </>
        )}
      </main>
    </div>
  );
}

function NewIncident({ busy, onOpen }: { busy: boolean; onOpen: (alert: string) => void }) {
  const [alert, setAlert] = useState("");
  const submit = (event: FormEvent) => {
    event.preventDefault();
    onOpen(alert.trim());
    setAlert("");
  };
  return (
    <form onSubmit={submit}>
      <label htmlFor="alert">What do customers notice?</label>
      <input
        id="alert"
        value={alert}
        onChange={(event) => setAlert(event.target.value)}
        placeholder="They cannot buy anything"
        maxLength={500}
      />
      <button disabled={busy || alert.trim().length < 3}>Investigate</button>
      {busy && <small>The agent works on one incident at a time.</small>}
    </form>
  );
}
