import { useEffect, useRef, useState } from "react";
import { CheckCircle2, Circle, RotateCw, Cpu, Cloud } from "lucide-react";
import { api, projectQuery, type Config } from "../api";
import "./routing.css";

type Task = {
  id: string;
  label: string;
  passed: boolean;
  detail: string;
  successes: number;
  samples: number;
  feedbackBlocked?: boolean;
};
type Report = {
  model: string;
  strictness: string;
  timeout: number;
  tasks: Task[];
};
const policies: Record<string, string> = {
  strict: "650 characters · 90% positive feedback",
  balanced: "1,500 characters · 75% positive feedback",
  relaxed: "2,600 characters · 60% positive feedback",
};

export function Routing({
  config,
  project,
  connect,
}: {
  config?: Config;
  project: number;
  connect: () => void;
}) {
  const [state, show] = useState<Report>();
  const [policy, choose] = useState("balanced");
  const [seconds, setSeconds] = useState(8);
  const [running, setRunning] = useState("");
  const [message, note] = useState("");
  const [error, warn] = useState("");
  const controller = useRef<AbortController | null>(null);
  async function load() {
    warn("");
    try {
      const data = await api<Report>("routing" + projectQuery(project));
      show(data);
      choose(data.strictness);
      setSeconds(data.timeout);
    } catch (e) {
      warn((e as Error).message);
    }
  }
  useEffect(() => {
    void load();
    return () => controller.current?.abort();
  }, []);
  async function run(tasks: Task[]) {
    const ctl = new AbortController();
    controller.current = ctl;
    note("");
    warn("");
    try {
      for (const task of tasks) {
        if (ctl.signal.aborted) break;
        setRunning(task.id);
        const report = await api<Report>(
          "routing/evaluate/" + task.id + projectQuery(project),
          {
            method: "POST",
            headers: { "X-TokenWise": "1" },
            signal: ctl.signal,
          },
        );
        show(report);
      }
    } catch (e) {
      if (!ctl.signal.aborted) warn((e as Error).message);
    } finally {
      setRunning("");
      controller.current = null;
    }
  }
  async function save() {
    setRunning("save");
    note("");
    warn("");
    try {
      show(
        await api<Report>("routing" + projectQuery(project), {
          method: "PUT",
          headers: { "X-TokenWise": "1", "Content-Type": "application/json" },
          body: JSON.stringify({ strictness: policy, timeout: seconds }),
        }),
      );
      note("Routing settings saved.");
    } catch (e) {
      warn((e as Error).message);
    } finally {
      setRunning("");
    }
  }
  if (!state)
    return error ? (
      <button onClick={load}>Could not load routing. Retry</button>
    ) : (
      <small role="status">Loading routing…</small>
    );
  return (
    <div className="routing">
      <div className="route-overview">
        <div>
          <Cpu />
          {state.model}
        </div>
        <div>
          <Cloud />
          {config?.hasKey ? config.name : "No cloud key"}
        </div>
      </div>
      <small>
        Auto uses cloud for new, complex or long tasks. It can send this
        conversation to {config?.name ?? "your provider"} if a local reply fails
        checks or times out.
      </small>
      {!config?.hasKey && (
        <button className="good" onClick={connect}>
          Set up cloud access
        </button>
      )}
      <div className="checks-header">
        <b>
          Local checks · {state.tasks.filter((t) => t.passed).length}/
          {state.tasks.length} passed
        </b>
        {running && running !== "save" ? (
          <button onClick={() => controller.current?.abort()}>
            Stop checks
          </button>
        ) : (
          <button disabled={!!running} onClick={() => run(state.tasks)}>
            Run all checks
          </button>
        )}
      </div>
      <div className="check-list">
        {state.tasks.map((task) => (
          <div key={task.id} className="check-row">
            {task.passed ? <CheckCircle2 className="good" /> : <Circle />}
            <div>
              <b>{task.label}</b>
              <small>
                {running === task.id ? "Testing locally…" : task.detail}
                {task.samples > 0
                  ? " · " + task.successes + "/" + task.samples + " positive"
                  : ""}
                {task.feedbackBlocked && " · Cloud due to feedback"}
              </small>
            </div>
            <button
              disabled={!!running}
              aria-label={"Test " + task.label}
              onClick={() => run([task])}
            >
              <RotateCw className={running === task.id ? "animate-spin" : ""} />
              {task.detail === "Not tested" ? "Test" : "Retest"}
            </button>
          </div>
        ))}
      </div>
      <small>
        Two sample prompts per task, run only on Ollama. Checks expire after 30
        days. Passing makes a task eligible for local use.
      </small>
      <div className="route-options">
        <label>
          Strictness
          <select
            value={policy}
            onChange={(e) => {
              choose(e.target.value);
              note("");
            }}
          >
            {Object.keys(policies).map((k) => (
              <option key={k} value={k}>
                {k[0].toUpperCase() + k.slice(1)}
              </option>
            ))}
          </select>
        </label>
        <label>
          Local time limit
          <select
            value={seconds}
            onChange={(e) => {
              setSeconds(+e.target.value);
              note("");
            }}
          >
            {Array.from(new Set([3, 5, 8, 12, 20, 30, 45, 60, state.timeout]))
              .sort((a, b) => a - b)
              .map((n) => (
                <option key={n} value={n}>
                  {n} seconds
                </option>
              ))}
          </select>
        </label>
      </div>
      <small>
        {policies[policy]} after four ratings or edits. A rejected prompt can
        switch to cloud immediately. Matching examples allow 50% more context.
      </small>
      {error && (
        <small className="bad" role="alert">
          {error}
        </small>
      )}
      <div className="save-row flex items-center gap-2">
        <small role="status">{message}</small>
        <button className="new ml-auto" disabled={!!running} onClick={save}>
          Save changes
        </button>
      </div>
    </div>
  );
}

type Prediction = {
  mode: "local" | "cloud";
  model: string;
  available: boolean;
  reason: string;
};

export function RoutePreview({
  chat,
  project,
  prompt,
}: {
  chat: string;
  project: number;
  prompt: string;
}) {
  const [result, setResult] = useState<Prediction>();
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);
  const controller = useRef<AbortController | null>(null);
  useEffect(() => {
    setResult(undefined);
    setError("");
    setChecking(false);
    return () => controller.current?.abort();
  }, [chat, project, prompt]);

  async function preview() {
    const ctl = new AbortController();
    controller.current = ctl;
    setError("");
    setChecking(true);
    try {
      const prediction = await api<Prediction>("routing/preview", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
        signal: ctl.signal,
        body: JSON.stringify({
          model: "auto",
          conversation_id: chat,
          project_id: project || undefined,
          messages: [{ role: "user", content: prompt }],
        }),
      });
      if (!ctl.signal.aborted) setResult(prediction);
    } catch (e) {
      if (!ctl.signal.aborted) setError((e as Error).message);
    } finally {
      if (!ctl.signal.aborted) setChecking(false);
    }
  }
  return (
    <div className="route-preview">
      <button
        onClick={preview}
        disabled={checking}
        title="Check routing without generating a reply"
      >
        {checking ? "Checking…" : result ? "Recheck" : "Preview route"}
      </button>
      <span role="status">
        {error ||
          (result && (
            <>
              <strong>
                {result.mode === "local" ? "Local first" : "Cloud"}
              </strong>
              {result.model && " · " + result.model} · {result.reason}
              {!result.available && " · Set up cloud in Connections"}
            </>
          ))}
      </span>
    </div>
  );
}
