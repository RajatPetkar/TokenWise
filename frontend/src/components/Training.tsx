import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  ChartSpline,
  Cpu,
  Database,
  Play,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { api, projectQuery } from "../api";
import "./training.css";

type Source = {
  id: number;
  source: string;
  updated: string;
  model?: string;
  provider?: string;
  task?: string;
  chat?: string;
  turn?: number;
  edited?: number;
  rating?: number;
};
type Example = Source & {
  prompt: string;
  content: string;
  reason?: string;
  revision: string;
};
type Metric = { loss: number; accuracy: number };
type Point = {
  epoch: number;
  train: Metric;
  validation: Metric | null;
  examples: (Metric & { id: number })[];
};
type Run = {
  id: number;
  created: string;
  finished?: string;
  status: string;
  stage: string;
  epochs: number;
  best: number;
  percent: number;
  bytes?: number;
  active: number;
  error?: string;
  base: string;
  digest: string;
  tag?: string;
  metrics: Point[];
  sources: (Source & { split: string })[];
  counts: { id: number; promptTokens: number; answerTokens: number }[];
};
type Report = {
  base: string;
  problem?: string;
  busy: boolean;
  cleanup: number;
  digest?: string;
  examples: Example[];
  runs: Run[];
};
type Props = {
  initial?: Record<number, string>;
  project: number;
  name: string;
  memory: () => void;
  connect: () => void;
  visit: (chat: string, turn: number) => void;
};
const when = (s: string) =>
  new Date(s.replace(" ", "T") + "Z").toLocaleString();
const percent = (v: number) => (v * 100).toFixed(1) + "%";
const waiting = (run: Run) => ["training", "deploying"].includes(run.status);

function Curve({ points, best }: { points: Point[]; best: number }) {
  const peak = Math.max(
    0.001,
    ...points.flatMap((p) => [p.train.loss, p.validation?.loss ?? 0]),
  );
  const x = (i: number) => 5 + (i * 490) / Math.max(1, points.length - 1);
  const y = (n: number) => 93 - (n / peak) * 86;
  return (
    <div className="fit-curve">
      <div className="fit-line">
        <strong>Answer loss</strong>
        <span className="fit-train">● Train</span>
        {points[0].validation && (
          <span className="fit-validation">● Validation</span>
        )}
      </div>
      <svg
        viewBox="0 0 500 100"
        preserveAspectRatio="none"
        aria-label="Loss by epoch"
        role="img"
      >
        {[7, 50, 93].map((v) => (
          <path key={v} d={`M5 ${v}H495`} stroke="var(--edge)" />
        ))}
        <path
          d={`M${x(best)} 0V100`}
          stroke="var(--sub)"
          strokeDasharray="3 4"
        />
        {(["train", "validation"] as const).map(
          (key) =>
            points[0][key] && (
              <g key={key} className={"fit-" + key}>
                <polyline
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={2}
                  points={points
                    .map((p, i) => x(i) + "," + y(p[key]!.loss))
                    .join(" ")}
                />
                {points.map((p, i) => (
                  <circle
                    key={i}
                    cx={x(i)}
                    cy={y(p[key]!.loss)}
                    r={3}
                    fill="currentColor"
                  >
                    <title>{`Epoch ${i} · ${key} ${p[key]!.loss}`}</title>
                  </circle>
                ))}
              </g>
            ),
        )}
      </svg>
      <div className="fit-line">
        <small>Base</small>
        <small>Best epoch {best}</small>
        <small>Epoch {points.length - 1}</small>
      </div>
      <details>
        <summary>All epoch metrics</summary>
        <table>
          <thead>
            <tr>
              <th>Epoch</th>
              <th>Train loss</th>
              <th>Accuracy</th>
              <th>Val. loss</th>
              <th>Accuracy</th>
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.epoch}>
                <td>{p.epoch}</td>
                <td>{p.train.loss.toFixed(4)}</td>
                <td>{percent(p.train.accuracy)}</td>
                <td>{p.validation?.loss.toFixed(4) ?? "—"}</td>
                <td>{p.validation ? percent(p.validation.accuracy) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}

function RecordRow({
  item,
  origin = item,
  visit,
  run,
}: {
  item: Example;
  origin?: Source;
  visit: Props["visit"];
  run?: Run;
}) {
  const tokens = run?.counts.find((c) => c.id === item.id);
  const result = (epoch: number) =>
    run?.metrics[epoch]?.examples.find((e) => e.id === item.id);
  const before = result(0),
    after = result(run?.best ?? 0);
  return (
    <details className="fit-example">
      <summary>
        <span>{item.prompt}</span>
        <small>
          {origin.source} · {origin.model ?? "User supplied"}
          {item.reason && " · " + item.reason}
        </small>
      </summary>
      <div className="fit-text">
        <b>Prompt</b>
        {item.prompt}
        <b>Target answer</b>
        {item.content || "Unavailable"}
      </div>
      <small>
        Memory #{item.id} · {when(origin.updated)}
        {origin.provider && " · " + origin.provider}
        {origin.task && " · " + origin.task}
        {!!origin.edited && " · Edited by user"}
        {origin.rating === 1 && " · Rated helpful"}
      </small>
      {tokens && (
        <small>
          {tokens.promptTokens} prompt tokens · {tokens.answerTokens} answer
          tokens
        </small>
      )}
      {before && after && (
        <small>
          Loss {before.loss.toFixed(4)} → {after.loss.toFixed(4)} · Accuracy{" "}
          {percent(before.accuracy)} → {percent(after.accuracy)}
        </small>
      )}
      {origin.chat && origin.turn && (
        <button onClick={() => visit(origin.chat!, origin.turn!)}>
          Open source chat · Turn #{origin.turn} <ArrowUpRight />
        </button>
      )}
    </details>
  );
}

type Answer = { text: string; truncated: boolean };
function Compare({ run, scope }: { run: Run; scope: string }) {
  const [prompt, edit] = useState("");
  const [output, show] = useState<{ base: Answer; trained: Answer }>();
  const [pending, wait] = useState(false);
  const [error, warn] = useState("");
  async function compare() {
    wait(true);
    warn("");
    show(undefined);
    try {
      show(
        await api<{ base: Answer; trained: Answer }>(
          "training/runs/" + run.id + "/compare" + scope,
          {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
            body: JSON.stringify({ prompt }),
          },
        ),
      );
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <details className="fit-compare">
      <summary>Compare the original and trained model</summary>
      <small>
        Try a new prompt. Both models run locally with temperature zero and up
        to 128 tokens. This test skips memory, history, project instructions and
        savings.
      </small>
      <textarea
        aria-label="Comparison prompt"
        maxLength={2000}
        disabled={pending}
        placeholder="Enter a question the model hasn't seen…"
        value={prompt}
        onChange={(e) => {
          edit(e.target.value);
          show(undefined);
        }}
      />
      <button disabled={pending || !prompt.trim()} onClick={compare}>
        {pending ? "Running both models…" : "Compare answers"}
      </button>
      {error && <small role="alert">{error}</small>}
      {output && (
        <div className="fit-answers">
          {(["base", "trained"] as const).map((key) => (
            <div className="fit-text" key={key}>
              <b>{key === "base" ? run.base : "Run #" + run.id}</b>
              {output[key].text || "No text returned"}
              {output[key].truncated && <small>Output limit reached</small>}
            </div>
          ))}
        </div>
      )}
    </details>
  );
}

function AddExample({
  scope,
  done,
  cancel,
}: {
  scope: string;
  done: () => void;
  cancel: () => void;
}) {
  const [prompt, setPrompt] = useState("");
  const [answer, setAnswer] = useState("");
  const [saving, wait] = useState(false);
  const [error, warn] = useState("");
  return (
    <form
      className="fit-compare fit-add"
      onSubmit={async (event) => {
        event.preventDefault();
        wait(true);
        try {
          await api("memory" + scope, {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
            body: JSON.stringify({ kind: "example", prompt, content: answer }),
          });
          done();
        } catch (e) {
          warn((e as Error).message);
          wait(false);
        }
      }}
    >
      <label>
        Prompt
        <textarea
          autoFocus
          required
          maxLength={4000}
          value={prompt}
          placeholder="How do we name a release?"
          onChange={(e) => setPrompt(e.target.value)}
        />
      </label>
      <label>
        Target answer
        <textarea
          required
          maxLength={8000}
          value={answer}
          placeholder="Use a v prefix followed by the version number."
          onChange={(e) => setAnswer(e.target.value)}
        />
      </label>
      <small>
        Saved in this project’s Memory for local recall. Select the saved
        example separately to train on it. Leave out credentials and private
        details.
      </small>
      {error && <small role="alert">{error}</small>}
      <div className="fit-line">
        <button type="button" disabled={saving} onClick={cancel}>
          Cancel
        </button>
        <button
          className="new"
          disabled={saving || !prompt.trim() || !answer.trim()}
        >
          Save example
        </button>
      </div>
    </form>
  );
}

export function Training({
  project,
  name,
  memory,
  connect,
  visit,
  initial,
}: Props) {
  const scope = projectQuery(project);
  const [data, set] = useState<Report>();
  const [selected, choose] = useState<Record<number, string>>(initial ?? {});
  const [epochs, changeEpochs] = useState(6);
  const [history, showHistory] = useState(false);
  const [current, focus] = useState<number>();
  const [query, search] = useState("");
  const [source, filter] = useState("");
  const [adding, add] = useState(false);
  const [error, warn] = useState("");
  const [pending, wait] = useState(false);
  const [revision, refresh] = useState(0);
  useEffect(() => {
    const ctl = new AbortController();
    let timer: number;
    async function load() {
      try {
        const report = await api<Report>("training" + scope, {
          signal: ctl.signal,
        });
        if (ctl.signal.aborted) return;
        set(report);
        if (report.busy || report.cleanup)
          timer = window.setTimeout(load, report.busy ? 1250 : 8000);
      } catch (e) {
        if (!ctl.signal.aborted) warn((e as Error).message);
      }
    }
    void load();
    return () => {
      ctl.abort();
      clearTimeout(timer);
    };
  }, [scope, revision]);

  async function change(path: string, body?: unknown, method = "POST") {
    wait(true);
    warn("");
    try {
      const result = await api<{ id: number } | null>(
        "training/" + path + scope,
        {
          method,
          headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
          body: JSON.stringify(body),
        },
      );
      if (result) {
        focus(result.id);
        showHistory(true);
      }
      if (path === "runs") choose({});
      refresh((r) => r + 1);
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  const reload = () => {
    warn("");
    refresh((r) => r + 1);
  };
  if (!data)
    return error ? (
      <button onClick={reload}>{error} · Retry</button>
    ) : (
      <small role="status">Loading training history…</small>
    );
  const eligible = data.examples.filter((e) => !e.reason);
  const picked = eligible.filter((e) => selected[e.id] === e.revision);
  const validation = Math.floor(picked.length / 5);
  const visible = data.examples.filter(
    (e) =>
      (!source || e.source === source) &&
      [e.prompt, e.content, e.model, e.provider, e.task, e.source]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const run = data.runs.find((r) => r.id === current) ?? data.runs[0];
  const active = data.runs.find((r) => r.active);
  const blocked = pending || data.busy;
  const first = run?.metrics[0],
    best = run?.metrics[run.best];
  const baseline = first?.validation ?? first?.train,
    score = best?.validation ?? best?.train;
  const check = run?.sources.filter((s) => s.split === "validation").length;
  const busyRun = data.runs.find(waiting);
  const viewRuns = () => {
    showHistory(true);
    focus(busyRun?.id ?? active?.id ?? data.runs[0]?.id);
  };
  return (
    <div className="training">
      <div className="fit-line fit-heading">
        <div>
          <Cpu />
          <b>{name}</b>
          <span>·</span>
          <span>{data.base}</span>
        </div>
        <button onClick={reload} title="Refresh training data">
          <RefreshCw />
        </button>
      </div>
      <div className="fit-tabs">
        <button aria-pressed={!history} onClick={() => showHistory(false)}>
          <Database />
          Dataset
        </button>
        <button aria-pressed={history} onClick={viewRuns}>
          <ChartSpline />
          Runs ({data.runs.length})
        </button>
        {active && (
          <button
            className="fit-active"
            onClick={() => {
              showHistory(true);
              focus(active.id);
            }}
          >
            Local · #{active.id}
          </button>
        )}
      </div>
      {error && (
        <div className="fit-warning" role="alert">
          {error}
        </div>
      )}
      {!!data.cleanup && (
        <small>
          Waiting for Ollama to remove {data.cleanup} retired model(s). Cleanup
          retries automatically.
        </small>
      )}
      {busyRun && (
        <div className="fit-progress" role="status">
          <div className="fit-line">
            <b>
              #{busyRun.id} · {busyRun.stage}
            </b>
            <span>{busyRun.percent}%</span>
            {busyRun.status === "training" && (
              <button
                disabled={pending}
                onClick={() => change(`runs/${busyRun.id}/cancel`)}
              >
                Stop training
              </button>
            )}
          </div>
          <progress max={100} value={busyRun.percent} />
        </div>
      )}
      {data.busy && !busyRun && (
        <small>A job in another project is using the trainer.</small>
      )}
      {!history ? (
        <>
          <div className="fit-stats">
            <div>
              Ready to train<b>{eligible.length}</b>
            </div>
            <div>
              Pending review
              <b>
                {data.examples.filter((e) => e.source === "Automatic").length}
              </b>
            </div>
            <div>
              Selected<b>{picked.length} / 16</b>
            </div>
          </div>
          <div className="fit-line">
            <strong>Choose what Gemma learns</strong>
            <button onClick={memory}>
              Manage examples <ArrowUpRight />
            </button>
          </div>
          <small>
            Review the exact prompts and target answers below. Only selected
            pairs enter this local run. Each run starts from the original Gemma
            weights.
          </small>
          {data.problem && (
            <div className="fit-warning">
              {data.problem}{" "}
              <button onClick={connect}>
                Connections <ArrowUpRight />
              </button>
            </div>
          )}
          {adding ? (
            <AddExample
              scope={scope}
              cancel={() => add(false)}
              done={() => {
                add(false);
                filter("");
                search("");
                reload();
              }}
            />
          ) : data.examples.length ? (
            <>
              <div className="fit-filter">
                <input
                  aria-label="Search training examples"
                  placeholder="Search prompts, answers or models"
                  value={query}
                  onChange={(e) => search(e.target.value)}
                />
                <select
                  aria-label="Filter by source"
                  value={source}
                  onChange={(e) => filter(e.target.value)}
                >
                  <option value="">All sources</option>
                  {Array.from(new Set(data.examples.map((e) => e.source))).map(
                    (s) => (
                      <option key={s}>{s}</option>
                    ),
                  )}
                </select>
                <button onClick={() => add(true)}>+ Add example</button>
              </div>
              <div className="fit-list">
                {visible.map((e) => (
                  <div key={e.id}>
                    <input
                      type="checkbox"
                      aria-label={"Use example " + e.id}
                      checked={selected[e.id] === e.revision}
                      disabled={
                        !!e.reason ||
                        pending ||
                        (picked.length >= 16 && selected[e.id] !== e.revision)
                      }
                      onChange={(event) =>
                        choose({
                          ...selected,
                          [e.id]: event.target.checked ? e.revision : "",
                        })
                      }
                    />
                    <RecordRow item={e} visit={visit} />
                  </div>
                ))}
                {!visible.length && <small>No matching examples.</small>}
              </div>
            </>
          ) : (
            <div className="fit-empty">
              <Database />
              <b>No examples in {name} yet</b>
              <small>
                Add a prompt and an ideal answer, or mark a saved reply helpful.
              </small>
              <button onClick={() => add(true)}>+ Add example</button>
            </div>
          )}
          <div className="fit-line fit-controls">
            <label>
              Epochs{" "}
              <select
                value={epochs}
                onChange={(e) => changeEpochs(Number(e.target.value))}
              >
                {Array.from({ length: 20 }, (_, i) => (
                  <option key={i}>{i + 1}</option>
                ))}
              </select>
            </label>
            <small>
              {picked.length - validation} train · {validation} validation
            </small>
            <button
              className="new"
              disabled={blocked || !!data.problem || !picked.length || adding}
              onClick={() =>
                change("runs", {
                  epochs,
                  examples: picked.map(({ id, revision }) => ({
                    id,
                    revision,
                  })),
                })
              }
            >
              <Play />
              Start training
            </button>
          </div>
          <small>
            Use at least five distinct prompts for a held-out validation set.
            Smaller runs measure fit only. Your current model stays in use until
            you activate a checkpoint.
          </small>
          <details className="fit-notes">
            <summary>Training method and limits</summary>
            <small>
              CPU LoRA updates 64,512 parameters in Gemma’s final feed-forward
              projection. Adam · rank 8 · learning rate 0.005. Each epoch is one
              pass over all training answers. A run allows 512 positions per
              pair, 2,048 in total and 768 answer tokens. Oversized inputs are
              rejected intact.
            </small>
            <small>
              Pausing Memory leaves explicit training and deployed models
              available. Editing or deleting source text, including via a chat
              deletion or retry, removes dependent runs and their models.
            </small>
          </details>
        </>
      ) : !run ? (
        <div className="fit-empty">
          <ChartSpline />
          <b>No training runs yet</b>
          <button onClick={() => showHistory(false)}>Choose examples</button>
        </div>
      ) : (
        <>
          <div className="fit-line fit-controls">
            <select
              aria-label="Training run"
              value={run.id}
              onChange={(e) => focus(Number(e.target.value))}
            >
              {data.runs.map((r) => (
                <option key={r.id} value={r.id}>
                  #{r.id} · {when(r.created)} · {r.status}
                </option>
              ))}
            </select>
            {!waiting(run) && (
              <button
                title="Delete run"
                disabled={blocked}
                onClick={() => {
                  if (
                    window.confirm(
                      "Remove this run, its checkpoint and its Ollama model? Source examples stay in Memory.",
                    )
                  )
                    void change("runs/" + run.id, undefined, "DELETE");
                }}
              >
                <Trash2 />
                Delete run
              </button>
            )}
          </div>
          {run.error && (
            <div role="alert" className="fit-warning">
              {run.error}
            </div>
          )}
          <div className="fit-line">
            <strong>{run.stage}</strong>
            <small>
              {run.sources.length - check} train · {check} validation ·{" "}
              {run.epochs} epochs
            </small>
          </div>
          {score && baseline && (
            <>
              <div className="fit-stats">
                <div>
                  Base loss<b>{baseline.loss.toFixed(3)}</b>
                </div>
                <div>
                  Best {check ? "validation" : "train"} loss
                  <b>{score.loss.toFixed(3)}</b>
                </div>
                <div>
                  Token accuracy<b>{percent(score.accuracy)}</b>
                </div>
              </div>
              <Curve points={run.metrics} best={run.best} />
              <small>
                Lower loss is better. Accuracy measures next-token matches given
                the correct prefix, including the end marker.{" "}
                {check
                  ? "The best checkpoint minimizes validation loss."
                  : "No held-out examples. Training accuracy cannot establish generalization."}
              </small>
            </>
          )}
          <div className="fit-line fit-controls">
            <small>
              {run.bytes
                ? Math.round(run.bytes / 1024) + " KiB checkpoint"
                : "No saved checkpoint"}
            </small>
            {run.active ? (
              <button disabled={blocked} onClick={() => change("deactivate")}>
                Restore default Local
              </button>
            ) : (
              !!run.bytes && (
                <button
                  className="new"
                  disabled={blocked || run.digest !== data.digest}
                  onClick={() => {
                    if (
                      window.confirm(
                        "Install a separate model in local Ollama and use it for Local chats in " +
                          name +
                          "? Allow about 1.7 GB of free space during installation.",
                      )
                    )
                      void change("runs/" + run.id + "/activate");
                  }}
                >
                  Use for Local chats
                </button>
              )
            )}
          </div>
          {!!run.bytes && run.digest !== data.digest && (
            <small>
              The matching base weights are unavailable. Restore the original
              model or retrain.
            </small>
          )}
          <small>
            Activation affects manual Local requests in this project. Auto and
            inline suggestions keep their configured model. Restoring the
            default keeps the installed copy until you delete the run.
          </small>
          <details className="fit-notes">
            <summary>Model and checkpoint details</summary>
            <small>
              {run.base} · Rank 8 LoRA · Layer 26 FFN down · Adam 0.005 · Seed
              42
            </small>
            <small>Base SHA-256 · {run.digest}</small>
            {run.tag && <small>Ollama tag · {run.tag}</small>}
            {run.finished && (
              <small>Training finished · {when(run.finished)}</small>
            )}
          </details>
          {run.stage === "Installed" && run.tag && (
            <Compare key={run.id} run={run} scope={scope} />
          )}
          <strong>Source examples · {run.sources.length}</strong>
          <div className="fit-list">
            {run.sources.map((s) => {
              const item = data.examples.find((e) => e.id === s.id);
              return (
                item && (
                  <div key={s.id}>
                    <span className={"fit-" + s.split}>{s.split}</span>
                    <RecordRow item={item} origin={s} run={run} visit={visit} />
                  </div>
                )
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
