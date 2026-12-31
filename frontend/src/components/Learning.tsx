import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  ChevronRight,
  Folder,
  RefreshCw,
  Layers,
  ScanEye,
  ListChecks,
} from "lucide-react";
import { api, projectQuery } from "../api";
import "./learning.css";

type Change = { run: number; count: number; before: number; after: number };
type Skill = {
  id: string;
  name: string;
  checks: string;
  local: number;
  cloud: number;
  fallback: number;
  positive: number;
  negative: number;
  queue: number;
  comparable: number;
  gaps: number;
  unjudged: number;
  changes: { train?: Change; validation?: Change };
};
type Item = {
  id: number;
  turn: number;
  chat: string;
  created: string;
  task: string;
  provider: string;
  model: string;
  prompt: string;
  answer: string;
  cloudMs?: number;
  decision: "review" | "approved" | "dismissed" | "excluded";
  memory?: number;
  revision?: string;
  lastRun?: number;
  priority: number;
  reason: string;
  state: string;
  local_model?: string;
  local_answer?: string;
  note?: string;
  elapsed?: number;
  vote?: string;
};
type Report = {
  model: string;
  activeRun?: number;
  enabled: boolean;
  discover: boolean;
  shadow: boolean;
  items: Item[];
  skills: Skill[];
};
type Props = {
  name: string;
  project: number;
  visit: (chat: string, turn: number) => void;
  train: (selection: Record<number, string>) => void;
};
type View = "Skills" | "Review queue" | "Shadow mode";
const votes = {
  local: "Local wins",
  tie: "Tie",
  cloud: "Cloud wins",
  neither: "Neither",
};
const duration = (value?: number) =>
  value == null ? "" : " · " + (value / 1000).toFixed(2) + "s";

function Progress({ changes }: { changes: Skill["changes"] }) {
  const point = changes.validation ?? changes.train;
  if (!point) return <span>—</span>;
  const delta = point.before - point.after;
  return (
    <div>
      <b className={delta > 0 ? "learn-good" : delta < 0 ? "learn-warn" : ""}>
        {point.before.toFixed(2)} → {point.after.toFixed(2)}
      </b>
      <small>
        {changes.validation ? "Validation" : "Train only"} · {point.count} · #
        {point.run}
      </small>
    </div>
  );
}

function Overview({
  data,
  show,
}: {
  data: Report;
  show: (tab: View, task?: string) => void;
}) {
  const sum = (key: "comparable" | "gaps" | "unjudged" | "queue") =>
    data.skills.reduce((n, item) => n + item[key], 0);
  const tested = data.skills.filter((s) => s.checks === "Passed").length;
  const comparable = sum("comparable"),
    gaps = sum("gaps"),
    unjudged = sum("unjudged");
  const total = comparable + gaps + unjudged;
  const focus = data.skills.find((s) => s.gaps + s.fallback + s.negative > 0);
  return (
    <>
      <div className="learn-stats">
        <div>
          <small>Local checks passed</small>
          <strong>{tested}</strong>
        </div>
        <button onClick={() => show("Review queue")}>
          <small>Awaiting review</small>
          <strong>
            {sum("queue")} <ChevronRight />
          </strong>
        </button>
        <button onClick={() => show("Shadow mode")}>
          <small>Shadow gaps</small>
          <strong className={gaps ? "learn-warn" : ""}>
            {gaps} <ChevronRight />
          </strong>
        </button>
      </div>
      <div className="learn-box">
        <div className="learn-line">
          <b>{focus ? "Investigate " + focus.name : "Shadow comparisons"}</b>
          <button onClick={() => show("Shadow mode", focus?.id)}>
            {data.shadow ? "View comparisons" : "Set up shadow mode"}{" "}
            <ArrowUpRight />
          </button>
        </div>
        {total > 0 ? (
          <>
            <div className="learn-bar" aria-hidden="true">
              <i style={{ width: (100 * comparable) / total + "%" }} />
              <i style={{ width: (100 * gaps) / total + "%" }} />
            </div>
            <div className="learn-line">
              <span className="learn-good">
                ● {comparable} local wins, ties or matches
              </span>
              <span className="learn-warn">● {gaps} gaps</span>
              <span>● {unjudged} inconclusive</span>
            </div>
          </>
        ) : (
          <small>
            {data.shadow
              ? "Send an eligible cloud message in a saved chat to compare answers."
              : "Enable shadow mode to compare new cloud replies with the local model in the background."}
          </small>
        )}
      </div>
      <div className="learn-line learn-heading">
        <b>Skills by task</b>
        <small>Weak areas first</small>
      </div>
      <div className="learn-grid learn-head">
        <span>Skill · local check</span>
        <span>Local / cloud</span>
        <span>Local feedback</span>
        <span>Weak signals</span>
        <span>Answer loss</span>
        <span>Queue</span>
      </div>
      {data.skills.map((s) => (
        <div className="learn-grid" key={s.id}>
          <div>
            <b>{s.name}</b>
            <small
              className={
                s.checks === "Passed"
                  ? "learn-good"
                  : s.checks === "Failed"
                    ? "learn-warn"
                    : ""
              }
            >
              {s.checks}
            </small>
          </div>
          <div>
            <small className="learn-mobile">Local / cloud</small>
            {s.local} / {s.cloud}
            <div className="learn-bar">
              <i
                style={{
                  width: (s.local * 100) / (s.local + s.cloud || 1) + "%",
                }}
              />
            </div>
          </div>
          <div>
            <small className="learn-mobile">Local feedback</small>+{s.positive}{" "}
            / −{s.negative}
          </div>
          <div>
            {s.gaps + s.comparable + s.unjudged > 0 ? (
              <button
                className={s.gaps ? "learn-warn" : ""}
                onClick={() => show("Shadow mode", s.id)}
              >
                {s.gaps} gaps <ChevronRight />
              </button>
            ) : (
              "—"
            )}
            <small>{s.fallback} fallbacks</small>
          </div>
          <div>
            <small className="learn-mobile">Answer loss</small>
            <Progress changes={s.changes} />
          </div>
          <button
            aria-label={"Review " + s.name}
            disabled={!s.queue}
            onClick={() => show("Review queue", s.id)}
          >
            {s.queue} <ChevronRight />
          </button>
        </div>
      ))}
      <small className="learn-foot">
        Last 500 saved turns and up to 200 reviews in this project. Checks are
        model-wide Auto routing tests. Negative feedback includes edits and
        retries. Fallbacks count cloud rescues across local models. Shadow gaps
        count local check failures or your cloud wins for the current model.
        Text agreement alone cannot verify facts.
      </small>
      <small>
        Lower answer loss means a closer fit to example answers. Each row shows
        baseline → selected epoch, sample count and run number. We show the
        latest validation result where available, otherwise training fit, from
        the last 30 completed project runs. This does not measure factual
        accuracy.
      </small>
    </>
  );
}

export function Learning({ name, project, visit, train }: Props) {
  const [data, set] = useState<Report>();
  const [tab, view] = useState<View>("Skills");
  const [task, filter] = useState("");
  const [decision, status] = useState("review");
  const [error, warn] = useState("");
  const [busy, wait] = useState(false);
  const [revision, reload] = useState(0);
  const scope = projectQuery(project);
  useEffect(() => {
    const ctl = new AbortController();
    let timer: number;
    async function load() {
      try {
        const result = await api<Report>("learning" + scope, {
          signal: ctl.signal,
        });
        if (ctl.signal.aborted) return;
        set(result);
        if (result.items.some((i) => ["waiting", "running"].includes(i.state)))
          timer = window.setTimeout(load, 1800);
      } catch (e) {
        if (!ctl.signal.aborted) warn((e as Error).message);
      } finally {
        if (!ctl.signal.aborted) wait(false);
      }
    }
    void load();
    return () => {
      ctl.abort();
      clearTimeout(timer);
    };
  }, [scope, revision]);
  const refresh = () => {
    warn("");
    reload((n) => n + 1);
  };
  async function change(path: string, body?: unknown) {
    wait(true);
    try {
      await api("learning/" + path + scope, {
        method:
          path === "options" ? "PUT" : path === "shadows" ? "DELETE" : "POST",
        headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
        body: JSON.stringify(body),
      });
      refresh();
    } catch (e) {
      warn((e as Error).message);
      wait(false);
    }
  }
  function show(next: View, skill = "") {
    view(next);
    filter(skill);
    status("review");
  }
  if (!data)
    return error ? (
      <button onClick={refresh}>{error} · Retry</button>
    ) : (
      <small role="status">Loading learning history…</small>
    );
  const shadow = tab === "Shadow mode";
  const option = shadow ? "shadow" : "discover";
  const visible = data.items.filter(
    (i) =>
      (!task || i.task === task) &&
      (shadow ? i.state !== "off" : i.decision === decision),
  );
  if (!shadow && decision === "review")
    visible.sort((a, b) => b.priority - a.priority);
  const selection: Record<number, string> = {};
  const prompts = new Set<string>();
  for (const item of visible) {
    const key = item.prompt.trim().replace(/\s+/g, " ").toLowerCase();
    if (
      item.memory &&
      item.revision &&
      !prompts.has(key) &&
      prompts.size < 16
    ) {
      prompts.add(key);
      selection[item.memory] = item.revision;
    }
  }
  const pending = data.items.filter((i) => i.decision === "review").length;
  return (
    <div className="learn">
      <div className="learn-line">
        <span className="learn-scope">
          <Folder /> {name} · {data.model}
          {data.activeRun ? " · Run #" + data.activeRun : ""}
        </span>
        <button aria-label="Refresh learning" onClick={refresh} disabled={busy}>
          <RefreshCw />
        </button>
      </div>
      <div className="learn-tabs">
        <button aria-pressed={tab === "Skills"} onClick={() => show("Skills")}>
          <Layers /> Skills
        </button>
        <button
          aria-pressed={tab === "Review queue"}
          onClick={() => show("Review queue")}
        >
          <ListChecks /> Review queue ({pending})
        </button>
        <button aria-pressed={shadow} onClick={() => show("Shadow mode")}>
          <ScanEye /> Shadow mode
        </button>
      </div>
      {error && (
        <div role="alert" className="learn-warn">
          {error}
        </div>
      )}
      {!data.enabled && (
        <div className="learn-box">
          Learning paused. Enable Memory to collect examples and compare new
          replies.
        </div>
      )}
      {tab === "Skills" ? (
        <Overview data={data} show={show} />
      ) : (
        <>
          <div className="learn-box">
            <div className="learn-line">
              <b>
                {shadow
                  ? "Compare new cloud replies"
                  : "Discover cloud examples"}
              </b>
              <button
                className="learn-switch"
                role="switch"
                aria-label={shadow ? "Shadow mode" : "Discover cloud examples"}
                aria-checked={data[option]}
                disabled={busy || (!data.enabled && !data[option])}
                onClick={() =>
                  change("options", {
                    discover: data.discover,
                    shadow: data.shadow,
                    [option]: !data[option],
                  })
                }
              >
                {data[option] ? "On" : "Off"}
                <i />
              </button>
            </div>
            <small>
              {shadow
                ? "For eligible saved chats, Ollama receives the same conversation locally after the cloud reply. One background job at a time, up to 30 seconds each. It uses local resources and stores the comparison with this chat. No extra cloud request. Your votes update skill gaps and review priority."
                : "Suggest standalone cloud replies from new saved chats. Failed local checks, cloud wins and retries rank highest. Approval makes the example available for local recall and manual training. Dismissing only hides the suggestion. Memory keeps its own examples."}
            </small>
          </div>
          <div className="learn-line learn-filter">
            {!shadow && (
              <select
                aria-label="Review status"
                value={decision}
                onChange={(e) => status(e.target.value)}
              >
                <option value="review">Needs review</option>
                <option value="approved">Approved</option>
                <option value="dismissed">Dismissed</option>
              </select>
            )}
            <select
              aria-label="Filter by skill"
              value={task}
              onChange={(e) => filter(e.target.value)}
            >
              <option value="">All skills</option>
              {data.skills.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
            <small>
              {visible.length} {visible.length === 1 ? "result" : "results"}
            </small>
            {shadow && data.items.some((i) => i.state !== "off") && (
              <button
                disabled={busy}
                onClick={() => {
                  if (
                    window.confirm(
                      "Clear all shadow answers and votes in " +
                        name +
                        "? Chats, examples and mode settings will stay.",
                    )
                  )
                    void change("shadows");
                }}
              >
                Clear comparisons
              </button>
            )}
            {!shadow &&
              decision === "review" &&
              data.items.some(
                (i) => i.decision === "approved" && (!task || i.task === task),
              ) && (
                <button
                  className="learn-good"
                  onClick={() => status("approved")}
                >
                  View approved <ArrowUpRight />
                </button>
              )}
            {!shadow && decision === "approved" && (
              <button
                className="new"
                disabled={!prompts.size}
                onClick={() => train(selection)}
              >
                Review {prompts.size} in Training <ArrowUpRight />
              </button>
            )}
          </div>
          {!shadow && decision === "approved" && (
            <small>
              Preselects up to 16 recent eligible examples with distinct prompts
              in this view. Check the selection before starting a run.
            </small>
          )}
          {!visible.length && (
            <div className="learn-empty">
              <b>
                {shadow
                  ? "No comparisons here yet"
                  : "No examples in this view"}
              </b>
              <small>
                {task
                  ? "Choose All skills to see other tasks."
                  : shadow
                    ? "Enable shadow mode and send a new cloud request in this project."
                    : decision === "review"
                      ? "Try a standalone question in a saved cloud chat. Short greetings, sensitive content and duplicate examples are filtered out."
                      : "Review new suggestions to populate this list."}
              </small>
            </div>
          )}
          {visible.map((item) => {
            const action = (value: string) =>
              change("reviews/" + item.id, { action: value });
            return (
              <details className="learn-card" key={tab + item.id}>
                <summary>
                  <small>
                    {data.skills.find((s) => s.id === item.task)?.name} ·{" "}
                    {item.provider} ·{" "}
                    {new Date(
                      item.created.replace(" ", "T") + "Z",
                    ).toLocaleString()}
                  </small>
                  <b>{item.prompt}</b>
                  <span
                    className={
                      item.priority >= 85 ? "learn-warn" : "learn-good"
                    }
                  >
                    {shadow ? item.note || item.state : item.reason}
                  </span>
                  {shadow && item.vote && (
                    <span> · {votes[item.vote as keyof typeof votes]}</span>
                  )}
                </summary>
                <div className="learn-body">
                  <div className="learn-text">{item.prompt}</div>
                  <div className={item.local_answer ? "learn-pair" : ""}>
                    {item.local_answer && (
                      <div>
                        <small>
                          Local · {item.local_model}
                          {duration(item.elapsed)}
                        </small>
                        <div className="learn-text">{item.local_answer}</div>
                      </div>
                    )}
                    <div>
                      <small>
                        Cloud · {item.model}
                        {duration(item.cloudMs)}
                      </small>
                      <div className="learn-text">{item.answer}</div>
                    </div>
                  </div>
                  {item.state === "done" && (
                    <>
                      <small>{item.note} · Which answer helped more?</small>
                      <div className="learn-line learn-actions">
                        {Object.entries(votes).map(([key, label]) => (
                          <button
                            disabled={busy}
                            key={key}
                            aria-pressed={item.vote === key}
                            onClick={() => action(key)}
                          >
                            {label}
                          </button>
                        ))}
                        {item.vote && (
                          <button
                            disabled={busy}
                            onClick={() => action("clear")}
                          >
                            Clear vote
                          </button>
                        )}
                      </div>
                    </>
                  )}
                  <div className="learn-line learn-actions">
                    <button onClick={() => visit(item.chat, item.turn)}>
                      Source chat #{item.turn} <ArrowUpRight />
                    </button>
                    {item.decision === "review" && (
                      <>
                        <button
                          disabled={busy}
                          onClick={() => action("dismiss")}
                        >
                          Dismiss
                        </button>
                        <button
                          disabled={busy || !data.enabled}
                          className="new"
                          onClick={() => action("approve")}
                        >
                          Approve example
                        </button>
                      </>
                    )}
                    {item.decision === "dismissed" && (
                      <button disabled={busy} onClick={() => action("restore")}>
                        Restore
                      </button>
                    )}
                    {item.decision === "approved" && (
                      <small>
                        Approved · Memory #{item.memory}
                        {item.lastRun ? " · Run #" + item.lastRun : ""}
                      </small>
                    )}
                    {item.decision === "excluded" && (
                      <small>Comparison only</small>
                    )}
                  </div>
                </div>
              </details>
            );
          })}
        </>
      )}
    </div>
  );
}
