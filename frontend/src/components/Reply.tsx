import { useState, useRef, type ReactNode } from "react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import highlight from "rehype-highlight";
import {
  Check,
  Brain,
  Copy,
  Pencil,
  Cloud,
  ThumbsDown,
  ThumbsUp,
  RotateCw,
  X,
} from "lucide-react";
import { type Turn, type ChatMode } from "../api";

function CopyButton({ read, code = false }: { read: () => string; code?: boolean }) {
  const [state, set] = useState("");
  return (
    <button
      title={code ? "Copy code" : "Copy"}
      aria-label={code ? "Copy code" : "Copy"}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(read());
          set("Copied");
        } catch {
          set("Copy failed");
        }
        setTimeout(() => set(""), 1800);
      }}
    >
      {state === "Copied" ? <Check /> : <Copy />}
      {state || (code ? "Copy code" : "")}
    </button>
  );
}
function Code({ children }: { children?: ReactNode }) {
  const ref = useRef<HTMLPreElement>(null);
  return (
    <div className="code">
      <CopyButton code read={() => ref.current?.innerText ?? ""} />
      <pre ref={ref}>{children}</pre>
    </div>
  );
}

function readableMarkdown(text: string) {
  const value = text.replace(/\\(\*\*)/g, "$1");
  const lines = value.split("\n");
  const out: string[] = [];
  let fenced = false;
  const start = (line: string) =>
    /^\s*(?:public|private|protected)\s+(?:(?:static|final|\w+)\s+){1,4}\w+\s*\(/.test(line) ||
    /^\s*(?:def |class |import |from |if __name__\s*==|@\w|System\.|return\b|if\s*\(|for\s*\(|while\s*\(|(?:String|boolean|int|var)\s+\w+\s*=|\/\/|\/\*)/.test(line);
  const continuation = (line: string) =>
    /^\s{2,}\S/.test(line) ||
    /^\s*(?:\}|\);|\);|\);|\}\s*else|return\b|\/\/|\/\*|\*\/|System\.|(?:String|boolean|int|var)\s+\w+\s*=)/.test(line);
  for (let i = 0; i < lines.length;) {
    if (/^\s*```/.test(lines[i])) {
      fenced = !fenced;
      out.push(lines[i++]);
      continue;
    }
    if (fenced || !start(lines[i])) {
      out.push(lines[i++]);
      continue;
    }
    const begin = i++;
    while (i < lines.length) {
      if (lines[i].trim() === "") {
        let next = i + 1;
        while (next < lines.length && lines[next].trim() === "") next++;
        if (next < lines.length && continuation(lines[next])) {
          i = next;
          continue;
        }
        break;
      }
      if (!continuation(lines[i])) break;
      i++;
    }
    const snippet = lines.slice(begin, i).join("\n").trimEnd();
    const lang = /^\s*(?:public|private|protected)\b/.test(snippet) ? "java" : "python";
    out.push("```" + lang, snippet, "```");
  }
  return out.join("\n");
}

export function Reply({
  turn,
  cloudName,
  busy,
  send,
  revise,
  memory,
}: {
  turn: Turn;
  cloudName: string;
  memory: () => void;
  busy: boolean;
  send: (mode: ChatMode) => void;
  revise: (changes: Partial<Turn>) => Promise<boolean>;
}) {
  const [edit, setEdit] = useState<string | null>(null);
  const { answer, meta, edited, rating } = turn;
  return (
    <article id={"turn-" + turn.id}>
      <div className="prompt">{turn.prompt}</div>
      <div className="byline flex items-center gap-2">
        <img width="22" src="/mark.svg" alt="" />
        TokenWise{" "}
        <span>
          {meta.mode === "cloud" && meta.provider ? meta.provider + " · " : ""}
          {meta.trainingRun ? "Training run #" + meta.trainingRun : meta.model}
        </span>
      </div>
      {edit === null ? (
        <div className="markdown">
          {answer ? (
            <Markdown
              remarkPlugins={[gfm]}
              rehypePlugins={[highlight]}
              components={{
                pre: Code,
                img: ({ alt }) => <span>{alt || "Image omitted"}</span>,
              }}
            >
              {readableMarkdown(answer)}
            </Markdown>
          ) : (
            <span role="status" className="animate-pulse">
              {meta.mode === "auto"
                ? "Choosing a model and checking the reply…"
                : "Waiting for " +
                  (meta.mode === "local"
                    ? "Ollama"
                    : (meta.provider ?? cloudName)) +
                  "…"}
            </span>
          )}
        </div>
      ) : (
        <div className="edit">
          <textarea
            aria-label="Edit answer"
            autoFocus
            value={edit}
            onChange={(e) => setEdit(e.target.value)}
          />
          <button
            disabled={!edit.trim()}
            onClick={async () => {
              if (await revise({ answer: edit, edited: 1 })) setEdit(null);
            }}
          >
            <Check /> Save
          </button>
          <button onClick={() => setEdit(null)}>
            <X /> Cancel
          </button>
        </div>
      )}
      {turn.id > 0 && (
        <>
          <p className="metrics">
            {meta.reason} ·{" "}
            {meta.task === "memory"
              ? "No tokens used"
              : meta.usage?.total_tokens != null
                ? meta.usage.total_tokens + " tokens"
                : "Tokens unavailable"}{" "}
            ·{" "}
            {meta.cost == null
              ? "Cost unavailable"
              : meta.cost === 0
                ? "$0 cloud cost"
                : "~$" + Number(meta.cost.toPrecision(4))}
            {meta.elapsedMs != null
              ? " · " + (meta.elapsedMs / 1000).toFixed(2) + " s"
              : ""}
            {edited ? " · Edited" : ""}
          </p>
          {meta.memoryIds?.length || meta.learned || turn.savedExample ? (
            <button className="memory-use" onClick={memory}>
              <Brain />
              {[
                meta.memoryIds?.length
                  ? "Used " +
                    meta.memoryIds.length +
                    (meta.memoryIds.length === 1 ? " memory" : " memories")
                  : "",
                meta.learned ? "Saved " + meta.learned : "",
                turn.savedExample ? "Saved example" : "",
              ]
                .filter(Boolean)
                .join(" · ")}
            </button>
          ) : null}
          {meta.task !== "memory" && (
            <div className="actions flex items-center flex-wrap gap-1">
              <CopyButton read={() => answer} />
              <button
                title="Edit answer"
                aria-label="Edit answer"
                disabled={busy}
                onClick={() => setEdit(answer)}
              >
                <Pencil />
              </button>
              {[1, -1].map((r) => (
                <button
                  key={r}
                  title={r === 1 ? "Helpful" : "Unhelpful"}
                  aria-label={r === 1 ? "Helpful" : "Unhelpful"}
                  aria-pressed={rating === r}
                  disabled={busy}
                  onClick={() => revise({ rating: rating === r ? 0 : r })}
                >
                  {r === 1 ? <ThumbsUp /> : <ThumbsDown />}
                </button>
              ))}
              <button
                title={
                  "Retry with " +
                  (meta.requestedMode === "auto"
                    ? "Auto"
                    : meta.mode === "cloud"
                      ? cloudName
                      : "Ollama")
                }
                aria-label={"Retry with " + (meta.requestedMode ?? meta.mode)}
                disabled={busy}
                onClick={() => send(meta.requestedMode ?? meta.mode)}
              >
                <RotateCw />
              </button>
              {meta.mode === "local" && (
                <button
                  title={
                    "Send this prompt and earlier messages to " + cloudName
                  }
                  disabled={busy}
                  onClick={() => send("cloud")}
                >
                  <Cloud /> Ask cloud instead
                </button>
              )}
            </div>
          )}
        </>
      )}
    </article>
  );
}
