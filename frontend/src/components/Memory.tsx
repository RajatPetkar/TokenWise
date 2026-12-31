import { useEffect, useState } from "react";
import {
  Bookmark,
  Brain,
  Check,
  Download,
  ListChecks,
  MessageSquareText,
  Pencil,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import { api, projectQuery } from "../api";
import "./memory.css";

const categories = {
  preference: {
    title: "Preferences",
    name: "Preference",
    icon: Bookmark,
    hint: "Short answers with one practical example",
  },
  rule: {
    title: "Rules",
    name: "Rule",
    icon: ListChecks,
    hint: "Always include tests with Python code",
  },
  example: {
    title: "Examples",
    name: "Example",
    icon: MessageSquareText,
    hint: "An answer you want to use as a reference",
  },
};
export type Kind = keyof typeof categories;
type Entry = {
  id: number;
  kind: Kind;
  prompt: string;
  content: string;
  source: string;
  turn?: number;
};
type Library = { enabled: boolean; items: Entry[]; embeddingModel: string };
type Ollama = {
  connected: boolean;
  models: string[];
  busy: boolean;
  message: string;
  error: boolean;
  percent: number | null;
};

function write<T>(path: string, method: string, body?: unknown) {
  return api<T>(path, {
    method,
    headers: { "Content-Type": "application/json", "X-TokenWise": "1" },
    body: JSON.stringify(body),
  });
}

function Matching({ model, connect }: { model: string; connect: () => void }) {
  const [status, set] = useState<Ollama>();
  const [error, warn] = useState("");
  const [refresh, check] = useState(0);
  useEffect(() => {
    let active = true;
    let timer: number;
    async function load() {
      try {
        const data = await api<Ollama>("ollama");
        if (!active) return;
        set(data);
        if (data.busy) timer = window.setTimeout(load, 1300);
      } catch {
        if (active)
          warn("Unable to reach Ollama. Keyword matching is still available.");
      }
    }
    void load();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [refresh]);
  const installed = status?.models.some(
    (m) => m === model || m === model + ":latest",
  );
  return (
    <div className="matching">
      <strong>Example matching</strong>
      <small>
        TokenWise checks for matching words. Install {model} to also match
        similar meanings locally.
      </small>
      {error && <small role="alert">{error}</small>}
      {!status ? null : installed ? (
        <small className="good flex gap-2">
          <Check />
          Embedding model installed
        </small>
      ) : status.busy ? (
        <small role="status">
          {status.message} {status.percent != null && status.percent + "%"}
        </small>
      ) : !status.connected ? (
        <button onClick={connect}>Connect Ollama</button>
      ) : (
        <>
          {status.error && <small role="alert">{status.message}</small>}
          <button
            onClick={async () => {
              try {
                warn("");
                await write("ollama", "POST", { action: "pull", model });
                check((n) => n + 1);
              } catch (e) {
                warn((e as Error).message);
              }
            }}
          >
            <Download />
            Download embedding model
          </button>
        </>
      )}
    </div>
  );
}

export function Memory({
  connect,
  initial,
  project,
  removed,
}: {
  connect: () => void;
  initial: Kind;
  project: number;
  removed: (turn: number, kind: Kind) => void;
}) {
  const [library, set] = useState<Library>();
  const [kind, select] = useState<Kind>(initial);
  const [draft, edit] = useState<Entry>();
  const [removing, remove] = useState<number>();
  const [query, search] = useState("");
  const [pending, wait] = useState(false);
  const [error, warn] = useState("");
  const [help, expand] = useState(false);
  async function load() {
    warn("");
    try {
      set(await api<Library>("memory" + projectQuery(project)));
    } catch (e) {
      warn((e as Error).message);
    }
  }
  useEffect(() => {
    void load();
  }, []);
  async function change(method: string, path: string, body?: unknown) {
    wait(true);
    warn("");
    try {
      await write("memory" + path + projectQuery(project), method, body);
      if (method === "DELETE") {
        const row = library?.items.find((item) => item.id === removing);
        if (
          row?.turn &&
          !library?.items.some(
            (other) =>
              other.id !== row.id &&
              other.turn === row.turn &&
              other.kind === row.kind,
          )
        )
          removed(row.turn, row.kind);
      }
      edit(undefined);
      remove(undefined);
      search("");
      await load();
    } catch (e) {
      warn((e as Error).message);
    } finally {
      wait(false);
    }
  }
  if (!library)
    return error ? (
      <button onClick={load}>Could not load memory. Retry</button>
    ) : (
      <small role="status">Loading memory…</small>
    );
  const { items, enabled } = library;
  const info = categories[kind];
  const visible = items.filter(
    (item) =>
      item.kind === kind &&
      (item.prompt + " " + item.content)
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  );
  const Icon = info.icon;
  if (draft)
    return (
      <form
        className="memory editor"
        onSubmit={(e) => {
          e.preventDefault();
          void change(
            draft.id ? "PUT" : "POST",
            draft.id ? "/" + draft.id : "",
            { kind, prompt: draft.prompt, content: draft.content },
          );
        }}
      >
        <h4>
          {draft.id ? "Edit" : "Add"} {info.name.toLowerCase()}
        </h4>
        {kind === "example" && (
          <label>
            Prompt
            <textarea
              required
              autoFocus
              maxLength={4000}
              value={draft.prompt}
              placeholder="The original request"
              onChange={(e) => edit({ ...draft, prompt: e.target.value })}
            />
          </label>
        )}
        <label>
          {kind === "example" ? "Answer" : info.name}
          <textarea
            required
            autoFocus={kind !== "example"}
            maxLength={kind === "example" ? 8000 : 600}
            value={draft.content}
            placeholder={info.hint}
            onChange={(e) => edit({ ...draft, content: e.target.value })}
          />
        </label>
        <small>
          Changes apply to future local replies. Existing messages stay
          unchanged.
          {draft.id &&
            kind === "example" &&
            " Changing this example removes any training runs and models derived from it."}
        </small>
        {error && <small role="alert">{error}</small>}
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            disabled={pending}
            onClick={() => {
              edit(undefined);
              warn("");
            }}
          >
            Cancel
          </button>
          <button
            className="new"
            disabled={
              pending ||
              !draft.content.trim() ||
              (kind === "example" && !draft.prompt.trim())
            }
          >
            {pending ? "Saving…" : "Save " + info.name.toLowerCase()}
          </button>
        </div>
      </form>
    );
  return (
    <div className="memory">
      <div className="memory-status">
        <div>
          <strong>{enabled ? "Local memory on" : "Memory paused"}</strong>
          <small>
            {enabled
              ? "Learning is on for all projects. Entries stay in this workspace."
              : "Learning and recall are off across all projects."}
          </small>
        </div>
        <button
          role="switch"
          aria-label="Local memory"
          aria-checked={enabled}
          disabled={pending}
          onClick={() => change("PUT", "/options", { enabled: !enabled })}
        >
          <span />
        </button>
      </div>
      <div className="switch flex">
        {(Object.keys(categories) as Kind[]).map((k) => (
          <button
            key={k}
            aria-pressed={kind === k}
            onClick={() => {
              select(k);
              search("");
              remove(undefined);
            }}
          >
            {categories[k].title}
            <span>{items.filter((i) => i.kind === k).length}</span>
          </button>
        ))}
      </div>
      <div className="memory-toolbar">
        <label>
          <Search />
          <input
            aria-label="Search memory"
            value={query}
            onChange={(e) => search(e.target.value)}
            placeholder="Search memory"
          />
        </label>
        <button
          className="new"
          onClick={() =>
            edit({ id: 0, kind, prompt: "", content: "", source: "Manual" })
          }
        >
          <Plus />
          Add
        </button>
      </div>
      {error && <small role="alert">{error}</small>}
      {!visible.length ? (
        <div className="memory-empty">
          <Icon />
          <b>
            {query ? "No matches" : "No " + info.title.toLowerCase() + " yet"}
          </b>
          <small>
            {query
              ? "Try a different search."
              : kind === "example"
                ? "Eligible replies are saved automatically. Approve them here to use them in future answers."
                : kind === "rule"
                  ? "Try “Always include tests” in a chat."
                  : "Try “I prefer short answers” in a chat."}
          </small>
        </div>
      ) : (
        <div className="memory-items">
          {visible.map((item) => (
            <div className="memory-item" key={item.id}>
              <div className="flex items-center gap-1">
                <small className="mr-auto">
                  {item.source === "Automatic"
                    ? "Awaiting approval"
                    : item.source}
                </small>
                {item.source === "Automatic" && (
                  <button
                    className="good"
                    disabled={pending}
                    onClick={() => change("POST", "/" + item.id + "/accept")}
                  >
                    <Check />
                    Approve
                  </button>
                )}
                <button
                  aria-label={"Edit " + info.name.toLowerCase()}
                  disabled={pending}
                  onClick={() => edit(item)}
                >
                  <Pencil />
                </button>
                <button
                  aria-label={"Delete " + info.name.toLowerCase()}
                  disabled={pending}
                  onClick={() => remove(item.id)}
                >
                  <Trash2 />
                </button>
              </div>
              {item.prompt && <strong>{item.prompt}</strong>}
              <div className="memory-text">{item.content}</div>
              {removing === item.id && (
                <div className="confirm">
                  <span>
                    Delete this memory?
                    {item.kind === "example" &&
                      " Derived training runs and models will also be removed."}
                  </span>
                  <button disabled={pending} onClick={() => remove(undefined)}>
                    Cancel
                  </button>
                  <button
                    disabled={pending}
                    onClick={() => change("DELETE", "/" + item.id)}
                  >
                    Delete
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
      <details onToggle={(e) => expand(e.currentTarget.open)}>
        <summary>
          <Brain />
          How memory works
        </summary>
        <small>
          Only local requests use saved memory. Cloud requests still include the
          current conversation. Avoid sharing sensitive details in a chat you
          might send to the cloud.
        </small>
        <small>
          Chat can learn preferences and rules in any mode. Try “I prefer short
          answers” or “Never use emoji”. Auto handles standalone memory
          instructions locally.
        </small>
        <small>
          Eligible replies are saved automatically. Approve an example here,
          mark it helpful, edit it, or confirm in chat with “That worked” to let
          local replies use it. Verified calculations and examples you provide
          are ready to use. Undoing a rating, marking an answer unhelpful or
          successfully retrying removes its example. Deleting a chat also
          removes linked entries.
        </small>
        {help && <Matching model={library.embeddingModel} connect={connect} />}
      </details>
    </div>
  );
}
